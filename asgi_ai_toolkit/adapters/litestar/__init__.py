"""Litestar 适配：msgspec 原生，也支持 Pydantic（工具参数走 SchemaAdapter，与框架解耦）。"""
from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

import msgspec
from litestar import Request, Router, get, post
from litestar.middleware import DefineMiddleware
from litestar.params import FromPath, JSONBody
from litestar.response import Response, Stream

from ...core.agent import AgentConfig, ChatAgent
from ...core.asgi import TraceMiddleware
from ...core.executor import Executor
from ...core.registry import describe_tool, visible_tools
from ...core.spec import ToolContext
from ...core.trace import collector

UserResolver = Callable[[Request], Awaitable[Any] | Any]


class ChatRequest(msgspec.Struct):
    message: str
    surface: str | None = None


class LitestarToolkit:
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

    @property
    def middleware(self) -> list:
        return [DefineMiddleware(TraceMiddleware)]

    def build_agent(self) -> ChatAgent:
        return ChatAgent(self.llm, executor=self.executor, config=self.agent_config)

    async def resolve_user(self, request: Request) -> Any:
        if self.user_resolver is None:
            return None
        value = self.user_resolver(request)
        if hasattr(value, "__await__"):
            value = await value
        return value


def _context(surface: str, user: Any, request: Request) -> ToolContext:
    return ToolContext(user=user, request=request, surface=surface or "app")


def _surface(request: Request, payload: ChatRequest | None = None) -> str:
    if payload is not None and payload.surface:
        return payload.surface
    return request.headers.get("x-ai-surface") or "app"


def build_router(ai: LitestarToolkit) -> Router:
    @post("/chat", status_code=200)
    async def chat(data: JSONBody[ChatRequest], request: Request) -> Stream:
        user = await ai.resolve_user(request)
        ctx = _context(_surface(request, data), user, request)

        async def events():
            agent = ai.build_agent()
            async for event in agent.run([{"role": "user", "content": data.message}], ctx):
                body = json.dumps(event["data"], ensure_ascii=False, default=str)
                yield f"event: {event['event']}\ndata: {body}\n\n"

        return Stream(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @get("/capabilities")
    async def capabilities(request: Request) -> dict:
        user = await ai.resolve_user(request)
        ctx = _context(_surface(request), user, request)
        return {"surface": ctx.surface, "tools": [spec.describe() for spec in visible_tools(ctx)]}

    @get("/tools/{name:str}")
    async def tool_detail(request: Request, name: FromPath[str]) -> Response:
        user = await ai.resolve_user(request)
        ctx = _context(_surface(request), user, request)
        detail = describe_tool(ctx, name)
        if detail is None:
            return Response({"error": "not_found"}, status_code=404)
        return Response(detail)

    @get("/actions/{action_id:str}")
    async def action_status(request: Request, action_id: FromPath[str]) -> Response:
        user = await ai.resolve_user(request)
        action = await ai.executor.action_status(action_id, _context(_surface(request), user, request))
        if action is None:
            return Response({"error": "not_found"}, status_code=404)
        return Response(action)

    @post("/actions/{action_id:str}/confirm", status_code=200)
    async def action_confirm(request: Request, action_id: FromPath[str]) -> dict:
        user = await ai.resolve_user(request)
        result = await ai.executor.confirm(action_id, _context(_surface(request), user, request), ok=True)
        return _result_body(result)

    @post("/actions/{action_id:str}/reject", status_code=200)
    async def action_reject(request: Request, action_id: FromPath[str]) -> dict:
        user = await ai.resolve_user(request)
        result = await ai.executor.confirm(action_id, _context(_surface(request), user, request), ok=False)
        return _result_body(result)

    @get("/traces/{trace_id:str}")
    async def trace(request: Request, trace_id: FromPath[str]) -> Response:
        data = collector.as_dict(trace_id)
        if data is None:
            return Response({"error": "trace_not_found"}, status_code=404)
        return Response(data)

    @get("/health")
    async def health() -> dict:
        return {"ok": True}

    return Router(
        path=ai.path,
        route_handlers=[
            chat,
            capabilities,
            tool_detail,
            action_status,
            action_confirm,
            action_reject,
            trace,
            health,
        ],
    )


def _result_body(result) -> dict[str, Any]:
    body: dict[str, Any] = {"ok": result.ok, "data": result.data, "message": result.message}
    if result.pending_action_id:
        body["pending_action_id"] = result.pending_action_id
    if result.error:
        body["error"] = result.error.as_dict()
    return body
