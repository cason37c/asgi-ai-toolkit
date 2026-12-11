"""合规：嵌套字段打码、上游 URL 脱敏。"""
from __future__ import annotations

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
    upstream,
)
from asgi_ai_toolkit.core.http import redact_url
from asgi_ai_toolkit.core.logging import MemorySink, reset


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
