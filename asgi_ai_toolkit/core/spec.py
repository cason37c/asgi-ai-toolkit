"""工具的核心数据结构：与 Web 框架、校验库无关。"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable, Protocol


class ToolKind(str, Enum):
    QUERY = "query"
    ACTION = "action"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


@dataclass
class FieldMeta:
    """字段对模型的暴露方式。"""

    title: str = ""
    description: str = ""
    mask: int | None = None      # 保留末几位，其余用 * 代替
    block: bool = False          # 整个值替换为 [已屏蔽]

    def __post_init__(self) -> None:
        if self.mask is not None and (not isinstance(self.mask, int) or self.mask < 0):
            raise ValueError("mask 必须是非负整数")


@dataclass
class ToolContext:
    """一次工具调用的上下文。"""

    user: Any = None
    request: Any = None
    surface: str = "app"
    trace_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    action_id: str | None = None  # 确认执行时的动作 ID，可作为下游幂等键

    def has_role(self, *roles: str) -> bool:
        getter = getattr(self.user, "roles", None)
        if getter is None:
            return False
        current = getter() if callable(getter) else getter
        return bool(set(current) & set(roles))


@dataclass
class ToolError:
    code: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


@dataclass
class ToolResult:
    ok: bool = True
    data: Any = None
    message: str = ""
    ui: dict[str, Any] | None = None
    error: ToolError | None = None
    pending_action_id: str | None = None
    model_payload: dict[str, Any] | None = None

    @classmethod
    def success(cls, data: Any = None, message: str = "", ui: dict[str, Any] | None = None) -> "ToolResult":
        return cls(ok=True, data=data, message=message, ui=ui)

    @classmethod
    def failure(cls, code: str, message: str) -> "ToolResult":
        return cls(ok=False, error=ToolError(code=code, message=message))

    @classmethod
    def not_found(cls, message: str = "没有找到数据") -> "ToolResult":
        return cls.failure("not_found", message)

    @classmethod
    def denied(cls, message: str = "没有权限执行这个操作") -> "ToolResult":
        return cls.failure("forbidden", message)


class SchemaAdapter(Protocol):
    """参数声明的统一入口：JSON Schema + 校验 + 字段元信息。"""

    def json_schema(self) -> dict[str, Any]: ...

    def validate(self, payload: dict[str, Any]) -> dict[str, Any]: ...

    def field_meta(self) -> dict[str, FieldMeta]: ...


CheckFn = Callable[[ToolContext], bool]
Handler = Callable[[ToolContext, dict[str, Any]], Awaitable[ToolResult] | ToolResult]


@dataclass
class ToolSpec:
    name: str
    handler: Handler
    schema: SchemaAdapter
    title: str = ""
    description: str = ""
    kind: ToolKind = ToolKind.QUERY
    risk: RiskLevel = RiskLevel.LOW
    surface: frozenset[str] = frozenset({"app"})
    confirm: bool = False
    module: str = "业务功能"
    data_target: str = ""
    check: CheckFn | None = None
    data_meta: dict[str, "FieldMeta"] = field(default_factory=dict)
    guard: Any = None              # 可选：写操作基线采集/确认前重算钩子

    def __post_init__(self) -> None:
        if not isinstance(self.description, str):
            raise TypeError(
                f"工具 {self.name!r} 的 description 必须是字符串，收到 {type(self.description).__name__}。"
                "请检查 description= 参数是否在字符串后多写了逗号。"
            )
        self.kind = ToolKind(self.kind)
        self.risk = RiskLevel(self.risk)
        self.surface = frozenset(self.surface)

    @property
    def needs_confirm(self) -> bool:
        return self.kind is ToolKind.ACTION and self.confirm

    def as_function_schema(self) -> dict[str, Any]:
        """OpenAI tools 格式。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description or self.title or self.name,
                "parameters": self.schema.json_schema(),
            },
        }

    def describe(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "kind": self.kind.value,
            "risk": self.risk.value,
            "surface": sorted(self.surface),
            "confirm": self.needs_confirm,
            "module": self.module,
            "parameters": self.schema.json_schema(),
        }
