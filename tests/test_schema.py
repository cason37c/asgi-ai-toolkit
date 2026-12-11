"""参数适配：Pydantic / msgspec / JSON Schema 三条路径。"""
from __future__ import annotations

import msgspec
import pytest
from pydantic import BaseModel, Field

from asgi_ai_toolkit.core import JsonSchemaAdapter, ToolInputError
from asgi_ai_toolkit.core.schema_msgspec import MsgspecAdapter
from asgi_ai_toolkit.core.schema_pydantic import PydanticAdapter


class BlockIp(BaseModel):
    ip: str = Field(title="IP 地址", description="要封禁的 IP")
    minutes: int = Field(default=60, ge=1, le=43200, title="时长")
    phone: str = Field(default="", json_schema_extra={"ai": {"mask": 4}})


class Customer(msgspec.Struct):
    name: str
    phone: str
    __ai_meta__ = {"phone": {"mask": 4, "title": "手机号"}}


def test_pydantic_schema_validate_and_meta():
    adapter = PydanticAdapter(BlockIp)
    schema = adapter.json_schema()
    assert schema["properties"]["ip"]["title"] == "IP 地址"
    assert schema["properties"]["minutes"]["default"] == 60

    parsed = adapter.validate({"ip": "1.2.3.4", "minutes": "30"})
    assert parsed["minutes"] == 30

    with pytest.raises(ToolInputError) as exc:
        adapter.validate({"ip": "1.2.3.4", "minutes": 0})
    assert "minutes" in exc.value.errors

    meta = adapter.field_meta()
    assert meta["phone"].mask == 4


def test_msgspec_schema_validate_and_meta():
    adapter = MsgspecAdapter(Customer)
    schema = adapter.json_schema()
    assert schema["type"] == "object"
    assert "phone" in schema["properties"]

    parsed = adapter.validate({"name": "张三", "phone": "13800001234"})
    assert parsed == {"name": "张三", "phone": "13800001234"}

    with pytest.raises(ToolInputError):
        adapter.validate({"phone": "13800001234"})

    meta = adapter.field_meta()
    assert meta["phone"].mask == 4
    assert meta["phone"].title == "手机号"


def test_json_schema_coerces_and_defaults():
    adapter = JsonSchemaAdapter(
        {
            "type": "object",
            "properties": {
                "page": {"type": "integer", "default": 1},
                "keyword": {"type": "string"},
                "status": {"type": "string", "enum": ["open", "closed"]},
            },
            "required": ["keyword"],
        }
    )
    parsed = adapter.validate({"keyword": "订单", "page": "3", "status": "open"})
    assert parsed["page"] == 3
    assert parsed["status"] == "open"

    with pytest.raises(ToolInputError):
        adapter.validate({"page": 1})
    with pytest.raises(ToolInputError):
        adapter.validate({"keyword": "x", "status": "unknown"})
