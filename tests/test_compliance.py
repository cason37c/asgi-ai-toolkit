"""合规：嵌套字段打码、上游 URL 脱敏。"""
from __future__ import annotations

import json

import httpx
import pytest

from asgi_ai_toolkit.core import (
    FieldMeta,
    JsonSchemaAdapter,
    ToolResult,
    ToolSpec,
    apply_policy,
    collector,
    configure,
    registry,
    upstream,
)
from asgi_ai_toolkit.core.agent import ChatAgent
from asgi_ai_toolkit.core.http import redact_url
from asgi_ai_toolkit.core.llm import LLMChunk
from asgi_ai_toolkit.core.logging import MemorySink, reset
from asgi_ai_toolkit.core.spec import ToolContext


@pytest.fixture(autouse=True)
def clean():
    collector.reset()
    reset()
    yield
    collector.reset()
    reset()


def _spec(meta):
    return ToolSpec(
        name="customer",
        handler=lambda ctx, args: ToolResult.success(),
        schema=JsonSchemaAdapter({"type": "object", "properties": {}}),
        data_meta=meta,
    )


def test_nested_fields_are_masked():
    """嵌套结构里的同名字段也要打码，不能只看第一层。"""
    payload = {
        "ok": True,
        "data": {
            "customer": {"name": "张三", "phone": "13800001234"},
            "contacts": [{"phone": "13900005678"}],
            "id_card": "110101199001011234",
        },
    }
    llm, mode = apply_policy(
        _spec({"phone": FieldMeta(mask=4), "id_card": FieldMeta(block=True)}),
        payload,
    )

    assert mode == "field"
    assert llm["data"]["customer"]["phone"] == "*******1234"
    assert llm["data"]["contacts"][0]["phone"] == "*******5678"
    assert llm["data"]["id_card"] == "[已屏蔽]"
    assert llm["data"]["customer"]["name"] == "张三"


def test_dotted_path_only_masks_the_target():
    payload = {"ok": True, "data": {"phone": "13800001234", "customer": {"phone": "13900005678"}}}
    llm, _ = apply_policy(_spec({"customer.phone": FieldMeta(mask=4)}), payload)

    assert llm["data"]["phone"] == "13800001234", "顶层 phone 不应被点号规则命中"
    assert llm["data"]["customer"]["phone"] == "*******5678"


def test_ui_channel_survives_masking():
    payload = {
        "ok": True,
        "data": {"phone": "13800001234"},
        "ui": {"type": "entity.detail", "props": {"fields": [{"key": "phone", "value": "13800001234"}]}},
    }
    llm, _ = apply_policy(_spec({"phone": FieldMeta(mask=4)}), payload)

    assert "ui" not in llm, "ui 通道不能进模型"
    assert payload["ui"]["props"]["fields"][0]["value"] == "13800001234", "原始 payload 不应被改坏"


@pytest.mark.parametrize("missing_model_payload", [False, True])
async def test_model_receives_only_the_model_payload(missing_model_payload):
    phone = "13800001234"

    def handler(ctx, args):
        return ToolResult.success(data={"phone": phone}, ui={"phone": phone})

    class Model:
        async def chat(self, messages, tools=None, parent=None):
            if messages[-1]["role"] == "user":
                yield LLMChunk(tool_calls=[{"id": "call", "name": "customer", "arguments": "{}"}])
            else:
                self.tool_message = json.loads(messages[-1]["content"])
                yield LLMChunk(tokens=["完成"])

    class ExecutorWithoutModelPayload:
        async def execute(self, spec, args, ctx):
            return handler(ctx, args)

    spec = ToolSpec(
        name="customer",
        handler=handler,
        schema=JsonSchemaAdapter({"type": "object", "properties": {}}),
        data_meta={"phone": FieldMeta(mask=0)},
    )
    model = Model()
    executor = ExecutorWithoutModelPayload() if missing_model_payload else None
    registry.register(spec)
    try:
        events = [
            event async for event in ChatAgent(model, executor=executor).run(
                [{"role": "user", "content": "查客户"}], ToolContext()
            )
        ]
    finally:
        registry.unregister(spec.name)

    result = next(event["data"] for event in events if event["event"] == "tool_result")
    assert result["data"]["phone"] == result["ui"]["phone"] == phone
    assert "ui" not in model.tool_message
    assert phone not in json.dumps(model.tool_message)
    if missing_model_payload:
        assert model.tool_message["error"] == "tool_result_unavailable"
    else:
        assert model.tool_message["data"]["phone"] == "*" * len(phone)


def test_negative_field_mask_is_rejected():
    with pytest.raises(ValueError, match="mask"):
        FieldMeta(mask=-1)


def test_redact_url_strips_userinfo_and_query_values():
    url = "https://user:pass@legacy/api/orders?token=abc123&phone=13800001234&page=2"
    safe = redact_url(url)

    assert "abc123" not in safe
    assert "13800001234" not in safe
    assert "user:pass" not in safe
    assert "token=***" in safe
    assert "phone=***" in safe
    assert safe.startswith("https://legacy/api/orders")


async def test_upstream_logs_redacted_url():
    sink = MemorySink()
    configure(sink=sink)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        async with upstream(
            "erp",
            "GET",
            "https://legacy/api/orders?phone=13800001234&token=secret",
            client=client,
        ) as resp:
            assert resp.status_code == 200

    request_event = next(event for event in sink.events if event["event"] == "upstream.request")
    assert "13800001234" not in str(request_event)
    assert "secret" not in str(request_event)
    assert request_event["url"].endswith("phone=***&token=***")
