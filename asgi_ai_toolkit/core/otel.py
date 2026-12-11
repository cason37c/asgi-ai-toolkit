"""OpenTelemetry 可选导出。

没装 ``opentelemetry-api`` 时完全不影响使用；装了并调 ``configure_otel()`` 后，
每个 span 会同步生成一条 OTel span（父子关系按我们的 span 树连）。
"""
from __future__ import annotations

from typing import Any

try:  # pragma: no cover - 取决于是否安装
    from opentelemetry import trace as otel_trace
    from opentelemetry.trace import Status, StatusCode

    _AVAILABLE = True
except ImportError:  # pragma: no cover
    otel_trace = None  # type: ignore[assignment]
    Status = StatusCode = None  # type: ignore[assignment]
    _AVAILABLE = False

_enabled = False
_tracer: Any = None
_spans: dict[str, Any] = {}


def available() -> bool:
    return _AVAILABLE


def is_enabled() -> bool:
    return _enabled and _AVAILABLE


def configure(service_name: str = "asgi-ai-toolkit", tracer_provider=None) -> None:
    """启用 OTel 导出；tracer_provider 不传则用全局的。"""
    if not _AVAILABLE:
        raise RuntimeError("需要先安装 opentelemetry-api")
    global _tracer, _enabled
    provider = tracer_provider or otel_trace.get_tracer_provider()
    _tracer = provider.get_tracer(service_name)
    _enabled = True


def disable() -> None:
    global _enabled, _tracer
    _enabled = False
    _tracer = None
    _spans.clear()


def _attributes(attributes: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in attributes.items():
        if isinstance(value, (str, int, float, bool)):
            clean[key] = value
        elif value is None:
            continue
        else:
            clean[key] = str(value)
    return clean


def start(span) -> None:
    if not is_enabled():
        return
    parent = _spans.get(span.parent_span_id) if span.parent_span_id else None
    context = otel_trace.set_span_in_context(parent) if parent is not None else None
    otel_span = _tracer.start_span(
        span.name,
        context=context,
        attributes=_attributes({**span.attributes, "trace_id": span.trace_id}),
    )
    _spans[span.span_id] = otel_span


def end(span) -> None:
    if not is_enabled():
        return
    otel_span = _spans.pop(span.span_id, None)
    if otel_span is None:
        return
    otel_span.set_attribute("duration_ms", span.duration_ms)
    if span.status == "error":
        otel_span.set_status(Status(StatusCode.ERROR))
        error = span.attributes.get("error")
        if error:
            otel_span.record_exception(RuntimeError(str(error)))
    otel_span.end()
