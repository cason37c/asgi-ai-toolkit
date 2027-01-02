import asyncio
import threading

import pytest

from asgi_ai_toolkit.core.decorators import tool
from asgi_ai_toolkit.core.executor import Executor
from asgi_ai_toolkit.core.registry import unregister
from asgi_ai_toolkit.core.spec import ToolContext, ToolResult
from asgi_ai_toolkit.core.trace import get_trace_id, reset_trace_id, set_trace_id


@pytest.mark.asyncio
async def test_sync_tool_does_not_block_loop_and_preserves_trace():
    loop = asyncio.get_running_loop()
    thread = threading.get_ident()
    resumed = threading.Event()
    observations = []

    def check(ctx):
        observations.append((threading.get_ident() != thread, get_trace_id()))
        return True

    @tool(name="dispatch_probe", check=check)
    def probe(ctx, args):
        observations.append((threading.get_ident() != thread, get_trace_id()))
        loop.call_soon_threadsafe(resumed.set)
        assert resumed.wait(2)

        async def finish():
            assert asyncio.get_running_loop() is loop
            return ToolResult(ok=True, data="done")

        return finish()

    token = set_trace_id("trace-probe")
    try:
        result = await Executor().execute(probe.__ai_spec__, {}, ToolContext())
        assert result.ok and result.data == "done"
        assert observations == [(True, "trace-probe")] * 2
    finally:
        reset_trace_id(token)
        unregister("dispatch_probe")


@pytest.mark.asyncio
async def test_async_permission_cannot_grant_access_by_truthiness():
    async def check(ctx):
        return False

    @tool(name="permission_probe", check=check)
    def probe(ctx, args):
        pytest.fail("unauthorized tool invocation")

    try:
        result = await Executor().execute(probe.__ai_spec__, {}, ToolContext())
        assert not result.ok
    finally:
        unregister("permission_probe")
