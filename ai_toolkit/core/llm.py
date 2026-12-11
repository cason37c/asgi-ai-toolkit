"""OpenAI 兼容客户端：流式对话 + 工具调用。"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

from .logging import emit
from .trace import span


@dataclass
class LLMChunk:
    tokens: list[str] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    text: str = ""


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
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.temperature = temperature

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
        first_token_at: float | None = None
        usage: dict[str, int] = {}
        text_parts: list[str] = []
        calls: dict[int, dict[str, Any]] = {}

        emit(
            "llm.request",
            model=self.model,
            messages=len(messages),
            tools=len(tools or []),
        )

        headers = {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            with span("llm.request", parent=parent, model=self.model):
                async with client.stream(
                    "POST", f"{self.base_url}/chat/completions", json=payload, headers=headers
                ) as response:
                    if response.status_code >= 400:
                        body = (await response.aread()).decode("utf-8", "ignore")[:500]
                        emit("llm.error", level="error", status=response.status_code, body=body)
                        raise RuntimeError(f"模型接口返回 {response.status_code}: {body}")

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
        )

        if calls:
            ordered = [calls[index] for index in sorted(calls)]
            yield LLMChunk(tool_calls=ordered, text="".join(text_parts))
        else:
            yield LLMChunk(text="".join(text_parts), usage=usage)
