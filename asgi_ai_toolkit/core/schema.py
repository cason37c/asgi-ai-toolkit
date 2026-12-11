"""参数声明适配器：把不同校验库统一成 JSON Schema + validate。"""
from __future__ import annotations

from typing import Any

from .spec import FieldMeta

_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
}


class ToolInputError(ValueError):
    """参数校验失败。"""

    def __init__(self, errors: dict[str, str]):
        self.errors = errors
        super().__init__("; ".join(f"{key}: {msg}" for key, msg in errors.items()))


class JsonSchemaAdapter:
    """裸 JSON Schema：用于老系统 OpenAPI、YAML 声明。"""

    def __init__(self, schema: dict[str, Any], meta: dict[str, FieldMeta] | None = None):
        self.schema = schema or {"type": "object", "properties": {}}
        self._meta = meta or {}

    def json_schema(self) -> dict[str, Any]:
        return self.schema

    def field_meta(self) -> dict[str, FieldMeta]:
        return self._meta

    def validate(self, payload: dict[str, Any]) -> dict[str, Any]:
        props = self.schema.get("properties", {})
        required = set(self.schema.get("required", []))
        errors: dict[str, str] = {}

        for key in required:
            if key not in payload or payload[key] in (None, ""):
                errors[key] = "必填"

        for key, value in list(payload.items()):
            spec = props.get(key)
            if spec is None:
                continue
            expected = spec.get("type")
            py_type = _TYPES.get(expected or "")
            if py_type is not None and value is not None and not isinstance(value, py_type):
                # 允许 "1" → 1 这类宽松转换
                try:
                    if expected == "integer":
                        payload[key] = int(value)
                    elif expected == "number":
                        payload[key] = float(value)
                    elif expected == "boolean" and str(value).lower() in ("true", "false", "1", "0"):
                        payload[key] = str(value).lower() in ("true", "1")
                    elif expected == "string":
                        payload[key] = str(value)
                    else:
                        raise TypeError
                except (TypeError, ValueError):
                    errors[key] = f"类型应为 {expected}"
                    continue
            enum = spec.get("enum")
            if enum and payload[key] not in enum:
                errors[key] = f"取值必须是 {enum}"
            minimum = spec.get("minimum")
            if minimum is not None and isinstance(payload[key], (int, float)) and payload[key] < minimum:
                errors[key] = f"不能小于 {minimum}"
            maximum = spec.get("maximum")
            if maximum is not None and isinstance(payload[key], (int, float)) and payload[key] > maximum:
                errors[key] = f"不能大于 {maximum}"

        # 补默认值
        for key, spec in props.items():
            if key not in payload and "default" in spec:
                payload[key] = spec["default"]

        if errors:
            raise ToolInputError(errors)
        return payload


def mask_value(value: str, keep: int = 4) -> str:
    if keep < 0:
        raise ValueError("keep 必须是非负整数")
    text = str(value)
    if keep == 0 or len(text) <= keep:
        return "*" * len(text)
    return "*" * (len(text) - keep) + text[-keep:]
