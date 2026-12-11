"""数据合规：同一份结果拆成「模型可见」和「界面可见」两条通道。"""
from __future__ import annotations

import copy
from typing import Any

from .schema import mask_value
from .spec import ToolSpec

BLOCKED = "[已屏蔽]"


def _apply_rule(value: Any, field_meta: Any) -> Any:
    if getattr(field_meta, "block", False):
        return BLOCKED
    mask = getattr(field_meta, "mask", None)
    if mask is not None:
        return mask_value(value, mask)
    return value


def _mask_tree(value: Any, meta: dict[str, Any], path: str = "") -> Any:
    """递归脱敏。

    匹配规则（任一命中即脱敏）：
    * 字段名相同（任意层级），例如 ``{"phone": 4}`` 会命中嵌套里的 ``phone``
    * 点号路径相同，例如 ``{"customer.phone": 4}``
    """
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            rule = meta.get(child_path) or meta.get(str(key))
            if rule is not None:
                out[key] = _apply_rule(item, rule)
            else:
                out[key] = _mask_tree(item, meta, child_path)
        return out
    if isinstance(value, list):
        return [_mask_tree(item, meta, path) for item in value]
    return value


def apply_policy(
    spec: ToolSpec | None,
    payload: dict[str, Any],
    meta: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], str]:
    """返回 (llm_payload, mode)。

    * ``ui`` 字段永远从模型通道剥离
    * ``data`` 里的字段按 FieldMeta 递归脱敏/屏蔽
    """
    llm_payload = copy.deepcopy(payload)
    llm_payload.pop("ui", None)

    if meta is None:
        meta = {}
        if spec is not None:
            meta = spec.data_meta or spec.schema.field_meta()
    if not meta:
        return llm_payload, "none"

    data = llm_payload.get("data")
    if isinstance(data, (dict, list)):
        llm_payload["data"] = _mask_tree(data, meta)
        return llm_payload, "field"
    return llm_payload, "none"
