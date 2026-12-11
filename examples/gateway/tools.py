"""把老系统的接口变成 AI 工具：写普通函数 + upstream()，没有声明式魔法。"""
from __future__ import annotations

import httpx
from pydantic import BaseModel, Field

from ai_toolkit.core import ToolContext, ToolResult, tool, upstream

BASE = "http://127.0.0.1:8080/legacy"

_shared_client: httpx.AsyncClient | None = None


def configure_client(client: httpx.AsyncClient | None) -> None:
    """演示/测试用：注入一个走 ASGI 内部的 client，避免真的开端口。"""
    global _shared_client
    _shared_client = client


class SearchQuery(BaseModel):
    keyword: str = Field(default="", title="关键词", description="订单标题里的关键词，留空表示全部")


class OrderQuery(BaseModel):
    order_id: int = Field(title="订单号")


class RefundArgs(BaseModel):
    order_id: int = Field(title="订单号")
    amount: float = Field(title="退款金额", gt=0)


class CustomerQuery(BaseModel):
    customer_id: int = Field(title="客户号")


def _is_lead(ctx: ToolContext) -> bool:
    return getattr(ctx.user, "role", "") in ("lead", "admin")


@tool(title="搜索订单", description="按关键词搜索订单，返回订单号、标题、金额、状态。", params=SearchQuery)
async def order_search(ctx: ToolContext, args: SearchQuery):
    async with upstream(
        "legacy", "GET", f"{BASE}/orders", params={"q": args["keyword"]}, client=_shared_client
    ) as resp:
        rows = resp.json()["data"]["list"]
    return ToolResult.success(data=rows, message=f"找到 {len(rows)} 笔订单")


@tool(title="查订单", description="按订单号查询一笔订单的详情。", params=OrderQuery)
async def order_get(ctx: ToolContext, args: OrderQuery):
    async with upstream(
        "legacy", "GET", f"{BASE}/orders/{args["order_id"]}", client=_shared_client
    ) as resp:
        order = resp.json()["data"]
    return ToolResult.success(data=order, message=f"订单 {order['id']}：{order['status']}")


@tool(
    title="退款",
    description="给订单退款。写操作，需要用户确认；只有主管能执行。",
    params=RefundArgs,
    kind="action",
    confirm=True,
    risk="high",
    check=_is_lead,
)
async def order_refund(ctx: ToolContext, args: RefundArgs):
    async with upstream(
        "legacy",
        "POST",
        f"{BASE}/orders/{args["order_id"]}/refund",
        params={"amount": args["amount"]},
        client=_shared_client,
    ) as resp:
        data = resp.json()["data"]
    return ToolResult.success(data=data, message=f"已退款 {data['refunded']} 元")


@tool(
    title="查客户",
    description="按客户号查询客户信息。手机号受保护：模型只能看到后四位。",
    params=CustomerQuery,
    mask={"phone": 4},
)
async def customer_get(ctx: ToolContext, args: CustomerQuery):
    async with upstream(
        "legacy", "GET", f"{BASE}/customers/{args["customer_id"]}", client=_shared_client
    ) as resp:
        customer = resp.json()["data"]

    # 界面卡片拿完整值；模型只拿到 data（会被 mask 打码）
    ui = {
        "type": "entity.detail",
        "props": {
            "title": f"客户 {customer['name']}",
            "fields": [
                {"key": "name", "label": "姓名", "value": customer["name"]},
                {"key": "phone", "label": "手机号", "value": customer["phone"]},
                {"key": "level", "label": "等级", "value": customer["level"]},
            ],
        },
    }
    return ToolResult.success(data=customer, message="手机号仅界面可见", ui=ui)
