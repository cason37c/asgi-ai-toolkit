"""一个"老系统"：内部 API，不知道 AI 的存在。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/legacy", tags=["legacy"])

ORDERS = {
    1001: {"id": 1001, "customer_id": 1, "title": "机械键盘", "amount": 499.0, "status": "已发货"},
    1002: {"id": 1002, "customer_id": 2, "title": "显示器支架", "amount": 129.0, "status": "待发货"},
    1003: {"id": 1003, "customer_id": 1, "title": "USB-C 扩展坞", "amount": 259.0, "status": "已完成"},
}

CUSTOMERS = {
    1: {"id": 1, "name": "张三", "phone": "13800001234", "level": "金卡"},
    2: {"id": 2, "name": "李四", "phone": "13900005678", "level": "普通"},
}


@router.get("/orders")
def list_orders(q: str = "") -> dict:
    rows = [order for order in ORDERS.values() if q in order["title"]]
    return {"code": 0, "data": {"list": rows, "total": len(rows)}}


@router.get("/orders/{order_id}")
def get_order(order_id: int) -> dict:
    order = ORDERS.get(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="订单不存在")
    return {"code": 0, "data": order}


@router.post("/orders/{order_id}/refund")
def refund(order_id: int, amount: float) -> dict:
    order = ORDERS.get(order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="订单不存在")
    if amount > order["amount"]:
        raise HTTPException(status_code=400, detail="退款金额超过订单金额")
    order["status"] = "已退款"
    return {"code": 0, "data": {"order_id": order_id, "refunded": amount, "status": "已退款"}}


@router.get("/customers/{customer_id}")
def get_customer(customer_id: int) -> dict:
    customer = CUSTOMERS.get(customer_id)
    if customer is None:
        raise HTTPException(status_code=404, detail="客户不存在")
    return {"code": 0, "data": customer}
