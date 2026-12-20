"""执行器：鉴权 → 校验 → 确认 → 执行 → 合规 → 审计。

全链路日志在这里闭环：每个阶段都有 span 和结构化事件。
"""
from __future__ import annotations

import asyncio
import json
import time
from copy import deepcopy
from dataclasses import replace
from typing import Any

from .actions import ActionStore, MemoryActionStore, PendingAction
from .audit import AuditEntry, AuditSink
from .logging import emit
from .policy import apply_policy
from .policy_provider import PolicyProvider, resolve_meta
from .registry import can_use_tool, get as get_tool
from .schema import ToolInputError
from .spec import FieldMeta, ToolContext, ToolResult, ToolSpec
from .trace import get_parent_span, get_trace_id, span


class Executor:
    def __init__(
        self,
        action_store: ActionStore | None = None,
        policy_provider: PolicyProvider | None = None,
        audit_sink: AuditSink | None = None,
    ) -> None:
        self.action_store = action_store or MemoryActionStore()
        self.policy_provider = policy_provider
        self.audit_sink = audit_sink

    async def execute(
        self,
        spec: ToolSpec,
        args: dict[str, Any],
        ctx: ToolContext,
        *,
        confirmed: bool = False,
    ) -> ToolResult:
        started = time.perf_counter()
        parent = (ctx.extra or {}).get("span_parent")
        with span("tool.execute", parent=parent, tool=spec.name, kind=spec.kind.value):
            result, meta = await self._execute(spec, args, ctx, confirmed=confirmed)
            payload = {"ok": result.ok, "data": result.data, "message": result.message}
            if result.error is not None:
                payload["error"] = result.error.code
            if result.pending_action_id:
                payload.update(pending_action_id=result.pending_action_id, status="pending_confirm")
            model_payload, mode = apply_policy(spec, payload, meta=meta)
            emit(
                "policy.apply",
                tool=spec.name,
                mode=mode,
                masked_fields=[key for key in meta if _is_masked(meta[key])],
            )
            emit(
                "tool.result",
                tool=spec.name,
                ok=result.ok,
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
                bytes=len(json.dumps(model_payload, ensure_ascii=False, default=str)),
            )

        if self.audit_sink is not None:
            await self._audit(spec, result, ctx, started, meta)
        return replace(result, model_payload=model_payload)

    async def _execute(
        self,
        spec: ToolSpec,
        args: dict[str, Any],
        ctx: ToolContext,
        *,
        confirmed: bool,
    ) -> tuple[ToolResult, dict[str, FieldMeta]]:
        emit("tool.call", tool=spec.name, kind=spec.kind.value, args_keys=sorted(args))

        # 1) 权限
        with span("tool.check", tool=spec.name):
            allowed = can_use_tool(spec, ctx)
        emit("tool.check", tool=spec.name, allowed=allowed, skipped=spec.check is None)
        if not allowed:
            return ToolResult.denied(), {}

        # 2) 参数校验
        meta = await self._meta_for(spec)
        try:
            with span("tool.validate", tool=spec.name):
                args = spec.schema.validate(dict(args))
            emit("tool.validate", tool=spec.name, ok=True)
        except ToolInputError as exc:
            emit("tool.validate", level="warning", tool=spec.name, ok=False, errors=exc.errors)
            return ToolResult.failure("invalid_args", str(exc)), meta

        # 3) 写操作挂起
        if spec.needs_confirm and not confirmed:
            user_id = _user_id(ctx)
            if not user_id:
                return ToolResult.denied("需要登录后才能发起待确认动作"), meta
            baseline = None
            if spec.guard is not None:
                try:
                    baseline = await _maybe_await(
                        spec.guard.snapshot(ctx, deepcopy(args))
                    )
                except Exception as exc:  # noqa: BLE001 - 基线采集失败不阻止生成待确认动作
                    emit(
                        "action.guard_snapshot_failed",
                        level="warning",
                        tool=spec.name,
                        error=f"{type(exc).__name__}: {exc}",
                    )
            action = await self.action_store.create(
                PendingAction(
                    id="",
                    tool=spec.name,
                    args=deepcopy(args),
                    user_id=user_id,
                    surface=ctx.surface,
                    trace_id=get_trace_id() or "",
                    title=spec.title or spec.name,
                    baseline=baseline,
                )
            )
            return (
                ToolResult(
                    ok=True,
                    data={
                        "action_id": action.id,
                        "status": action.effective_status,
                        "args": deepcopy(args),
                        "tool": spec.name,
                        "title": spec.title or spec.name,
                    },
                    message="需要确认后才会执行",
                    pending_action_id=action.id,
                ),
                meta,
            )

        # 4) 执行
        run_started = time.perf_counter()
        try:
            with span("tool.run", tool=spec.name):
                result = await _maybe_await(spec.handler(ctx, args))
            emit(
                "tool.run",
                tool=spec.name,
                ok=True,
                latency_ms=round((time.perf_counter() - run_started) * 1000, 1),
            )
        except Exception as exc:  # noqa: BLE001
            emit(
                "tool.error",
                level="error",
                tool=spec.name,
                latency_ms=round((time.perf_counter() - run_started) * 1000, 1),
                error=f"{type(exc).__name__}: {exc}",
            )
            return ToolResult.failure("tool_error", "工具执行失败"), meta

        if not isinstance(result, ToolResult):
            result = ToolResult.success(data=result)

        return result, meta

    async def _meta_for(self, spec: ToolSpec) -> dict[str, FieldMeta]:
        if self.policy_provider is not None:
            value = self.policy_provider.meta_for(spec)
            if hasattr(value, "__await__"):
                value = await value
            if value:
                return value
        return resolve_meta(spec)

    async def _audit(
        self,
        spec: ToolSpec,
        result: ToolResult,
        ctx: ToolContext,
        started: float,
        meta: dict[str, FieldMeta],
    ) -> None:
        status = "executed"
        error = ""
        if result.pending_action_id:
            status = "pending"
        elif not result.ok and result.error is not None:
            error = result.error.message
            status = {
                "invalid_args": "invalid_args",
                "forbidden": "denied",
                "tool_error": "error",
            }.get(result.error.code, "error")

        entry = AuditEntry(
            tool=spec.name,
            ok=result.ok,
            status=status,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            trace_id=get_trace_id(),
            span_id=get_parent_span(),
            user_id=_user_id(ctx),
            surface=ctx.surface,
            args_keys=[],
            masked_fields=sorted(key for key, value in meta.items() if _is_masked(value)),
            error=error,
        )
        try:
            await _maybe_await(self.audit_sink.record(entry))
        except Exception as exc:  # noqa: BLE001 - 审计失败不能影响业务
            emit("audit.error", level="error", error=f"{type(exc).__name__}: {exc}")

    async def action_status(self, action_id: str, ctx: ToolContext) -> dict[str, Any] | None:
        action = await self.action_store.get(action_id)
        if action is None or not _owns_action(action, ctx):
            return None
        return action.as_dict()

    async def confirm(self, action_id: str, ctx: ToolContext, ok: bool = True) -> ToolResult:
        action = await self.action_store.get(action_id)
        if action is None:
            return ToolResult.failure("not_found", "动作不存在")
        if not _owns_action(action, ctx):
            return ToolResult.denied("只能处理在同一入口由自己发起的动作")
        if action.effective_status != "pending":
            return ToolResult.failure("not_pending", f"动作状态是 {action.effective_status}")

        spec = get_tool(action.tool) if ok else None
        if ok:
            if spec is None or not spec.needs_confirm:
                return ToolResult.failure("not_found", "待确认工具已不可用")
            if not can_use_tool(spec, ctx):
                return ToolResult.denied()

        status = "executing" if ok else "rejected"
        changed = await self.action_store.transition(action_id, expected_status="pending", status=status)
        if not changed:
            return ToolResult.failure("not_pending", "动作已处理或已过期")
        if spec is None:
            emit("action.decided", action_id=action_id, tool=action.tool, ok=False)
            return ToolResult.success(
                data={"action_id": action_id, "status": "rejected"}, message="已取消"
            )

        action_ctx = replace(ctx, action_id=action_id)
        try:
            emit("action.decided", action_id=action_id, tool=action.tool, ok=True)
            if spec.guard is not None and action.baseline is not None:
                try:
                    recheck = await _maybe_await(
                        spec.guard.recheck(
                            action_ctx, deepcopy(action.args), action.baseline
                        )
                    )
                except Exception as exc:  # noqa: BLE001
                    emit(
                        "action.guard_failed",
                        level="error",
                        tool=action.tool,
                        error=f"{type(exc).__name__}: {exc}",
                    )
                    await self.action_store.transition(
                        action_id, expected_status="executing", status="failed"
                    )
                    return ToolResult.failure(
                        "guard_failed", "无法校验目标记录，操作未执行"
                    )
                if recheck is not None and recheck.changed:
                    if not recheck.can_rebase:
                        await self.action_store.transition(
                            action_id, expected_status="executing", status="failed"
                        )
                        return ToolResult.failure(
                            "action_conflict",
                            recheck.message or "目标记录已变化，无法重新生成确认",
                        )
                    new_action = await self.action_store.create(
                        PendingAction(
                            id="",
                            tool=action.tool,
                            args=deepcopy(recheck.args or action.args),
                            user_id=action.user_id,
                            surface=action.surface,
                            trace_id=action.trace_id,
                            title=action.title,
                            baseline=recheck.baseline,
                        )
                    )
                    await self.action_store.transition(
                        action_id, expected_status="executing", status="superseded"
                    )
                    message = (
                        recheck.message
                        or "目标记录已发生变化，已按最新数据重新生成确认，请重新确认。"
                    )
                    emit(
                        "action.rebased",
                        action_id=action_id,
                        new_action_id=new_action.id,
                        tool=action.tool,
                    )
                    return ToolResult(
                        ok=True,
                        data={
                            "action_id": new_action.id,
                            "status": new_action.effective_status,
                            "args": deepcopy(new_action.args),
                            "tool": new_action.tool,
                            "title": new_action.title,
                            "rebased": True,
                        },
                        message=message,
                        pending_action_id=new_action.id,
                    )
            result = await self.execute(spec, deepcopy(action.args), action_ctx, confirmed=True)
        except (Exception, asyncio.CancelledError):
            await self.action_store.transition(action_id, expected_status="executing", status="unknown")
            raise

        if result.ok:
            status = "succeeded"
        elif result.error is not None and result.error.code == "tool_error":
            status = "unknown"
        else:
            status = "failed"
        if not await self.action_store.transition(action_id, expected_status="executing", status=status):
            return ToolResult.failure("action_state_unavailable", "动作状态更新失败，请核对执行结果")
        emit("action.completed", action_id=action_id, tool=action.tool, status=status)
        return result


def _user_id(ctx: ToolContext) -> str:
    value = getattr(ctx.user, "id", None)
    return "" if value is None else str(value)


def _owns_action(action: PendingAction, ctx: ToolContext) -> bool:
    return bool(action.user_id and action.user_id == _user_id(ctx) and action.surface == ctx.surface)


def _is_masked(meta: FieldMeta) -> bool:
    return getattr(meta, "mask", None) is not None or getattr(meta, "block", False)


async def _maybe_await(value):
    if hasattr(value, "__await__"):
        return await value
    return value


executor = Executor()
