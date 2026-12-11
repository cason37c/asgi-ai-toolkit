"""框架无关的 ASGI 中间件：分配 trace_id、记录请求进出。"""
from __future__ import annotations

import time

from .logging import emit
from .trace import new_trace_id, reset_trace_id, set_trace_id


class TraceMiddleware:
    """纯 ASGI，FastAPI / Litestar / 裸 ASGI 都能挂。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw = dict(scope.get("headers") or [])
        incoming = raw.get(b"x-trace-id", b"").decode("utf-8", "ignore").strip()
        trace_id = incoming or new_trace_id()
        token = set_trace_id(trace_id)
        started = time.perf_counter()
        emit("http.request", method=scope.get("method"), path=scope.get("path"))

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers") or [])
                headers.append((b"x-trace-id", trace_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            emit(
                "http.response",
                method=scope.get("method"),
                path=scope.get("path"),
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
            reset_trace_id(token)
