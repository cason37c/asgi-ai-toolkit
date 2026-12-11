"""OpenTelemetry 导出：不装也能用，装了才知道对不对。"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from asgi_ai_toolkit.core import (
    Executor,
    JsonSchemaAdapter,
    ToolContext,
    ToolResult,
    ToolSpec,
    collector,
    otel,
    registry,
    set_trace_id,
    span,
)
from asgi_ai_toolkit.core.logging import MemorySink, configure, reset

pytest.importorskip("opentelemetry.sdk")


@pytest.fixture(autouse=True)
def clean():
    registry.clear()
    collector.reset()
    reset()
    otel.disable()
    yield
    registry.clear()
    collector.reset()
    reset()
    otel.disable()


def _exporter():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter, provider


async def test_otel_spans_mirror_our_tree():
    configure(sink=MemorySink())
    exporter, provider = _exporter()
    otel.configure(service_name="asgi-ai-toolkit-test", tracer_provider=provider)
    set_trace_id("t-otel")

    async def handler(ctx, args):
        with span("upstream.call", upstream="erp"):
            return ToolResult.success(data={"ok": True})

    spec = ToolSpec(
        name="demo",
        handler=handler,
        schema=JsonSchemaAdapter({"type": "object", "properties": {}}),
        title="demo",
    )
    registry.register(spec)
    await Executor().execute(spec, {}, ToolContext(user=SimpleNamespace(id=1)))

    spans = exporter.get_finished_spans()
    names = [item.name for item in spans]
    assert "tool.execute" in names
    assert "tool.validate" in names
    assert "tool.run" in names
    assert "upstream.call" in names

    run = next(item for item in spans if item.name == "tool.run")
    upstream_span = next(item for item in spans if item.name == "upstream.call")
    execute = next(item for item in spans if item.name == "tool.execute")

    assert upstream_span.parent.span_id == run.context.span_id
    assert run.parent.span_id == execute.context.span_id
    assert execute.attributes["trace_id"] == "t-otel"


async def test_otel_records_error_status():
    configure(sink=MemorySink())
    exporter, provider = _exporter()
    otel.configure(service_name="asgi-ai-toolkit-test", tracer_provider=provider)

    async def handler(ctx, args):
        raise RuntimeError("upstream down")

    spec = ToolSpec(
        name="boom",
        handler=handler,
        schema=JsonSchemaAdapter({"type": "object", "properties": {}}),
        title="boom",
    )
    registry.register(spec)
    result = await Executor().execute(spec, {}, ToolContext())
    assert not result.ok

    run_spans = [item for item in exporter.get_finished_spans() if item.name == "tool.run"]
    assert run_spans and run_spans[0].status.status_code.name == "ERROR"
