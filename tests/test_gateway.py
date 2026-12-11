"""网关示例的端到端测试：老系统接口 → 工具 → 模型 → 确认 → 打码。"""
from __future__ import annotations

import importlib
import json

import pytest
from fastapi.testclient import TestClient

from asgi_ai_toolkit.core import collector, registry
from asgi_ai_toolkit.core.logging import MemorySink, configure, reset
from examples.gateway import tools as gateway_tools
from examples.gateway.app import create_app
from examples.gateway.mock_legacy import ORDERS


class ScriptedLLM:
    """按脚本依次返回：{"tool": name, "args": {...}} 或 {"text": "..."}。"""

    def __init__(self, script):
        self.script = list(script)
        self.calls = 0

    async def chat(self, messages, tools=None, parent=None):
        from asgi_ai_toolkit.core.llm import LLMChunk

        step = self.script[min(self.calls, len(self.script) - 1)]
        self.calls += 1
        if "tool" in step:
            yield LLMChunk(
                tool_calls=[
                    {
                        "id": f"call_{self.calls}",
                        "name": step["tool"],
                        "arguments": json.dumps(step.get("args", {})),
                    }
                ]
            )
        else:
            yield LLMChunk(tokens=[step["text"]], text=step["text"])


@pytest.fixture(autouse=True)
def clean():
    registry.clear()
    importlib.reload(gateway_tools)  # 模块级 @tool 重新注册
    collector.reset()
    reset()
    configure(sink=MemorySink())
    ORDERS[1001]["status"] = "已发货"
    yield
    registry.clear()
    collector.reset()
    reset()


def build(llm) -> TestClient:
    return TestClient(create_app(llm=llm))


def chat(client: TestClient, message: str, role: str = "lead") -> str:
    response = client.post("/api/ai/chat", json={"message": message}, headers={"X-User-Role": role})
    assert response.status_code == 200
    return response.text


def event_data(body: str, event: str) -> list[dict]:
    frames = [frame for frame in body.split("\n\n") if f"event: {event}" in frame]
    result = []
    for frame in frames:
        line = next(line for line in frame.splitlines() if line.startswith("data: "))
        result.append(json.loads(line[6:]))
    return result


def test_gateway_serves_panel():
    response = build(ScriptedLLM([{"text": "ok"}])).get("/")
    assert response.status_code == 200
    assert "订单助手" in response.text


def test_capabilities_depend_on_role():
    c = build(ScriptedLLM([{"text": "ok"}]))
    lead = [t["name"] for t in c.get("/api/ai/capabilities", headers={"X-User-Role": "lead"}).json()["tools"]]
    viewer = [t["name"] for t in c.get("/api/ai/capabilities", headers={"X-User-Role": "viewer"}).json()["tools"]]

    assert "order_refund" in lead
    assert "order_refund" not in viewer, "普通员工不应看到退款工具"
    assert "order_search" in viewer


def test_search_goes_through_legacy_api():
    c = build(
        ScriptedLLM([{"tool": "order_search", "args": {"keyword": "键盘"}}, {"text": "找到 1 笔"}])
    )
    body = chat(c, "查一下键盘的订单")

    results = event_data(body, "tool_result")
    assert results and results[0]["tool"] == "order_search"
    assert results[0]["data"][0]["title"] == "机械键盘"
    assert "找到 1 笔" in body


def test_refund_needs_confirmation_then_executes():
    c = build(ScriptedLLM([{"tool": "order_refund", "args": {"order_id": 1001, "amount": 100}}]))
    body = chat(c, "给 1001 退 100 元")

    results = event_data(body, "tool_result")
    action_id = results[0]["pending_action_id"]
    assert action_id
    assert ORDERS[1001]["status"] == "已发货", "确认前不能真的退款"

    confirmed = c.post(f"/api/ai/actions/{action_id}/confirm", headers={"X-User-Role": "lead"})
    assert confirmed.status_code == 200
    assert confirmed.json()["ok"] is True
    assert ORDERS[1001]["status"] == "已退款"


def test_viewer_cannot_use_refund_tool():
    c = build(
        ScriptedLLM(
            [{"tool": "order_refund", "args": {"order_id": 1001, "amount": 10}}, {"text": "没有权限"}]
        )
    )
    body = chat(c, "退款", role="viewer")
    results = event_data(body, "tool_result")
    assert results[0]["ok"] is False
    assert ORDERS[1001]["status"] == "已发货"


def test_customer_phone_masked_for_model_but_full_in_ui():
    c = build(ScriptedLLM([{"tool": "customer_get", "args": {"customer_id": 1}}, {"text": "手机号已打码"}]))
    body = chat(c, "客户 1 的手机号")

    result = event_data(body, "tool_result")[0]
    assert result["model"]["data"]["phone"] == "*******1234", "模型侧必须打码"
    assert result["data"]["phone"] == "13800001234", "界面侧拿完整值"
    assert any(f["value"] == "13800001234" for f in result["ui"]["props"]["fields"]), "界面卡片应给完整值"

    # 模型拿到的 tool 消息必须是打码后的
    model_view = json.dumps(result["model"], ensure_ascii=False)
    assert "13800001234" not in model_view


def test_trace_is_queryable():
    c = build(ScriptedLLM([{"tool": "order_search", "args": {"keyword": "键盘"}}, {"text": "ok"}]))
    response = c.post(
        "/api/ai/chat",
        json={"message": "查订单"},
        headers={"X-User-Role": "lead", "X-Trace-Id": "gw-trace"},
    )
    assert response.headers["x-trace-id"] == "gw-trace"

    trace = c.get("/api/ai/traces/gw-trace").json()
    assert trace["name"] == "chat.turn"
    names = [child["name"] for child in trace["children"]]
    assert "tool.execute" in names
    assert "upstream.call" in json.dumps(trace), "上游调用也要在链路里"
