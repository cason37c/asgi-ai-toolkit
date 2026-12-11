"""FastAPI 快速入门，使用回显模型验证 SSE。

在仓库根目录运行：

    python -m pip install -e ".[fastapi]" uvicorn
    python -m uvicorn examples.fastapi_quickstart:app --reload

在另一个终端请求：

    curl -N -X POST http://127.0.0.1:8000/api/ai/chat \
      -H 'Content-Type: application/json' -d '{"message":"你好"}'
"""
from fastapi import FastAPI
from pydantic import BaseModel, Field

from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core import ToolResult, tool

from .echo_llm import EchoLLM


class OrderQuery(BaseModel):
    order_id: int = Field(title="订单号")


@tool(name="fastapi_quickstart_order_get", title="查订单", description="按订单号查询订单状态。", params=OrderQuery)
async def order_get(ctx, args):
    return ToolResult.success(data={"id": args["order_id"], "status": "已发货"})


app = FastAPI(title="FastAPI + asgi-ai-toolkit")
AIToolkit(path="/api/ai", llm=EchoLLM()).install(app)
