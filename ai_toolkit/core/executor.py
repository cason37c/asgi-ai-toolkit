"""执行器：校验 → 鉴权 → 确认 → 执行 → 合规 → 审计。

全链路日志在这里闭环：每个阶段都有 span 和结构化事件。
"""
from __future__ import annotations

import json
import time
from typing import Any

from .actions import ActionStore, MemoryActionStore, PendingAction
from .audit import AuditEntry, AuditSink
from .logging import emit
from .policy import apply_policy
from .policy_provider import PolicyProvider, resolve_meta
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

        if self.audit_sink is not None:
            await self._audit(spec, result, ctx, started, meta)
        return result

    async def _execute(
        self,
        spec: ToolSpec,
        args: dict[str, Any],
        ctx: ToolContext,
        *,
        confirmed: bool,
    ) -> tuple[ToolResult, dict[str, FieldMeta]]:
        started = time.perf_counter()
        meta = await self._meta_for(spec)
        emit("tool.call", tool=spec.name, kind=spec.kind.value, args_keys=sorted(args))

        # 1) 参数校验
        try:
            with span("tool.validate", tool=spec.name):
                args = spec.schema.validate(dict(args))
            emit("tool.validate", tool=spec.name, ok=True)
        except ToolInputError as exc:
            emit("tool.validate", level="warning", tool=spec.name, ok=False, errors=exc.errors)
            return ToolResult.failure("invalid_args", str(exc)), meta

        # 2) 权限
        if spec.check is not None:
            with span("tool.check", tool=spec.name):
                allowed = bool(spec.check(ctx))
            emit("tool.check", tool=spec.name, allowed=allowed)
            if not allowed:
                return ToolResult.denied(), meta
        else:
            emit("tool.check", tool=spec.name, allowed=True, skipped=True)

        # 3) 写操作挂起
        if spec.needs_confirm and not confirmed:
            action = await self.action_store.create(
                PendingAction(
                    id="",
                    tool=spec.name,
                    args=args,
                    user_id=str(getattr(ctx.user, "id", "") or ""),
                    surface=ctx.surface,
                    trace_id=get_trace_id() or "",
                    title=spec.title or spec.name,
                )
            )
            return (
                ToolResult(
                    ok=True,
                    data={"action_id": action.id, "status": action.effective_status},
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
            return ToolResult.failure("tool_error", f"{type(exc).__name__}: {exc}"), meta

        if not isinstance(result, ToolResult):
            result = ToolResult.success(data=result)

        # 5) 合规
        payload: dict[str, Any] = {"ok": result.ok, "data": result.data, "message": result.message}
        if result.ui is not None:
            payload["ui"] = result.ui
        llm_payload, mode = apply_policy(spec, payload, meta=meta)
        result.model_payload = llm_payload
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
            bytes=len(json.dumps(llm_payload, ensure_ascii=False, default=str)),
        )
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
            user_id=str(getattr(ctx.user, "id", "") or ""),
            surface=ctx.surface,
            args_keys=[],
            masked_fields=sorted(key for key, value in meta.items() if _is_masked(value)),
            error=error,
        )
        try:
            await _maybe_await(self.audit_sink.record(entry))
        except Exception as exc:  # noqa: BLE001 - 审计失败不能影响业务
            emit("audit.error", level="error", error=f"{type(exc).__name__}: {exc}")

    async def confirm(self, action_id: str, ctx: ToolContext, ok: bool = True) -> ToolResult:
        from . import registry

        action = await self.action_store.get(action_id)
        if action is None:
            return ToolResult.failure("not_found", "动作不存在")
        if action.user_id and str(getattr(ctx.user, "id", "") or "") != action.user_id:
            return ToolResult.denied("只能确认自己发起的操作")
        if action.effective_status != "pending":
            return ToolResult.failure("not_pending", f"动作状态是 {action.effective_status}")

        await self.action_store.decide(action_id, ok)
        if not ok:
            return ToolResult.success(
                data={"action_id": action_id, "status": "rejected"}, message="已取消"
            )

        spec = registry.get(action.tool)
        if spec is None:
            return ToolResult.failure("not_found", "工具已不存在")
        return await self.execute(spec, action.args, ctx, confirmed=True)


def _is_masked(meta: FieldMeta) -> bool:
    return getattr(meta, "mask", None) is not None or getattr(meta, "block", False)


async def _maybe_await(value):
    if hasattr(value, "__await__"):
        return await value
    return value


executor = Executor()
