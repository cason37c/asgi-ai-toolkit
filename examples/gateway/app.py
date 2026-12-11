"""网关示例：老系统 + AI 助手 + 面板，一个进程跑起来。

在仓库根目录运行：

    python -m pip install -e ".[fastapi]" uvicorn
    python -m uvicorn examples.gateway.app:app --port 8080

设置 LLM_API_KEY 后可使用模型调用工具。没有密钥时面板使用回显模型。
"""
from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse

from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core.llm import LLMChunk, LLMClient

from . import tools
from .mock_legacy import router as legacy_router

PANEL = Path(__file__).parent / "static" / "index.html"


class EchoLLM:
    """没配置模型时的兜底，只回显，方便验证链路。"""

    async def chat(self, messages, tools=None, parent=None):
        text = messages[-1].get("content", "")
        yield LLMChunk(tokens=["（演示模式）你说：", str(text)], text=f"（演示模式）你说：{text}")


def build_llm():
    api_key = os.environ.get("LLM_API_KEY", "")
    if not api_key:
        return EchoLLM()
    return LLMClient(
        base_url=os.environ.get("LLM_BASE_URL", "https://api.deepseek.com/v1"),
        api_key=api_key,
        model=os.environ.get("LLM_MODEL", "deepseek-chat"),
    )


def get_user(request: Request):
    return SimpleNamespace(
        id=request.headers.get("X-User-Id", "1"),
        role=request.headers.get("X-User-Role", "lead"),
    )


def create_app(llm=None) -> FastAPI:
    app = FastAPI(title="AI 网关示例")
    app.include_router(legacy_router)

    ai = AIToolkit(path="/api/ai", title="订单助手", user_resolver=get_user, llm=llm or build_llm())
    ai.install(app)

    # 让工具通过 ASGI 内部调用老系统，不用真的开端口
    tools.configure_client(httpx.AsyncClient(transport=httpx.ASGITransport(app=app)))

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return PANEL.read_text(encoding="utf-8")

    return app


app = create_app()
