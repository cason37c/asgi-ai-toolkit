"""链路追踪：trace_id、span、收集器。

一次请求一个 trace_id，跨 HTTP / 模型 / 工具 / 上游转发自动传递。
"""
from __future__ import annotations

import contextvars
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("ai_trace_id", default=None)
_span_stack: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "ai_span_stack", default=()
)


def new_trace_id() -> str:
    return uuid.uuid4().hex


def new_span_id() -> str:
    return uuid.uuid4().hex[:8]


def get_trace_id() -> str | None:
    return _trace_id.get()


def set_trace_id(value: str | None) -> contextvars.Token:
    return _trace_id.set(value)


def reset_trace_id(token: contextvars.Token) -> None:
    _trace_id.reset(token)


def get_parent_span() -> str | None:
    stack = _span_stack.get()
    return stack[-1] if stack else None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


@dataclass
class Span:
    """一个可观测节点。作为上下文管理器使用。"""

    name: str
    attributes: dict[str, Any] = field(default_factory=dict)
    trace_id: str = ""
    span_id: str = ""
    parent_span_id: str | None = None
    started_at: str = ""
    duration_ms: float = 0.0
    explicit_parent: str | None = None
    explicit_trace: str | None = None
    status: str = "ok"
    children: list["Span"] = field(default_factory=list)
    _token: contextvars.Token | None = None
    _t0: float = 0.0

    def __enter__(self) -> "Span":
        self.trace_id = self.explicit_trace or get_trace_id() or new_trace_id()
        self.span_id = new_span_id()
        self.parent_span_id = (
            self.explicit_parent if self.explicit_parent is not None else get_parent_span()
        )
        self.started_at = now_iso()
        self._t0 = time.perf_counter()
        self._token = _span_stack.set(_span_stack.get() + (self.span_id,))
        collector.start_span(self)
        from . import otel

        otel.start(self)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.duration_ms = round((time.perf_counter() - self._t0) * 1000, 1)
        if exc_type is not None:
            self.status = "error"
            self.attributes.setdefault("error", f"{exc_type.__name__}: {exc}")
        if self._token is not None:
            _span_stack.reset(self._token)
        collector.end_span(self)
        from . import otel

        otel.end(self)
        return False

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "started_at": self.started_at,
            "duration_ms": self.duration_ms,
            "status": self.status,
            "attributes": self.attributes,
            "children": [child.as_dict() for child in self.children],
        }


class TraceCollector:
    """内存环形缓冲：按 trace_id 保存整条链路，供 /traces/{id} 查询。"""

    def __init__(self, max_traces: int = 200) -> None:
        self.max_traces = max_traces
        self._roots: "OrderedDict[str, list[Span]]" = OrderedDict()
        self._open: dict[str, Span] = {}

    def reset(self) -> None:
        self._roots.clear()
        self._open.clear()

    def start_span(self, span: Span) -> None:
        self._open[span.span_id] = span
        if span.parent_span_id is None:
            self._roots.setdefault(span.trace_id, []).append(span)
            while len(self._roots) > self.max_traces:
                self._roots.popitem(last=False)

    def end_span(self, span: Span) -> None:
        self._open.pop(span.span_id, None)
        parent_id = span.parent_span_id
        if parent_id and parent_id in self._open:
            self._open[parent_id].children.append(span)
        elif parent_id:
            # 父节点已结束，挂到该 trace 的第一个根节点上
            roots = self._roots.get(span.trace_id) or []
            if roots:
                roots[0].children.append(span)

    def get(self, trace_id: str) -> Span | None:
        """返回该 trace 的合成根节点（方便展示整条链路）。"""
        roots = self._roots.get(trace_id) or []
        if not roots:
            return None
        if len(roots) == 1:
            return roots[0]
        merged = Span(name="trace", trace_id=trace_id, span_id=trace_id[:8])
        merged.children = list(roots)
        merged.started_at = roots[0].started_at
        merged.duration_ms = max(root.duration_ms for root in roots)
        return merged

    def as_dict(self, trace_id: str) -> dict | None:
        root = self.get(trace_id)
        return None if root is None else root.as_dict()

    def traces(self) -> list[str]:
        return list(self._roots.keys())


collector = TraceCollector()


@contextmanager
def span(name: str, *, parent: str | None = None, trace_id: str | None = None, **attributes: Any):
    """用法：with span("tool.call", tool="x") as sp: ...

    异步生成器里用 ``parent=`` 显式指定父节点，避免 contextvars 跨 yield 丢失。
    """
    sp = Span(
        name=name,
        attributes=dict(attributes),
        explicit_parent=parent,
        explicit_trace=trace_id,
    )
    with sp:
        yield sp


def current_context() -> dict[str, str | None]:
    return {"trace_id": get_trace_id(), "span_id": get_parent_span()}
