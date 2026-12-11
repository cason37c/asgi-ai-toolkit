"""Litestar 快速入门，使用 msgspec 参数与回显模型。

在仓库根目录运行：

    python -m pip install -e ".[litestar]" uvicorn
    python -m uvicorn examples.litestar_quickstart:app --reload
"""
import msgspec
from litestar import Litestar

from asgi_ai_toolkit.adapters.litestar import LitestarToolkit
from asgi_ai_toolkit.core import ToolResult, tool

from .echo_llm import EchoLLM


class OrderQuery(msgspec.Struct):
    order_id: int


@tool(name="litestar_quickstart_order_get", title="查订单", description="按订单号查询订单状态。", params=OrderQuery)
async def order_get(ctx, args):
    return ToolResult.success(data={"id": args["order_id"], "status": "已发货"})


ai = LitestarToolkit(path="/api/ai", llm=EchoLLM())
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
