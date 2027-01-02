"""工具注册表：注册、按面与权限过滤、关键词查找。"""
from __future__ import annotations

import inspect

from .logging import emit
from .spec import ToolContext, ToolSpec

_REGISTRY: dict[str, ToolSpec] = {}


class ToolNameConflict(RuntimeError):
    pass


def register(spec: ToolSpec, *, replace: bool = False) -> ToolSpec:
    if spec.name in _REGISTRY and not replace:
        raise ToolNameConflict(f"工具名重复：{spec.name}")
    _REGISTRY[spec.name] = spec
    emit("tool.registered", tool=spec.name, kind=spec.kind.value, surface=sorted(spec.surface))
    return spec


def unregister(name: str) -> None:
    _REGISTRY.pop(name, None)


def all_tools() -> list[ToolSpec]:
    return list(_REGISTRY.values())


def clear() -> None:
    _REGISTRY.clear()


def get(name: str) -> ToolSpec | None:
    return _REGISTRY.get(name)


def can_use_tool(spec: ToolSpec, ctx: ToolContext) -> bool:
    if ctx.surface not in spec.surface:
        return False
    if spec.check is None:
        return True
    decision = spec.check(ctx)
    # The registry has a synchronous permission contract. Never authorize
    # a coroutine merely because it is truthy.
    if inspect.isawaitable(decision):
        if inspect.iscoroutine(decision):
            decision.close()
        return False
    return bool(decision)


def visible_tools(ctx: ToolContext) -> list[ToolSpec]:
    """面过滤 + 权限过滤。"""
    result = [spec for spec in _REGISTRY.values() if can_use_tool(spec, ctx)]
    return sorted(result, key=lambda spec: (spec.kind.value, spec.name))


def tool_schemas(ctx: ToolContext) -> list[dict]:
    return [spec.as_function_schema() for spec in visible_tools(ctx)]


def find_tools(ctx: ToolContext, keyword: str, limit: int = 8) -> list[ToolSpec]:
    keyword = (keyword or "").lower().strip()
    if not keyword:
        return []
    scored: list[tuple[int, ToolSpec]] = []
    for spec in visible_tools(ctx):
        haystack = f"{spec.name} {spec.title} {spec.description} {spec.module}".lower()
        if keyword in haystack:
            scored.append((haystack.index(keyword), spec))
    scored.sort(key=lambda item: item[0])
    return [spec for _, spec in scored[:limit]]


def describe_tool(ctx: ToolContext, name: str) -> dict | None:
    spec = _REGISTRY.get(name)
    if spec is None or not can_use_tool(spec, ctx):
        return None
    return spec.describe()
