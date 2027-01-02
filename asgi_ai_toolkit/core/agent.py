"""对话循环：模型 ⇄ 工具，全链路留痕。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, AsyncIterator

from .dispatch import invoke
from .executor import Executor
from .logging import emit
from .registry import visible_tools
from .spec import ToolContext
from .trace import get_trace_id, span

SYSTEM_PROMPT = """你是这个系统的助手。规则：
1. 需要数据时调用工具，不要凭空猜测。
2. 写操作会生成待确认动作，告诉用户去确认，不要声称已经执行。
3. 字段显示为 *** 或 [已屏蔽] 时，说明数据受保护；引导用户查看界面卡片，不要说"查不到"。
4. 回答简洁，用中文。"""


@dataclass
class AgentConfig:
    max_steps: int = 6
    system_prompt: str = SYSTEM_PROMPT


class ChatAgent:
    def __init__(self, llm, executor: Executor | None = None, config: AgentConfig | None = None):
        self.llm = llm
        self.executor = executor or Executor()
        self.config = config or AgentConfig()

    async def run(
        self,
        messages: list[dict[str, Any]],
        ctx: ToolContext,
    ) -> AsyncIterator[dict[str, Any]]:
        """产出事件：token / tool_start / tool_result / done / error。"""
        specs = await invoke(visible_tools, ctx)
        tools = [spec.as_function_schema() for spec in specs] or None
        convo = [{"role": "system", "content": self.config.system_prompt}, *messages]
        tool_calls_total = 0

        trace_id = get_trace_id()
        with span("chat.turn", trace_id=trace_id, surface=ctx.surface, tools=len(specs)) as root:
            ctx.extra["span_parent"] = root.span_id
            for step in range(1, self.config.max_steps + 1):
                text_parts: list[str] = []
                calls: list[dict[str, Any]] = []

                try:
                    with span("llm.call", parent=root.span_id, step=step):
                        async for chunk in self.llm.chat(convo, tools, parent=root.span_id):
                            for token in chunk.tokens:
                                text_parts.append(token)
                                yield {"event": "token", "data": {"text": token}}
                            if chunk.tool_calls:
                                calls = chunk.tool_calls
                except Exception as exc:  # noqa: BLE001
                    emit("chat.error", level="error", error=f"{type(exc).__name__}: {exc}")
                    yield {"event": "error", "data": {"message": f"{type(exc).__name__}: {exc}"}}
                    return

                text = "".join(text_parts)

                if not calls:
                    yield {"event": "done", "data": {"text": text, "steps": step, "tool_calls": tool_calls_total}}
                    return

                convo.append(
                    {
                        "role": "assistant",
                        "content": text or None,
                        "tool_calls": [
                            {
                                "id": call["id"] or f"call_{step}_{index}",
                                "type": "function",
                                "function": {
                                    "name": call["name"],
                                    "arguments": call["arguments"] or "{}",
                                },
                            }
                            for index, call in enumerate(calls)
                        ],
                    }
                )

                for index, call in enumerate(calls):
                    name = call["name"]
                    try:
                        args = json.loads(call["arguments"] or "{}")
                    except json.JSONDecodeError:
                        args = {}

                    tool_calls_total += 1
                    yield {"event": "tool_start", "data": {"tool": name, "args": args}}

                    spec = next((item for item in specs if item.name == name), None)
                    if spec is None:
                        result_payload = {"ok": False, "error": "工具不可用"}
                        model_view = result_payload
                        yield {"event": "tool_result", "data": {"tool": name, **result_payload, "model": model_view}}
                    else:
                        result = await self.executor.execute(spec, args, ctx)
                        result_payload = {
                            "ok": result.ok,
                            "data": result.data,
                            "message": result.message,
                        }
                        if result.ui:
                            result_payload["ui"] = result.ui
                        if result.error:
                            result_payload["error"] = result.error.message
                        if result.pending_action_id:
                            result_payload["pending_action_id"] = result.pending_action_id
                            result_payload["status"] = "pending_confirm"
                        # 模型只拿脱敏后的 payload，界面拿完整值 + ui 卡片
                        model_view = result.model_payload
                        if model_view is None:
                            model_view = {"ok": False, "error": "tool_result_unavailable"}
                        yield {"event": "tool_result", "data": {"tool": name, **result_payload, "model": model_view}}

                    convo.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"] or f"call_{step}_{index}",
                            "content": json.dumps(model_view, ensure_ascii=False, default=str),
                        }
                    )

            emit("chat.max_steps", level="warning", max_steps=self.config.max_steps)
            yield {
                "event": "done",
                "data": {"text": "步骤达到上限，先说到这里。可以让我继续。", "steps": self.config.max_steps},
            }
