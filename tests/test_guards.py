"""确认流的边界：别人的动作、过期动作。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from asgi_ai_toolkit.core import (
    Executor,
    JsonSchemaAdapter,
    MemoryActionStore,
    ToolContext,
    ToolResult,
    ToolSpec,
    collector,
    registry,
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


def _action_spec(calls):
    async def handler(ctx, args):
        calls.append(args)
        return ToolResult.success(data={"done": True})

    spec = ToolSpec(
        name="refund",
        handler=handler,
        schema=JsonSchemaAdapter({"type": "object", "properties": {}}),
        title="退款",
        kind="action",
        confirm=True,
    )
    registry.register(spec)
    return spec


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
