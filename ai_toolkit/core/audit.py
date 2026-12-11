"""审计扩展点：每次工具调用结束后交给使用方处理。

库不决定审计存哪——只保证"每次调用都通知你"。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol


@dataclass
class AuditEntry:
    tool: str
    ok: bool
    status: str                 # executed / pending / denied / invalid_args / error
    latency_ms: float
    trace_id: str | None = None
    span_id: str | None = None
    user_id: str = ""
    surface: str = "app"
    args_keys: list[str] = field(default_factory=list)
    masked_fields: list[str] = field(default_factory=list)
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "ok": self.ok,
            "status": self.status,
            "latency_ms": self.latency_ms,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "user_id": self.user_id,
            "surface": self.surface,
            "args_keys": self.args_keys,
            "masked_fields": self.masked_fields,
            "error": self.error,
        }


class AuditSink(Protocol):
    async def record(self, entry: AuditEntry) -> None: ...


RecordFn = Callable[[AuditEntry], Awaitable[None] | None]


class CallbackAuditSink:
    """把任意同步/异步函数变成 AuditSink。"""

    def __init__(self, fn: RecordFn) -> None:
        self.fn = fn

    async def record(self, entry: AuditEntry) -> None:
        value = self.fn(entry)
        if hasattr(value, "__await__"):
            await value


class MemoryAuditSink:
    """测试/本地调试用。"""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    async def record(self, entry: AuditEntry) -> None:
        self.entries.append(entry)

    def clear(self) -> None:
        self.entries.clear()
