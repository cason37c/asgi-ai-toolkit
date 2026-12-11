"""结构化日志：基于 structlog，一行一个 JSON 事件。

设计要点：
1. trace_id / span_id 由 processor 自动注入（来自 contextvars）
2. 敏感字段在 processor 层统一打码
3. 默认不记录参数值，只记录参数名
4. sink 可替换：测试用内存，生产可接文件 / Loki / ELK
"""
from __future__ import annotations

import sys
from typing import Any, Callable, Iterable

import structlog

from .trace import get_parent_span, get_trace_id

Sink = Callable[[dict[str, Any]], None]

_DEFAULT_REDACT = {
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "dsn",
    "phone",
    "id_card",
    "card_no",
}

_state: dict[str, Any] = {
    "sink": None,
    "redact": set(_DEFAULT_REDACT),
    "log_args": False,
    "level": "info",
}

_LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40}


def _context_processor(logger, method_name, event_dict):
    """把链路信息注入每条日志。"""
    event_dict["trace_id"] = get_trace_id()
    event_dict["span_id"] = get_parent_span()
    return event_dict


def _redact_processor(logger, method_name, event_dict):
    redact = _state["redact"]
    for key in list(event_dict):
        if str(key).lower() in redact:
            event_dict[key] = "***"
    return event_dict


def _sink_processor(logger, method_name, event_dict):
    sink = _state["sink"]
    if sink is not None:
        record = {"level": method_name, **event_dict}
        sink(record)
    return event_dict


def _configure() -> None:
    structlog.configure(
        processors=[
            _context_processor,
            _redact_processor,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True, key="ts"),
            _sink_processor,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(_LEVELS.get(_state["level"], 20)),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stdout),
        cache_logger_on_first_use=False,
    )


def configure(
    *,
    sink: Sink | None = None,
    redact: Iterable[str] | None = None,
    log_args: bool | None = None,
    level: str | None = None,
) -> None:
    """全局配置：sink / 脱敏字段 / 是否记录参数值 / 日志级别。"""
    if sink is not None:
        _state["sink"] = sink
    if redact is not None:
        _state["redact"] = {item.lower() for item in redact}
    if log_args is not None:
        _state["log_args"] = log_args
    if level is not None:
        _state["level"] = level
    _configure()


def reset() -> None:
    _state["sink"] = None
    _state["redact"] = set(_DEFAULT_REDACT)
    _state["log_args"] = False
    _state["level"] = "info"
    _configure()


def keys_only(payload: dict[str, Any]) -> list[str]:
    return sorted(str(key) for key in payload)


def _sanitize(fields: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in fields.items():
        if key in ("args", "payload", "data") and isinstance(value, dict) and not _state["log_args"]:
            out[f"{key}_keys"] = keys_only(value)
        else:
            out[key] = value
    return out


def emit(event: str, level: str = "info", **fields: Any) -> dict[str, Any]:
    """写一条结构化事件。"""
    record = {"event": event, **_sanitize(fields)}
    log = structlog.get_logger("asgi_ai_toolkit")
    getattr(log, level if level in _LEVELS else "info")(**record)
    return record


class MemorySink:
    """测试用：把事件收集到列表。"""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def __call__(self, event: dict[str, Any]) -> None:
        self.events.append(event)

    def named(self, name: str) -> list[dict[str, Any]]:
        return [event for event in self.events if event.get("event") == name]

    def clear(self) -> None:
        self.events.clear()


_configure()
