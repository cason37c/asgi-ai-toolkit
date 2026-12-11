"""上游 HTTP 调用辅助：统一超时、状态码、链路与日志。

不引入声明式语法：你在自己的工具函数里直接调用它。
"""
from __future__ import annotations

import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from urllib.parse import parse_qsl, quote, urlsplit, urlunsplit

import httpx

from .logging import emit
from .trace import span

SENSITIVE_QUERY_KEYS = {
    "token",
    "access_token",
    "api_key",
    "apikey",
    "password",
    "phone",
    "mobile",
    "id_card",
    "secret",
    "sign",
    "signature",
}


def redact_url(url: str) -> str:
    """日志里用的 URL：去掉 userinfo，query 全部打码（只保留键名）。"""
    parts = urlsplit(url)
    netloc = parts.netloc.split("@", 1)[-1] if "@" in parts.netloc else parts.netloc
    query = ""
    if parts.query:
        pairs = parse_qsl(parts.query, keep_blank_values=True)
        query = "&".join(f"{quote(key, safe='')}=***" for key, _ in pairs)
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


class UpstreamError(RuntimeError):
    def __init__(self, name: str, status: int | None, detail: str) -> None:
        self.name = name
        self.status = status
        self.detail = detail
        super().__init__(f"{name} 调用失败（{status}）：{detail}")


@asynccontextmanager
async def upstream(
    name: str,
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json: Any = None,
    timeout: float = 10.0,
    client: httpx.AsyncClient | None = None,
) -> AsyncIterator[httpx.Response]:
    """用法：

    async with upstream("erp", "GET", f"{BASE}/orders/{oid}") as response:
        data = response.json()["data"]
    """
    started = time.perf_counter()
    emit("upstream.request", upstream=name, method=method, url=redact_url(url))

    with span("upstream.call", upstream=name, method=method, url=redact_url(url)):
        try:
            if client is not None:
                response = await client.request(method, url, headers=headers, params=params, json=json)
            else:
                async with httpx.AsyncClient(timeout=timeout) as own_client:
                    response = await own_client.request(
                        method, url, headers=headers, params=params, json=json
                    )
        except httpx.HTTPError as exc:
            emit(
                "upstream.error",
                level="error",
                upstream=name,
                latency_ms=round((time.perf_counter() - started) * 1000, 1),
                error=f"{type(exc).__name__}: {exc}",
            )
            raise UpstreamError(name, None, str(exc)) from exc

        latency = round((time.perf_counter() - started) * 1000, 1)
        ok = response.status_code < 400
        emit(
            "upstream.response",
            upstream=name,
            status=response.status_code,
            ok=ok,
            latency_ms=latency,
        )
        if not ok:
            raise UpstreamError(name, response.status_code, response.text[:300])
        yield response
