"""Run synchronous extension points off the event loop."""
import asyncio
import inspect


async def invoke(fn, /, *args, **kwargs):
    if inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(getattr(fn, "__call__", None)):
        return await fn(*args, **kwargs)
    # to_thread propagates the current trace and parent span via copy_context.
    result = await asyncio.to_thread(fn, *args, **kwargs)
    # A regular wrapper can return an awaitable without being a coroutine function.
    if inspect.isawaitable(result):
        return await result
    return result
