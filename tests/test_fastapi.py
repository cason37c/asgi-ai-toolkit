"""FastAPI 适配测试：SSE 对话、工具调用、确认流、链路查询。"""
from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from asgi_ai_toolkit.adapters.fastapi import AIToolkit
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
    """第一次返回工具调用，第二次返回文本。"""

    def __init__(self) -> None:
        self.calls = 0
        self.seen_tools: list[str] = []

    async def chat(self, messages, tools=None, parent=None):
        from asgi_ai_toolkit.core.llm import LLMChunk

        self.calls += 1
        self.seen_tools = [tool["function"]["name"] for tool in (tools or [])]
        if self.calls == 1:
            yield LLMChunk(
                tool_calls=[
                    {
                        "id": "call_1",
                        "name": "book_search",
                        "arguments": json.dumps({"keyword": "数据库"}),
                    }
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
    sink = MemorySink()
    configure(sink=sink)

    async def handler(ctx, args):
        return ToolResult.success(
            data={"title": "数据库系统概念", "phone": "13800001234"},
            message="找到 1 本",
        )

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
            description="按关键词查图书",
        )
    )

    app = FastAPI()
    ai = AIToolkit(llm=FakeLLM(), executor=Executor())
    ai.install(app)
    test_client = TestClient(app)
    test_client.sink = sink
    return test_client


def test_chat_streams_tool_call_and_answer(client):
    response = client.post("/api/ai/chat", json={"message": "帮我查数据库的书"})
    assert response.status_code == 200
    body = response.text

    assert "event: tool_start" in body
    assert "event: tool_result" in body
    assert "event: done" in body
    assert "找到 1 本" in body

    events = [line for line in body.splitlines() if line.startswith("event: ")]
    assert events[0] == "event: tool_start"


def test_trace_id_propagates_and_is_queryable(client):
    response = client.post("/api/ai/chat", json={"message": "查书"}, headers={"X-Trace-Id": "trace-test"})
    assert response.headers["X-Trace-Id"] == "trace-test"

    trace = client.get("/api/ai/traces/trace-test")
    assert trace.status_code == 200
    data = trace.json()
    assert data["trace_id"] == "trace-test"
    assert data["name"] == "chat.turn"
    children = [child["name"] for child in data["children"]]
    assert "tool.execute" in children
    assert "llm.call" in children

    tool_span = next(child for child in data["children"] if child["name"] == "tool.execute")
    assert tool_span["attributes"]["tool"] == "book_search"


def test_capabilities_respect_surface(client):
    body = client.get("/api/ai/capabilities").json()
    assert [tool["name"] for tool in body["tools"]] == ["book_search"]
    assert body["tools"][0]["parameters"]["properties"]["keyword"]["title"] == "关键词"
