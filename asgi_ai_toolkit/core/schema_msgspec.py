"""msgspec 参数适配器（Litestar 原生路径）。"""
from __future__ import annotations

from typing import Any

import msgspec

from .schema import ToolInputError
from .spec import FieldMeta


class MsgspecAdapter:
    """参数用 msgspec.Struct。

    脱敏标记写在类属性 ``__ai_meta__`` 上：

    ```python
    class Customer(msgspec.Struct):
        name: str
        phone: str
        __ai_meta__ = {"phone": {"mask": 4}}
    ```
    """

    def __init__(self, struct: type) -> None:
        self.struct = struct

    def json_schema(self) -> dict[str, Any]:
        schema = msgspec.json.schema(self.struct)
        schema = _inline_refs(schema)
        schema.pop("title", None)
        return schema

    def field_meta(self) -> dict[str, FieldMeta]:
        raw = getattr(self.struct, "__ai_meta__", None) or {}
        meta: dict[str, FieldMeta] = {}
        for name, config in raw.items():
            if not isinstance(config, dict):
                continue
            meta[name] = FieldMeta(
                title=str(config.get("title", name)),
                description=str(config.get("description", "")),
                mask=int(config["mask"]) if config.get("mask") is not None else None,
                block=bool(config.get("block", False)),
            )
        return meta

    def validate(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            value = msgspec.convert(payload, self.struct, strict=False)
        except Exception as exc:  # noqa: BLE001 - msgspec.ValidationError
            raise ToolInputError({"__root__": str(exc)}) from exc
        return msgspec.structs.asdict(value)


def _inline_refs(node: Any) -> Any:
    """msgspec 生成的是 $ref + $defs，OpenAI 工具定义里内联更稳。"""
    defs = node.get("$defs", {}) if isinstance(node, dict) else {}

    def resolve(value: Any) -> Any:
        if isinstance(value, dict):
            ref = value.get("$ref")
            if isinstance(ref, str) and "/" in ref:
                name = ref.rsplit("/", 1)[-1]
                target = defs.get(name, {})
                return resolve({k: v for k, v in target.items() if k != "$defs"})
            return {key: resolve(item) for key, item in value.items() if key != "$defs"}
        if isinstance(value, list):
            return [resolve(item) for item in value]
        return value

    return resolve(node)
