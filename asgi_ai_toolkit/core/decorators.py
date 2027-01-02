"""工具声明：@tool 装饰器。"""
from __future__ import annotations

from typing import Any, Callable

from .registry import register
from .schema import JsonSchemaAdapter
from .spec import FieldMeta, Handler, RiskLevel, ToolKind, ToolSpec


def adapt_schema(params: Any):
    """把不同来源的参数声明统一成 SchemaAdapter。"""
    if params is None:
        return JsonSchemaAdapter({"type": "object", "properties": {}})
    if isinstance(params, dict):
        return JsonSchemaAdapter(params)

    # 已经是适配器实例
    if hasattr(params, "json_schema") and hasattr(params, "validate"):
        return params

    # Pydantic
    if hasattr(params, "model_json_schema"):
        from .schema_pydantic import PydanticAdapter

        return PydanticAdapter(params)

    # msgspec Struct
    try:
        import msgspec

        if isinstance(params, type) and issubclass(params, msgspec.Struct):
            from .schema_msgspec import MsgspecAdapter

            return MsgspecAdapter(params)
    except ImportError:  # pragma: no cover
        pass

    raise TypeError(f"无法识别的参数声明：{params!r}（支持 dict / Pydantic / msgspec.Struct）")


def tool(
    *,
    name: str | None = None,
    title: str = "",
    description: str = "",
    params: Any = None,
    kind: ToolKind | str = ToolKind.QUERY,
    risk: RiskLevel | str = RiskLevel.LOW,
    surface: frozenset[str] | set[str] | tuple[str, ...] = ("app",),
    confirm: bool | None = None,
    module: str = "业务功能",
    data_target: str = "",
    check: Callable[[Any], bool] | None = None,
    mask: dict[str, Any] | None = None,
    guard: Any = None,
):
    """把同步或异步函数注册成工具。同步函数通过 asyncio.to_thread 运行。

    函数签名：``async def fn(ctx: ToolContext, args: dict) -> ToolResult``
    注册名默认是函数名。重名时用 ``name`` 指定唯一名称。
    """

    def decorator(func: Handler) -> Handler:
        doc = (func.__doc__ or "").strip()
        first_line = doc.splitlines()[0] if doc else ""
        spec = ToolSpec(
            name=name or func.__name__,
            handler=func,
            schema=adapt_schema(params),
            title=title or first_line or (name or func.__name__),
            description=description or doc,
            kind=ToolKind(kind),
            risk=RiskLevel(risk),
            surface=frozenset(surface),
            confirm=(ToolKind(kind) is ToolKind.ACTION) if confirm is None else confirm,
            module=module,
            data_target=data_target,
            check=check,
            data_meta=_data_meta(mask),
            guard=guard,
        )
        register(spec)
        func.__ai_spec__ = spec  # type: ignore[attr-defined]
        return func

    return decorator


def _data_meta(mask: dict[str, Any] | None) -> dict[str, FieldMeta]:
    """mask={"phone": 4, "id_card": {"block": True}}"""
    meta: dict[str, FieldMeta] = {}
    for key, config in (mask or {}).items():
        if isinstance(config, int):
            meta[key] = FieldMeta(title=key, mask=config)
        elif isinstance(config, dict):
            meta[key] = FieldMeta(
                title=str(config.get("title", key)),
                mask=config.get("mask"),
                block=bool(config.get("block", False)),
            )
    return meta
