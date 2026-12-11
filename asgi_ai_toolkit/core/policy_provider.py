"""脱敏策略扩展点：规则从哪来由使用方决定。"""
from __future__ import annotations

from typing import Protocol

from .spec import FieldMeta, ToolSpec


class PolicyProvider(Protocol):
    """返回某个工具的字段脱敏规则。

    可以是同步方法，也可以是 ``async def``——executor 两种都支持。
    """

    def meta_for(self, spec: ToolSpec) -> dict[str, FieldMeta]: ...


class DictPolicyProvider:
    """最简实现：``{"tool_name": {"phone": FieldMeta(mask=4)}}``。"""

    def __init__(self, mapping: dict[str, dict[str, FieldMeta]]) -> None:
        self.mapping = mapping

    def meta_for(self, spec: ToolSpec) -> dict[str, FieldMeta]:
        return self.mapping.get(spec.name, {})


def resolve_meta(
    spec: ToolSpec, provider: PolicyProvider | None = None
) -> dict[str, FieldMeta]:
    """优先级：外部策略 > 工具声明（data_meta）> 参数元信息。"""
    if provider is not None:
        meta = provider.meta_for(spec)
        if meta:
            return meta
    return spec.data_meta or spec.schema.field_meta()
