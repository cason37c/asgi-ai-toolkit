"""参数来源 × 框架：FastAPI+Pydantic、Litestar+msgspec、Litestar+Pydantic。"""
from __future__ import annotations

import msgspec
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from litestar import Litestar
from litestar.plugins.pydantic import PydanticPlugin
from litestar.testing import TestClient as LitestarClient
from pydantic import BaseModel, Field

from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.adapters.litestar import LitestarToolkit
from asgi_ai_toolkit.core import (
    ToolResult,
    ToolSpec,
    collector,
    configure,
    register,
    registry,
)
from asgi_ai_toolkit.core.logging import MemorySink, reset
from asgi_ai_toolkit.core.schema_msgspec import MsgspecAdapter
from asgi_ai_toolkit.core.schema_pydantic import PydanticAdapter


class PydanticQuery(BaseModel):
    order_id: int = Field(title="订单号", description="订单主键")


class MsgspecQuery(msgspec.Struct):
    order_id: int


@pytest.fixture(autouse=True)
def clean():
    registry.clear()
    collector.reset()
    reset()
    yield
    registry.clear()
    collector.reset()
    reset()


async def _handler(ctx, args):
    return ToolResult.success(data={"id": args["order_id"]})


def _spec(schema, name="order_get"):
    return ToolSpec(
        name=name,
        handler=_handler,
        schema=schema,
        title="查订单",
        description="按订单号查询",
    )


def test_fastapi_with_pydantic():
    configure(sink=MemorySink())
    register(_spec(PydanticAdapter(PydanticQuery)))
    ai = AIToolkit(llm=None)
    app = FastAPI()
    ai.install(app)

    body = TestClient(app).get("/api/ai/capabilities").json()
    assert body["tools"][0]["parameters"]["properties"]["order_id"]["title"] == "订单号"


def test_litestar_with_msgspec():
    configure(sink=MemorySink())
    register(_spec(MsgspecAdapter(MsgspecQuery)))
    ai = LitestarToolkit(llm=None)
    app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)

    body = LitestarClient(app=app).get("/api/ai/capabilities").json()
    assert body["tools"][0]["parameters"]["properties"]["order_id"]["type"] == "integer"


def test_litestar_with_pydantic():
    configure(sink=MemorySink())
    register(_spec(PydanticAdapter(PydanticQuery)))
    ai = LitestarToolkit(llm=None)
    app = Litestar(
        route_handlers=[ai.router],
        middleware=ai.middleware,
        plugins=[PydanticPlugin()],
    )

    body = LitestarClient(app=app).get("/api/ai/capabilities").json()
    assert body["tools"][0]["parameters"]["properties"]["order_id"]["title"] == "订单号"
