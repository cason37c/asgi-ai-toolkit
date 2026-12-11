"""核心测试：全链路日志、合规、确认流、参数适配。"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from asgi_ai_toolkit.core import (
    Executor,
    FieldMeta,
    JsonSchemaAdapter,
    ToolContext,
    ToolResult,
    ToolSpec,
    apply_policy,
    collector,
    configure,
    emit,
    registry,
    set_trace_id,
    span,
)
from asgi_ai_toolkit.core.logging import MemorySink, reset


@pytest.fixture(autouse=True)
def clean_state():
    registry.clear()
    collector.reset()
    reset()
    yield
    registry.clear()
    collector.reset()
    reset()


def make_spec(handler, *, schema=None, action=False, confirm=False, check=None):
    return ToolSpec(
        name="demo_tool",
        handler=handler,
        schema=schema or JsonSchemaAdapter({"type": "object", "properties": {}}),
        title="演示工具",
        kind="action" if action else "query",
        confirm=confirm,
        check=check,
    )


async def test_full_chain_logging():
    """一次调用要留下完整链路：trace_id 贯穿、span 嵌套、事件齐全。"""
    sink = MemorySink()
    configure(sink=sink)
    set_trace_id("t-chain")

    async def handler(ctx, args):
        with span("upstream.request", url="https://legacy/api/books"):
            await asyncio.sleep(0)
        return ToolResult.success(data={"name": "张三"}, message="ok")

    spec = make_spec(handler)
    result = await Executor().execute(spec, {}, ToolContext(user=SimpleNamespace(id=1)))

    assert result.ok
    events = sink.events
    names = [event["event"] for event in events]
    assert names[0] == "tool.call"
    assert "tool.validate" in names
    assert "tool.check" in names
    assert "tool.run" in names
    assert "policy.apply" in names
    assert names[-1] == "tool.result"
    assert all(event["trace_id"] == "t-chain" for event in events)

    chain = collector.as_dict("t-chain")
    assert chain["name"] == "tool.execute"
    child_names = [child["name"] for child in chain["children"]]
    assert "tool.validate" in child_names
    assert "tool.run" in child_names
    run_span = next(child for child in chain["children"] if child["name"] == "tool.run")
    assert [child["name"] for child in run_span["children"]] == ["upstream.request"]
    assert chain["duration_ms"] >= 0


async def test_invalid_args_are_logged_and_rejected():
    sink = MemorySink()
    configure(sink=sink)
    set_trace_id("t-invalid")

    schema = JsonSchemaAdapter(
        {
            "type": "object",
            "properties": {"ip": {"type": "string"}},
            "required": ["ip"],
        }
    )

    async def handler(ctx, args):
        raise AssertionError("不应该执行")

    result = await Executor().execute(make_spec(handler, schema=schema), {}, ToolContext())
    assert not result.ok
    assert result.error.code == "invalid_args"
    invalid = [e for e in sink.events if e["event"] == "tool.validate" and not e.get("ok", True)]
    assert invalid and "ip" in invalid[0]["errors"]


async def test_write_action_waits_for_confirmation():
    calls = []

    async def handler(ctx, args):
        calls.append(args)
        return ToolResult.success(data={"done": True})

    store_executor = Executor()
    spec = make_spec(handler, action=True, confirm=True)
    registry.register(spec, replace=True)
    ctx = ToolContext(user=SimpleNamespace(id=7))

    pending = await store_executor.execute(spec, {}, ctx)
    assert pending.pending_action_id
    assert calls == [], "确认前不能执行"

    done = await store_executor.confirm(pending.pending_action_id, ctx, ok=True)
    assert done.ok and done.data == {"done": True}
    assert len(calls) == 1

    again = await store_executor.confirm(pending.pending_action_id, ctx, ok=True)
    assert not again.ok
    assert again.error.code == "not_pending"


async def test_reject_does_not_execute():
    calls = []

    async def handler(ctx, args):
        calls.append(args)
        return ToolResult.success()

    store_executor = Executor()
    spec = make_spec(handler, action=True, confirm=True)
    ctx = ToolContext(user=SimpleNamespace(id=7))

    pending = await store_executor.execute(spec, {}, ctx)
    rejected = await store_executor.confirm(pending.pending_action_id, ctx, ok=False)
    assert rejected.data["status"] == "rejected"
    assert calls == []


async def test_permission_denied_never_runs():
    async def handler(ctx, args):
        raise AssertionError("不应该执行")

    spec = make_spec(handler, check=lambda ctx: False)
    result = await Executor().execute(spec, {}, ToolContext())
    assert not result.ok
    assert result.error.code == "forbidden"


def test_policy_masks_and_blocks_fields():
    spec = ToolSpec(
        name="demo",
        handler=lambda ctx, args: ToolResult.success(),
        schema=JsonSchemaAdapter(
            {"type": "object", "properties": {}},
            meta={
                "phone": FieldMeta(mask=4),
                "id_card": FieldMeta(block=True),
            },
        ),
    )
    payload = {
        "ok": True,
        "data": {"phone": "13800001234", "id_card": "110101199001011234", "name": "张三"},
        "ui": {"type": "entity.table"},
    }
    llm_payload, mode = apply_policy(spec, payload)
    assert mode == "field"
    assert llm_payload["data"]["phone"] == "*******1234"
    assert llm_payload["data"]["id_card"] == "[已屏蔽]"
    assert llm_payload["data"]["name"] == "张三"
    assert "ui" not in llm_payload, "ui 通道不能进模型上下文"


def test_logs_never_contain_argument_values():
    from asgi_ai_toolkit.core.logging import keys_only

    sink = MemorySink()
    configure(sink=sink)
    emit("tool.call", tool="x", args={"password": "secret", "phone": "13800001234"})

    record = sink.events[0]
    assert record["args_keys"] == ["password", "phone"]
    assert "secret" not in str(record)
    assert "13800001234" not in str(record)
    assert keys_only({"a": 1}) == ["a"]


def test_structlog_backend_injects_trace_context():
    """日志由 structlog 输出，trace_id/span_id 自动带上。"""
    sink = MemorySink()
    configure(sink=sink)
    set_trace_id("t-structlog")

    emit("demo.event", tool="x", ok=True)

    record = sink.events[0]
    assert record["event"] == "demo.event"
    assert record["level"] == "info"
    assert record["trace_id"] == "t-structlog"
    assert "ts" in record, "structlog 的 TimeStamper 应写入时间"


async def test_upstream_helper_logs_and_spans():
    import httpx

    from asgi_ai_toolkit.core import upstream

    sink = MemorySink()
    configure(sink=sink)
    set_trace_id("t-upstream")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": {"id": 1}})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        with span("chat.turn") as root:
            async with upstream("erp", "GET", "https://legacy/api/orders/1", client=client) as resp:
                assert resp.status_code == 200
            chain = collector.as_dict("t-upstream")
            assert chain is not None
            assert root.span_id  # 父 span 存在

    names = [event["event"] for event in sink.events]
    assert "upstream.request" in names
    assert "upstream.response" in names
    response_event = next(e for e in sink.events if e["event"] == "upstream.response")
    assert response_event["status"] == 200
    assert response_event["ok"] is True
    assert response_event["trace_id"] == "t-upstream"


async def test_upstream_error_is_normalized():
    import httpx
    import pytest as _pytest

    from asgi_ai_toolkit.core import UpstreamError, upstream

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        with _pytest.raises(UpstreamError) as exc:
            async with upstream("erp", "POST", "https://legacy/api/x", client=client):
                pass
    assert exc.value.status == 500
    assert "boom" in exc.value.detail
