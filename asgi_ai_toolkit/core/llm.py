"""OpenAI 兼容客户端：流式对话 + 工具调用。

重试语义与 OpenAI SDK 对齐：
- 只重试连接错误、超时、429、5xx，指数退避（带抖动）
- 一旦已经吐出 token，不再重试，避免重复输出和重复计费
- 400 / 401 / 403 等配置类错误立即抛出
"""
from __future__ import annotations

import asyncio
import json
import random
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from .logging import emit
from .trace import span

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


@dataclass
class LLMChunk:
    tokens: list[str] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    text: str = ""


class _RetryableStatus(Exception):
    def __init__(self, status: int, body: str):
        super().__init__(f"{status}: {body}")
        self.status = status
        self.body = body


class LLMClient:
    """只依赖 OpenAI 兼容协议（DeepSeek / OpenAI / vLLM / Ollama 均可）。"""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 60.0,
        temperature: float = 0.2,
        max_retries: int = 2,
        retry_backoff: float = 0.5,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.temperature = temperature
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff = max(0.0, float(retry_backoff))

    async def _sleep_before_retry(
        self, attempt: int, reason: str, status: int | None = None
    ) -> None:
        delay = self.retry_backoff * (2 ** (attempt - 1))
        if delay:
            delay += random.uniform(0, self.retry_backoff * 0.5)
        emit(
            "llm.retry",
            level="warning",
            attempt=attempt,
            status=status,
            reason=reason,
            backoff_ms=int(delay * 1000),
        )
        if delay:
            await asyncio.sleep(delay)

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        parent: str | None = None,
    ) -> AsyncIterator[LLMChunk]:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": True,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        started = time.perf_counter()
        usage: dict[str, int] = {}
        text_parts: list[str] = []
        calls: dict[int, dict[str, Any]] = {}
        first_token_at: float | None = None
        emitted = False
        attempt = 0

        emit(
            "llm.request",
            model=self.model,
            messages=len(messages),
            tools=len(tools or []),
            max_retries=self.max_retries,
        )

        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

        while True:
            try:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    with span("llm.request", parent=parent, model=self.model):
                        async with client.stream(
                            "POST",
                            f"{self.base_url}/chat/completions",
                            json=payload,
                            headers=headers,
                        ) as response:
                            if response.status_code >= 400:
                                body = (await response.aread()).decode("utf-8", "ignore")[:500]
                                if (
                                    response.status_code in RETRYABLE_STATUS
                                    and attempt < self.max_retries
                                ):
                                    raise _RetryableStatus(response.status_code, body)
                                emit(
                                    "llm.error",
                                    level="error",
                                    status=response.status_code,
                                    body=body,
                                )
                                raise RuntimeError(
                                    f"模型接口返回 {response.status_code}: {body}"
                                )

                            async for line in response.aiter_lines():
                                if not line or not line.startswith("data:"):
                                    continue
                                data = line[5:].strip()
                                if data == "[DONE]":
                                    break
                                try:
                                    chunk = json.loads(data)
                                except json.JSONDecodeError:
                                    continue

                                if chunk.get("usage"):
                                    usage = chunk["usage"]

                                for choice in chunk.get("choices", []):
                                    delta = choice.get("delta") or {}
                                    content = delta.get("content")
                                    if content:
                                        if first_token_at is None:
                                            first_token_at = time.perf_counter()
                                        text_parts.append(content)
                                        emitted = True
                                        yield LLMChunk(tokens=[content])
                                    for call in delta.get("tool_calls") or []:
                                        index = call.get("index", 0)
                                        slot = calls.setdefault(
                                            index, {"id": "", "name": "", "arguments": ""}
                                        )
                                        if call.get("id"):
                                            slot["id"] = call["id"]
                                        function = call.get("function") or {}
                                        if function.get("name"):
                                            slot["name"] += function["name"]
                                        if function.get("arguments"):
                                            slot["arguments"] += function["arguments"]
                break

            except _RetryableStatus as exc:
                attempt += 1
                await self._sleep_before_retry(attempt, "http_status", exc.status)
                text_parts.clear()
                calls.clear()
                usage = {}
                first_token_at = None
                continue

            except (httpx.TimeoutException, httpx.HTTPError) as exc:
                if emitted or attempt >= self.max_retries:
                    emit("llm.error", level="error", error=type(exc).__name__, status=None)
                    raise RuntimeError(f"模型请求失败：{exc}") from exc
                attempt += 1
                await self._sleep_before_retry(attempt, type(exc).__name__)
                text_parts.clear()
                calls.clear()
                usage = {}
                first_token_at = None
                continue

        ttft = round((first_token_at - started) * 1000, 1) if first_token_at else None
        emit(
            "llm.response",
            model=self.model,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            ttft_ms=ttft,
            tokens_in=usage.get("prompt_tokens"),
            tokens_out=usage.get("completion_tokens"),
            tool_calls=len(calls),
            text_len=len("".join(text_parts)),
            attempts=attempt + 1,
        )

        if calls:
            ordered = [calls[index] for index in sorted(calls)]
            yield LLMChunk(tool_calls=ordered, text="".join(text_parts))
        else:
            yield LLMChunk(text="".join(text_parts), usage=usage)
