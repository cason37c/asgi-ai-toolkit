"""没配模型时的兜底：不调用真实模型，只回显，用来验证链路。"""
from __future__ import annotations

from asgi_ai_toolkit.core.llm import LLMChunk


class EchoLLM:
    async def chat(self, messages, tools=None, parent=None):
        text = messages[-1].get("content", "")
        reply = f"（演示模式，未配置 LLM_API_KEY）你说：{text}"
        yield LLMChunk(tokens=[reply], text=reply)
