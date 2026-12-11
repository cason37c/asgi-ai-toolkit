"""最小示例：FastAPI + 两个工具 + 全链路日志。

在仓库根目录运行：
    python -m pip install -e ".[fastapi]" uvicorn
    python -m uvicorn examples.fastapi_app:app --reload

设置 LLM_API_KEY 后可使用模型调用工具。没有密钥时使用内置回显模型。
"""
from __future__ import annotations

import os
from types import SimpleNamespace

from fastapi import FastAPI

from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core import JsonSchemaAdapter, ToolResult, tool
from asgi_ai_toolkit.core.llm import LLMChunk, LLMClient

app = FastAPI(title="asgi-ai-toolkit demo")


# ---------------------------------------------------------------- 工具
@tool(
    name="fastapi_demo_order_get",
    title="查订单",
    description="按订单号查询订单状态与金额。",
    params=JsonSchemaAdapter(
        {
            "type": "object",
            "properties": {"order_id": {"type": "integer", "title": "订单号"}},
            "required": ["order_id"],
        }
    ),
)
async def order_get(ctx, args):
    """返回一笔订单。"""
    order_id = args["order_id"]
    return ToolResult.success(
        data={"id": order_id, "status": "已发货", "amount": 128.0},
        message=f"订单 {order_id} 已发货",
    )


@tool(
    name="fastapi_demo_order_refund",
    title="退款",
    description="给订单退款。属于写操作，需要用户确认。",
    kind="action",
    confirm=True,
    risk="high",
    params=JsonSchemaAdapter(
        {
            "type": "object",
            "properties": {
                "order_id": {"type": "integer", "title": "订单号"},
                "amount": {"type": "number", "title": "金额", "minimum": 0.01},
            },
            "required": ["order_id", "amount"],
        }
    ),
    check=lambda ctx: getattr(ctx.user, "role", None) in ("lead", "admin"),
)
async def order_refund(ctx, args):
    """记录一次退款（演示用，不真的打款）。"""
    return ToolResult.success(
        data={"order_id": args["order_id"], "refunded": args["amount"]},
        message="退款已提交",
    )


# ---------------------------------------------------------------- 模型
class EchoLLM:
    """没配 API Key 时的兜底：不调用真实模型，只回显。"""

    async def chat(self, messages, tools=None, parent=None):
        last = messages[-1].get("content", "")
        yield LLMChunk(tokens=["（演示模式，未配置模型）你说：", str(last)], text="")


def build_llm():
    api_key = os.environ.get("LLM_API_KEY", "")
    if not api_key:
        return EchoLLM()
    return LLMClient(
        base_url=os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1"),
        api_key=api_key,
        model=os.environ.get("LLM_MODEL", "deepseek-chat"),
    )


def get_user(request):
    """演示：用请求头模拟登录用户。真实项目换成你的鉴权。"""
    return SimpleNamespace(id=request.headers.get("X-User-Id", "1"), role=request.headers.get("X-User-Role", "lead"))


ai = AIToolkit(
    path="/api/ai",
    title="订单助手",
    user_resolver=get_user,
    llm=build_llm(),
)
ai.install(app)


@app.get("/")
def index():
    return {"ok": True, "chat": "/api/ai/chat", "traces": "/api/ai/traces/{trace_id}"}
