"""FastAPI 适配：一个 router + 一个中间件，就把助手挂上去。"""
from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from ...core.agent import AgentConfig, ChatAgent
from ...core.asgi import TraceMiddleware
from ...core.executor import Executor
from ...core.registry import describe_tool, visible_tools
from ...core.spec import ToolContext
from ...core.trace import collector

UserResolver = Callable[[Request], Awaitable[Any] | Any]


class ChatRequest(BaseModel):
    message: str
    surface: str | None = None


class AIToolkit:
    def __init__(
        self,
        *,
        path: str = "/api/ai",
        title: str = "AI 助手",
        user_resolver: UserResolver | None = None,
        executor: Executor | None = None,
        agent_config: AgentConfig | None = None,
        llm=None,
        policy_provider=None,
        audit_sink=None,
    ) -> None:
        self.path = path.rstrip("/")
        self.title = title
        self.user_resolver = user_resolver
        self.executor = executor or Executor(
            policy_provider=policy_provider, audit_sink=audit_sink
        )
        self.agent_config = agent_config or AgentConfig()
        self.llm = llm
        self.router = build_router(self)

    def install(self, app: FastAPI) -> None:
        app.add_middleware(TraceMiddleware)
        app.include_router(self.router, prefix=self.path)

    async def resolve_user(self, request: Request) -> Any:
        if self.user_resolver is None:
            return None
        value = self.user_resolver(request)
        if hasattr(value, "__await__"):
            value = await value
        return value

    def build_agent(self) -> ChatAgent:
        return ChatAgent(self.llm, executor=self.executor, config=self.agent_config)


def _context(surface: str, user: Any, request: Request) -> ToolContext:
    return ToolContext(user=user, request=request, surface=surface or "app")


def build_router(ai: AIToolkit) -> APIRouter:
    router = APIRouter()

    @router.post("/chat")
    async def chat(payload: ChatRequest, request: Request):
        user = await ai.resolve_user(request)
        surface = payload.surface or request.headers.get("X-AI-Surface") or "app"
        ctx = _context(surface, user, request)

        async def events():
            agent = ai.build_agent()
            async for event in agent.run([{"role": "user", "content": payload.message}], ctx):
                body = json.dumps(event["data"], ensure_ascii=False, default=str)
                yield f"event: {event['event']}\ndata: {body}\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.get("/capabilities")
    async def capabilities(request: Request):
        user = await ai.resolve_user(request)
        surface = request.headers.get("X-AI-Surface") or "app"
        ctx = _context(surface, user, request)
        return {"surface": surface, "tools": [spec.describe() for spec in visible_tools(ctx)]}

    @router.get("/tools/{name}")
    async def tool_detail(name: str, request: Request):
        user = await ai.resolve_user(request)
        surface = request.headers.get("X-AI-Surface") or "app"
        ctx = _context(surface, user, request)
        detail = describe_tool(ctx, name)
        if detail is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return detail

    @router.get("/actions/{action_id}")
    async def action_status(action_id: str, request: Request):
        user = await ai.resolve_user(request)
        surface = request.headers.get("X-AI-Surface") or "app"
        action = await ai.executor.action_status(action_id, _context(surface, user, request))
        if action is None:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return action

    @router.post("/actions/{action_id}/confirm")
    async def action_confirm(action_id: str, request: Request):
        user = await ai.resolve_user(request)
        surface = request.headers.get("X-AI-Surface") or "app"
        result = await ai.executor.confirm(action_id, _context(surface, user, request), ok=True)
        return _result_body(result)

    @router.post("/actions/{action_id}/reject")
    async def action_reject(action_id: str, request: Request):
        user = await ai.resolve_user(request)
        surface = request.headers.get("X-AI-Surface") or "app"
        result = await ai.executor.confirm(action_id, _context(surface, user, request), ok=False)
        return _result_body(result)

    @router.get("/traces/{trace_id}")
    async def trace(trace_id: str):
        data = collector.as_dict(trace_id)
        if data is None:
            return JSONResponse({"error": "trace_not_found"}, status_code=404)
        return data

    @router.get("/health")
    async def health():
        return {"ok": True}

    return router


def _result_body(result) -> dict[str, Any]:
    body: dict[str, Any] = {
        "ok": result.ok,
        "data": result.data,
        "message": result.message,
    }
    if result.pending_action_id:
        body["pending_action_id"] = result.pending_action_id
    if result.error:
        body["error"] = result.error.as_dict()
    return body
