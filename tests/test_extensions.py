"""两个扩展点：外部策略（PolicyProvider）与审计（AuditSink）。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from asgi_ai_toolkit.core import (
    AuditEntry,
    CallbackAuditSink,
    DictPolicyProvider,
    Executor,
    FieldMeta,
    JsonSchemaAdapter,
    MemoryAuditSink,
    ToolContext,
    ToolResult,
    ToolSpec,
    collector,
    configure,
    registry,
)
from asgi_ai_toolkit.core.logging import MemorySink, reset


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


def _spec(handler, *, action=False, confirm=False, check=None):
    return ToolSpec(
        name="customer_get",
        handler=handler,
        schema=JsonSchemaAdapter({"type": "object", "properties": {}}),
        title="查客户",
        kind="action" if action else "query",
        confirm=confirm,
        check=check,
    )


async def _return_customer(ctx, args):
    return ToolResult.success(data={"phone": "13800001234", "name": "张三"})


async def test_policy_provider_overrides_declaration():
    """规则从外部来：工具自己没写 mask，provider 说了算。"""
    provider = DictPolicyProvider({"customer_get": {"phone": FieldMeta(mask=2)}})
    executor = Executor(policy_provider=provider)
    spec = _spec(_return_customer)
    registry.register(spec)

    await executor.execute(spec, {}, ToolContext())

    # provider 命中后，模型侧只剩末两位
    result = await executor.execute(spec, {}, ToolContext())
    assert result.model_payload["data"]["phone"] == "*********34"


async def test_async_policy_provider():
    class AsyncProvider:
        async def meta_for(self, spec):
            return {"phone": FieldMeta(block=True)}

    executor = Executor(policy_provider=AsyncProvider())
    spec = _spec(_return_customer)
    result = await executor.execute(spec, {}, ToolContext())

    assert result.model_payload["data"]["phone"] == "[已屏蔽]"
    assert result.data["phone"] == "13800001234", "界面侧仍是原值"


async def test_audit_records_every_outcome():
    sink = MemoryAuditSink()
    executor = Executor(audit_sink=sink)

    ok_spec = _spec(_return_customer)
    await executor.execute(ok_spec, {}, ToolContext(user=object()))

    denied_spec = _spec(_return_customer, check=lambda ctx: False)
    await executor.execute(denied_spec, {}, ToolContext())

    pending_spec = _spec(_return_customer, action=True, confirm=True)
    registry.register(pending_spec)
    await executor.execute(pending_spec, {}, ToolContext(user=SimpleNamespace(id=1)))

    statuses = [entry.status for entry in sink.entries]
    assert statuses == ["executed", "denied", "pending"]
    assert sink.entries[0].tool == "customer_get"
    assert sink.entries[0].latency_ms >= 0
    assert sink.entries[1].ok is False


async def test_audit_failure_does_not_break_call():
    class BrokenSink:
        async def record(self, entry: AuditEntry) -> None:
            raise RuntimeError("db down")

    executor = Executor(audit_sink=BrokenSink())
    result = await executor.execute(_spec(_return_customer), {}, ToolContext())

    assert result.ok and result.data["name"] == "张三"


async def test_callback_audit_sink_supports_sync_function():
    seen: list[AuditEntry] = []
    executor = Executor(audit_sink=CallbackAuditSink(lambda entry: seen.append(entry)))

    await executor.execute(_spec(_return_customer), {}, ToolContext())
    assert len(seen) == 1 and seen[0].status == "executed"
