"""Litestar 适配测试：msgspec 参数、SSE、链路。"""
from __future__ import annotations

import json

import pytest
from litestar import Litestar
from litestar.testing import TestClient

from asgi_ai_toolkit.adapters.litestar import LitestarToolkit
from asgi_ai_toolkit.core import (
    Executor,
    JsonSchemaAdapter,
    ToolResult,
    ToolSpec,
    collector,
    configure,
    registry,
)
from asgi_ai_toolkit.core.logging import MemorySink, reset


class FakeLLM:
    def __init__(self) -> None:
        self.calls = 0
        self.seen: list[str] = []

    async def chat(self, messages, tools=None, parent=None):
        from asgi_ai_toolkit.core.llm import LLMChunk

        self.calls += 1
        self.seen = [tool["function"]["name"] for tool in (tools or [])]
        if self.calls == 1:
            yield LLMChunk(
                tool_calls=[
                    {"id": "c1", "name": "book_search", "arguments": json.dumps({"keyword": "数据库"})}
                ]
            )
        else:
            yield LLMChunk(tokens=["找到 1 本"], text="找到 1 本")


@pytest.fixture(autouse=True)
def clean():
    registry.clear()
    collector.reset()
    reset()
    yield
    registry.clear()
    collector.reset()
    reset()


@pytest.fixture
def client():
    configure(sink=MemorySink())

    async def handler(ctx, args):
        return ToolResult.success(data={"title": "数据库系统概念"}, message="找到 1 本")

    registry.register(
        ToolSpec(
            name="book_search",
            handler=handler,
            schema=JsonSchemaAdapter(
                {
                    "type": "object",
                    "properties": {"keyword": {"type": "string", "title": "关键词"}},
                    "required": ["keyword"],
                }
            ),
            title="查图书",
        )
    )

    ai = LitestarToolkit(llm=FakeLLM(), executor=Executor())
    app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
    return TestClient(app=app)


def test_chat_works_on_litestar(client):
    response = client.post("/api/ai/chat", json={"message": "帮我查数据库的书"})
    assert response.status_code == 200
    body = response.text
    assert "event: tool_start" in body
    assert "event: tool_result" in body
    assert "找到 1 本" in body


def test_capabilities_and_trace(client):
    response = client.post(
        "/api/ai/chat", json={"message": "查书"}, headers={"X-Trace-Id": "ls-trace"}
    )
    assert response.headers["x-trace-id"] == "ls-trace"

    capabilities = client.get("/api/ai/capabilities").json()
    assert [tool["name"] for tool in capabilities["tools"]] == ["book_search"]

    trace = client.get("/api/ai/traces/ls-trace")
    assert trace.status_code == 200
    data = trace.json()
    assert data["name"] == "chat.turn"
    children = [child["name"] for child in data["children"]]
    assert "tool.execute" in children
    assert "llm.call" in children
