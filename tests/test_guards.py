"""工具注册和写操作确认的保护规则。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from asgi_ai_toolkit.core import (
    ActionRecheck,
    Executor,
    JsonSchemaAdapter,
    MemoryActionStore,
    ToolContext,
    ToolResult,
    ToolSpec,
    collector,
    registry,
    tool,
)
from asgi_ai_toolkit.core.logging import configure, reset
from asgi_ai_toolkit.core.logging import MemorySink


@pytest.fixture(autouse=True)
def clean():
    registry.clear()
    collector.reset()
    reset()
    configure(sink=MemorySink())
    yield
    registry.clear()
    collector.reset()
    reset()


def test_tool_rejects_duplicate_name_and_keeps_original_handler():
    @tool()
    async def order_get(ctx, args):
        return ToolResult.success(data="original")

    async def another_order_get(ctx, args):
        return ToolResult.success(data="another")

    with pytest.raises(registry.ToolNameConflict, match="order_get"):
        tool(name="order_get")(another_order_get)

    assert registry.get("order_get").handler is order_get
    tool(name="sales_order_get")(another_order_get)
    assert registry.get("sales_order_get").handler is another_order_get


def test_tool_spec_rejects_non_string_description():
    with pytest.raises(TypeError, match="description 必须是字符串"):
        ToolSpec(
            name="bad_description",
            handler=lambda ctx, args: ToolResult.success(),
            schema=JsonSchemaAdapter({"type": "object", "properties": {}}),
            description=("描述被写成了 tuple",),
        )


def _register_action(handler, *, check=None):
    spec = ToolSpec(
        name="refund",
        handler=handler,
        schema=JsonSchemaAdapter({"type": "object", "properties": {}}),
        title="退款",
        kind="action",
        confirm=True,
        check=check,
    )
    registry.register(spec)
    return spec


def _action_spec(calls):
    async def handler(ctx, args):
        calls.append(args)
        return ToolResult.success(data={"done": True})

    return _register_action(handler)


async def test_confirm_by_other_user_is_denied():
    calls: list = []
    spec = _action_spec(calls)
    executor = Executor()
    owner = ToolContext(user=SimpleNamespace(id=7))

    pending = await executor.execute(spec, {}, owner)
    other = ToolContext(user=SimpleNamespace(id=8))
    result = await executor.confirm(pending.pending_action_id, other, ok=True)

    assert result.ok is False
    assert result.error.code == "forbidden"
    assert calls == [], "别人的确认不能触发执行"


async def test_expired_action_cannot_be_confirmed():
    calls: list = []
    spec = _action_spec(calls)
    executor = Executor(action_store=MemoryActionStore(ttl_seconds=0))
    ctx = ToolContext(user=SimpleNamespace(id=7))

    pending = await executor.execute(spec, {}, ctx)
    result = await executor.confirm(pending.pending_action_id, ctx, ok=True)

    assert result.ok is False
    assert result.error.code == "not_pending"
    assert calls == []


async def test_confirmation_requires_owner_and_rechecks_tool_permission():
    allowed = True
    calls = []

    async def handler(ctx, args):
        calls.append(ctx.action_id)
        return ToolResult.success()

    spec = _register_action(handler, check=lambda ctx: allowed)
    executor = Executor()
    owner = ToolContext(user=SimpleNamespace(id=0))

    anonymous = await executor.execute(spec, {}, ToolContext())
    assert anonymous.error.code == "forbidden"
    pending = await executor.execute(spec, {}, owner)
    allowed = False
    assert (await executor.confirm(pending.pending_action_id, owner)).error.code == "forbidden"
    assert (await executor.action_status(pending.pending_action_id, owner))["status"] == "pending"
    assert (await executor.confirm(pending.pending_action_id, owner, ok=False)).data["status"] == "rejected"
    assert calls == []


async def test_only_one_concurrent_confirmation_runs_the_handler():
    class YieldingStore(MemoryActionStore):
        async def transition(self, action_id, *, expected_status, status):
            await asyncio.sleep(0)
            return await super().transition(action_id, expected_status=expected_status, status=status)

    executor = Executor(action_store=YieldingStore())
    owner = ToolContext(user=SimpleNamespace(id=7))
    calls = []

    async def handler(ctx, args):
        calls.append(ctx.action_id)
        assert (await executor.action_status(ctx.action_id, owner))["status"] == "executing"
        return ToolResult.success()

    action_id = (await executor.execute(_register_action(handler), {}, owner)).pending_action_id
    results = await asyncio.gather(executor.confirm(action_id, owner), executor.confirm(action_id, owner))
    assert calls == [action_id]
    assert sum(result.ok for result in results) == 1
    assert next(result.error.code for result in results if not result.ok) == "not_pending"
    assert (await executor.action_status(action_id, owner))["status"] == "succeeded"


@pytest.mark.parametrize(("times_out", "expected_status"), [(False, "failed"), (True, "unknown")])
async def test_confirmation_records_failed_or_unknown_outcome(times_out, expected_status):
    async def handler(ctx, args):
        if times_out:
            raise TimeoutError("internal upstream response")
        return ToolResult.failure("declined", "退款被拒绝")

    executor = Executor()
    owner = ToolContext(user=SimpleNamespace(id=7))
    action_id = (await executor.execute(_register_action(handler), {}, owner)).pending_action_id
    result = await executor.confirm(action_id, owner)
    assert not result.ok
    assert "internal upstream response" not in result.error.message
    assert (await executor.action_status(action_id, owner))["status"] == expected_status
    assert (await executor.confirm(action_id, owner)).error.code == "not_pending"


async def test_changed_target_rebases_and_requires_second_confirmation():
    record = {"value": "initial"}
    calls: list[dict] = []

    class Guard:
        async def snapshot(self, ctx, args):
            return {"value": record["value"]}

        async def recheck(self, ctx, args, baseline):
            if baseline["value"] == record["value"]:
                return ActionRecheck(changed=False)
            return ActionRecheck(
                changed=True,
                baseline={"value": record["value"]},
                args=dict(args),
                message="目标记录已变化，已按最新数据重新生成确认，请重新确认。",
            )

    async def handler(ctx, args):
        calls.append(args)
        record["value"] = args["value"]
        return ToolResult.success(data=dict(record))

    spec = ToolSpec(
        name="guarded_update",
        handler=handler,
        schema=JsonSchemaAdapter({
            "type": "object",
            "properties": {"value": {"type": "string"}},
            "required": ["value"],
        }),
        title="修改记录",
        kind="action",
        confirm=True,
        guard=Guard(),
    )
    registry.register(spec)
    executor = Executor()
    owner = ToolContext(user=SimpleNamespace(id=7))
    pending = await executor.execute(spec, {"value": "A"}, owner)
    assert pending.pending_action_id

    # 用户 B 在 A 确认之前修改了目标记录
    record["value"] = "B"
    rebased = await executor.confirm(pending.pending_action_id, owner)
    assert rebased.ok
    assert rebased.pending_action_id
    assert rebased.pending_action_id != pending.pending_action_id
    assert rebased.data["rebased"] is True
    assert calls == [], "旧动作不能在重算时执行"
    assert record["value"] == "B"
    assert (await executor.action_status(pending.pending_action_id, owner))["status"] == "superseded"

    # 用户 A 看到新确认内容后再次确认，才真正执行
    done = await executor.confirm(rebased.pending_action_id, owner)
    assert done.ok
    assert calls == [{"value": "A"}]
    assert record["value"] == "A"


@pytest.mark.parametrize("framework", ["fastapi", "litestar"])
async def test_adapters_enforce_tool_visibility_and_action_ownership(framework):
    def resolve_user(request):
        user_id = request.headers.get("X-Test-User")
        return SimpleNamespace(id=user_id) if user_id else None

    executor = Executor()
    spec = _register_action(
        lambda ctx, args: ToolResult.success(),
        check=lambda ctx: getattr(ctx.user, "id", None) == "7",
    )
    owner = ToolContext(user=SimpleNamespace(id="7"))
    action_id = (await executor.execute(spec, {"order_id": 1001}, owner)).pending_action_id

    if framework == "fastapi":
        from fastapi import FastAPI

        from asgi_ai_toolkit.adapters.fastapi import AIToolkit

        app = FastAPI()
        AIToolkit(executor=executor, user_resolver=resolve_user).install(app)
    else:
        from litestar import Litestar

        from asgi_ai_toolkit.adapters.litestar import LitestarToolkit

        ai = LitestarToolkit(executor=executor, user_resolver=resolve_user)
        app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)

    action = f"/api/ai/actions/{action_id}"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        headers = {"X-Test-User": "7"}
        assert (await client.get("/api/ai/tools/refund", headers=headers)).status_code == 200
        assert (await client.get(action, headers=headers)).json()["args"] == {"order_id": 1001}
        assert (await client.get(action, headers={**headers, "X-AI-Surface": "other"})).status_code == 404

        headers = {"X-Test-User": "8"}
        assert (await client.get("/api/ai/capabilities", headers=headers)).json()["tools"] == []
        assert (await client.get("/api/ai/tools/refund", headers=headers)).status_code == 404
        assert (await client.get(action, headers=headers)).status_code == 404
