import json
from unittest.mock import patch

import httpx


def reply(request):
    assert str(request.url) == "https://model.invalid/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer fake"
    changes = [
        {"content": "ok"},
        {"tool_calls": [{"index": 0, "id": "c", "type":"function",
                         "function": {"name": "lookup", "arguments": "{"}}]},
        {"tool_calls": [{"index": 0, "function": {"arguments": "}"}}]},
    ]
    body = ""
    for change in changes:
        chunk = dict(id="x", model="demo", object="chat.completion.chunk", created=1,
                     choices=[dict(index=0, delta=change, finish_reason=None)])
        body += "data: " + json.dumps(chunk) + "\n\n"
    return httpx.Response(200, request=request, headers={"content-type":"text/event-stream"},
                          content=body+"data: [DONE]\n\n")


async def test_sdk_matches_httpx():
    from asgi_ai_toolkit.core.llm import LLMClient

    async def send(client, request):
        return reply(request)

    with patch.object(httpx.AsyncClient, "_send_single_request", send):
        for provider in ("httpx", "openai"):
            llm = LLMClient(provider=provider, api_key="fake", base_url="https://model.invalid/v1", model="demo")
            events = [c async for c in llm.chat([{"role":"user","content":"query"}])]
            assert events[0].tokens == ["ok"]
            assert events[-1].tool_calls == [{"id":"c", "name":"lookup", "arguments":"{}"}]


async def test_sdk_does_not_multiply_retries():
    from asgi_ai_toolkit.core.llm import LLMClient
    import pytest
    seen = []

    async def send(client, request):
        seen.append(request)
        return httpx.Response(429, request=request, json={"error":{"message":"busy"}})

    with patch.object(httpx.AsyncClient, "_send_single_request", send):
        llm = LLMClient(provider="openai", api_key="fake", base_url="https://model.invalid/v1",
                        model="demo", retry_backoff=0, max_retries=1)
        with pytest.raises(RuntimeError, match="429"):
            async for _ in llm.chat([]):
                pass
    assert len(seen) == 2
