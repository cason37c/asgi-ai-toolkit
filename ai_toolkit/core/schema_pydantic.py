"""Pydantic 参数适配器。"""
from __future__ import annotations

from typing import Any

from .schema import ToolInputError
from .spec import FieldMeta


class PydanticAdapter:
    def __init__(self, model: type) -> None:
        self.model = model

    def json_schema(self) -> dict[str, Any]:
        schema = self.model.model_json_schema()
        schema.pop("title", None)
        return schema

    def field_meta(self) -> dict[str, FieldMeta]:
        meta: dict[str, FieldMeta] = {}
        for name, info in self.model.model_fields.items():
            extra = (info.json_schema_extra or {}) if isinstance(info.json_schema_extra, dict) else {}
            ai = extra.get("ai", {}) if isinstance(extra, dict) else {}
            mask = ai.get("mask") if isinstance(ai, dict) else None
            block = bool(ai.get("block")) if isinstance(ai, dict) else False
            if mask is None and block is False:
                continue
            meta[name] = FieldMeta(
                title=info.title or name,
                description=info.description or "",
                mask=int(mask) if mask is not None else None,
                block=block,
            )
        return meta

    def validate(self, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            model = self.model.model_validate(payload)
        except Exception as exc:  # noqa: BLE001 - pydantic 的 ValidationError
            errors: dict[str, str] = {}
            for item in getattr(exc, "errors", lambda: [])():
                loc = ".".join(str(part) for part in item.get("loc", ())) or "__root__"
                errors[loc] = item.get("msg", "参数不合法")
            if not errors:
                errors["__root__"] = str(exc)
            raise ToolInputError(errors) from exc
        return model.model_dump()
