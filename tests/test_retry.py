"""LLM 客户端重试语义测试。"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager

import httpx
import pytest

from asgi_ai_toolkit.core import llm as llm_module
from asgi_ai_toolkit.core.llm import LLMClient

TOKEN_LINE = 'data: {"choices":[{"delta":{"content":"hi"}}]}'


class FakeResponse:
    def __init__(self, status: int = 200, lines=None, error: Exception | None = None):
        self.status_code = status
        self._lines = lines or []
        self._error = error

    async def aread(self) -> bytes:
        return b'{"error":"upstream unavailable"}'

    async def aiter_lines(self):
        for line in self._lines:
            yield line
        if self._error is not None:
            raise self._error


class FakeStream:
    def __init__(self, response: FakeResponse):
        self._response = response

    async def __aenter__(self) -> FakeResponse:
        return self._response

    async def __aexit__(self, *args) -> bool:
        return False


class FakeClient:
    def __init__(self, responses: list[FakeResponse]):
        self.responses = responses
        self.count = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args) -> bool:
        return False

    def stream(self, *args, **kwargs) -> FakeStream:
        index = min(self.count, len(self.responses) - 1)
        self.count += 1
        return FakeStream(self.responses[index])


@contextmanager
def _null_span(*args, **kwargs):
    yield


def make_client(responses: list[FakeResponse]) -> tuple[LLMClient, FakeClient]:
    fake = FakeClient(responses)
    client = LLMClient(
        base_url="https://api.example.com/v1",
        api_key="sk-test",
        model="test-model",
        retry_backoff=0.0,
        max_retries=2,
    )
    return client, fake


def collect(client: LLMClient) -> str:
    async def run() -> str:
        parts: list[str] = []
        async for chunk in client.chat([{"role": "user", "content": "ping"}]):
            parts.extend(chunk.tokens)
            if chunk.text:
                parts.append("")  # 最终聚合块不重复计数
        return "".join(parts)

    return asyncio.run(run())


def test_retries_on_503_then_succeeds(monkeypatch):
    client, fake = make_client(
        [FakeResponse(503), FakeResponse(503), FakeResponse(200, [TOKEN_LINE])]
    )
    monkeypatch.setattr(llm_module.httpx, "AsyncClient", lambda **kwargs: fake)
    monkeypatch.setattr(llm_module, "span", _null_span)

    assert collect(client) == "hi"
    assert fake.count == 3


def test_retries_on_429(monkeypatch):
    client, fake = make_client([FakeResponse(429), FakeResponse(200, [TOKEN_LINE])])
    monkeypatch.setattr(llm_module.httpx, "AsyncClient", lambda **kwargs: fake)
    monkeypatch.setattr(llm_module, "span", _null_span)

    assert collect(client) == "hi"
    assert fake.count == 2


def test_does_not_retry_on_401(monkeypatch):
    client, fake = make_client([FakeResponse(401)])
    monkeypatch.setattr(llm_module.httpx, "AsyncClient", lambda **kwargs: fake)
    monkeypatch.setattr(llm_module, "span", _null_span)

    with pytest.raises(RuntimeError):
        collect(client)
    assert fake.count == 1


def test_does_not_retry_after_tokens_emitted(monkeypatch):
    client, fake = make_client(
        [FakeResponse(200, [TOKEN_LINE], error=httpx.ReadTimeout("boom"))]
    )
    monkeypatch.setattr(llm_module.httpx, "AsyncClient", lambda **kwargs: fake)
    monkeypatch.setattr(llm_module, "span", _null_span)

    async def run() -> list[str]:
        parts: list[str] = []
        with pytest.raises(RuntimeError):
            async for chunk in client.chat([{"role": "user", "content": "ping"}]):
                parts.extend(chunk.tokens)
        return parts

    assert asyncio.run(run()) == ["hi"]
    assert fake.count == 1


def test_gives_up_after_max_retries(monkeypatch):
    client, fake = make_client([FakeResponse(503)])
    monkeypatch.setattr(llm_module.httpx, "AsyncClient", lambda **kwargs: fake)
    monkeypatch.setattr(llm_module, "span", _null_span)

    with pytest.raises(RuntimeError):
        collect(client)
    assert fake.count == 3
