# asgi-ai-toolkit

[中文](README.md) · English

[![CI](https://github.com/cason37c/asgi-ai-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/cason37c/asgi-ai-toolkit/actions/workflows/ci.yml)

Give any Python service an AI assistant: **declare a tool's input and output, and you get chat,
confirmation, data compliance and full-chain logging.**

Works with FastAPI and Litestar. (The Django version lives in
[django-ai-toolkit](https://github.com/cason37c/django-ai-toolkit).)

---

## Install

No PyPI — install from git, pinned by tag:

```bash
# FastAPI project
pip install "asgi-ai-toolkit[fastapi] @ git+https://github.com/cason37c/asgi-ai-toolkit.git@v0.2.0"

# Litestar project
pip install "asgi-ai-toolkit[litestar] @ git+https://github.com/cason37c/asgi-ai-toolkit.git@v0.2.0"
```

Local development:

```bash
git clone https://github.com/cason37c/asgi-ai-toolkit.git
cd asgi-ai-toolkit
pip install -e ".[dev]"
pytest -q
```

> Replace `@v0.2.0` to pin another version. Omit the tag to follow `main`.

## 30-second setup

```python
from fastapi import FastAPI
from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core import JsonSchemaAdapter, ToolResult, tool

app = FastAPI()

@tool(
    title="Get order",
    params=JsonSchemaAdapter({
        "type": "object",
        "properties": {"order_id": {"type": "integer", "title": "Order ID"}},
        "required": ["order_id"],
    }),
)
async def order_get(ctx, args):
    return ToolResult.success(data={"id": args["order_id"], "status": "shipped"})

AIToolkit(path="/api/ai", llm=your_llm, user_resolver=get_user).install(app)
```

The Litestar version (`examples/litestar_quickstart.py`):

```python
import msgspec
from litestar import Litestar
from asgi_ai_toolkit.adapters.litestar import LitestarToolkit
from asgi_ai_toolkit.core import ToolResult, tool

class OrderQuery(msgspec.Struct):
    order_id: int

@tool(title="Get order", params=OrderQuery)
async def order_get(ctx, args):
    return ToolResult.success(data={"id": args["order_id"], "status": "shipped"})

ai = LitestarToolkit(path="/api/ai", llm=your_llm)
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
```

Runnable examples:

```bash
uvicorn examples.fastapi_quickstart:app --reload
uvicorn examples.litestar_quickstart:app --reload
```

These endpoints are mounted:

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/ai/chat` | SSE streaming chat |
| GET | `/api/ai/capabilities` | tools visible to the current user |
| GET | `/api/ai/tools/{name}` | one tool definition |
| GET | `/api/ai/actions/{id}` | pending action status |
| POST | `/api/ai/actions/{id}/confirm` | confirm and execute |
| POST | `/api/ai/actions/{id}/reject` | cancel |
| GET | `/api/ai/traces/{trace_id}` | **the whole chain** |
| GET | `/api/ai/health` | health check |

---

## Extension points: policy and audit are yours

The library stores neither policies nor audit records — it just calls you at two moments.

```python
from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core import CallbackAuditSink, FieldMeta

# 1) Where masking rules come from: a database, a config service, plain code
class MyPolicy:
    def meta_for(self, spec):
        return {"phone": FieldMeta(mask=4)}       # may also be `async def`

# 2) Every tool call notifies you when it finishes
async def save_audit(entry):
    # entry.tool / entry.status / entry.latency_ms / entry.trace_id / entry.masked_fields
    await db.execute("INSERT INTO ai_audit ...", entry.as_dict())

ai = AIToolkit(
    path="/api/ai",
    llm=your_llm,
    policy_provider=MyPolicy(),
    audit_sink=CallbackAuditSink(save_audit),
)
```

Three small helpers ship with it: `DictPolicyProvider` (dict-based policies),
`CallbackAuditSink` (any function), `MemoryAuditSink` (tests).

A failing audit sink never breaks the business call — the library swallows the
exception and logs an `audit.error` event.

---

## Full-chain logging (structlog)

One request produces one span tree; every log line carries the same `trace_id`:

```
http.request
└─ chat.turn
   ├─ llm.call / llm.request
   ├─ tool.execute
   │  ├─ tool.validate
   │  ├─ tool.check
   │  ├─ tool.run
   │  └─ policy.apply
   └─ tool.result
http.response
```

Logging is powered by **structlog**: one JSON object per line, with `trace_id` /
`span_id` injected by a processor:

```json
{"level":"info","event":"tool.result","trace_id":"abc123","span_id":"a1b2c3d4",
 "ts":"2026-12-11T06:27:14.646Z","tool":"book_search","ok":true,"latency_ms":83}
```

### Four rules

1. **Argument names are logged, values are not** (`args_keys`); enable with `configure(log_args=True)`
2. Sensitive keys (password / token / phone …) are masked in the processor chain
3. `GET /traces/{trace_id}` returns the tree
4. Swap the sink to feed your observability stack: `configure(sink=my_writer)`

```python
from asgi_ai_toolkit.core import configure
configure(sink=my_writer, level="info", log_args=False)
```

> Want OpenTelemetry? The span tree is a separate layer — see below.

---

## Parameter declarations

| Framework | Model layer | Adapter |
|---|---|---|
| **FastAPI** | Pydantic `BaseModel` | `PydanticAdapter` |
| **Litestar** (native) | `msgspec.Struct` | `MsgspecAdapter` |
| **Litestar** (Pydantic plugin) | Pydantic `BaseModel` | `PydanticAdapter` |
| any | raw JSON Schema | `JsonSchemaAdapter` |

```python
from pydantic import BaseModel, Field

class BlockIp(BaseModel):
    ip: str = Field(title="IP address")
    phone: str = Field(default="", json_schema_extra={"ai": {"mask": 4}})
```

```python
import msgspec

class Customer(msgspec.Struct):
    name: str
    phone: str
    __ai_meta__ = {"phone": {"mask": 4}}
```

---

## Calling a legacy system

No declarative layer: write a normal function and let `upstream()` remove the
repeated timeout / status / logging code:

```python
from asgi_ai_toolkit.core import upstream

@tool(title="Get order", params=OrderQuery)
async def order_get(ctx, args):
    async with upstream("erp", "GET", f"{ERP}/api/orders/{args['order_id']}") as resp:
        data = resp.json()
    return ToolResult.success(data=data["data"])
```

It does four things: records a span, logs status and latency, raises
`UpstreamError` on non-2xx, and applies a timeout.

> Only when you have 10+ endpoints with identical shape is a `HttpTool` / YAML layer
> worth adding. Not provided today.

## Write confirmation

```python
@tool(kind="action", confirm=True, risk="high")
async def refund(ctx, args): ...
```

The model's call is not executed; it returns a `pending_action_id`. The frontend
confirms via `POST /actions/{id}/confirm` and only then does it run. Actions expire
after 10 minutes by default.

`check=` and `surface` govern the tool list, tool details, and execution. `@tool`
defaults to the function name and rejects duplicates. Set a unique `name=` when needed.

For writes that require confirmation, `user_resolver` must supply a stable `user.id`.
The requester uses the same `surface` to read, confirm, or reject the action.
Status can be `pending`, `executing`, `succeeded`, `failed`, `unknown`, `rejected`, or
`expired`. Check the downstream system if the status is `unknown`. The handler can
pass `ctx.action_id` as an idempotency key to a downstream API that supports one.

---

## Compliance: two channels

- `data` → goes into the model context, masked/blocked per field policy
- `ui` → rendered as a card only, **never sent to the model**

```python
@tool(title="Get customer", mask={"phone": 4}, params=CustomerQuery)
async def customer_get(ctx, args):
    return ToolResult.success(
        data={"phone": "13800001234"},      # model sees *******1234
        ui={"type": "entity.detail", ...},  # UI sees the full value
    )
```

> The tool message the model receives uses the masked payload; the UI gets the full
> value. The two channels split inside the agent.

### Nested fields and upstream URLs

```python
@tool(title="Get customer", mask={"phone": 4, "id_card": {"block": True}}, params=CustomerQuery)
```

- Fields with a matching **name at any depth** are masked: `{"customer": {"phone": ...}}`
  and `[{"phone": ...}]` are both covered
- `mask=0` masks the entire value. A positive integer sets the maximum number of visible trailing characters.
- Dot paths give precision: `mask={"customer.phone": 4}` leaves a top-level `phone` alone
- Upstream log URLs drop userinfo and mask every query value:

```json
{"event":"upstream.request","url":"https://legacy/api/orders?phone=***&token=***"}
```

> The original `payload` is never mutated — masking happens on a copy for the model channel.

**Known limits**:

- `message` is user-facing text and is not auto-masked — do not build it from secrets
- If `data` is not a dict/list (e.g. a plain string), it is not masked

---

## Litestar

```python
from litestar import Litestar
from asgi_ai_toolkit.adapters.litestar import LitestarToolkit

ai = LitestarToolkit(path="/api/ai", llm=your_llm)
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
```

Same core, same tracing middleware. Tool parameters can be either:

```python
# 1) msgspec (Litestar native)
import msgspec

class OrderQuery(msgspec.Struct):
    order_id: int

# 2) Pydantic (enable the plugin, then routes may use Pydantic too)
from litestar.plugins.pydantic import PydanticPlugin
from pydantic import BaseModel, Field

class OrderQuery(BaseModel):
    order_id: int = Field(title="Order ID")

app = Litestar(
    route_handlers=[ai.router],
    middleware=ai.middleware,
    plugins=[PydanticPlugin()],
)
```

> The adapter's `/chat` body is always `msgspec.Struct` + `JSONBody`. That is separate
> from **tool parameters**, which go through `SchemaAdapter` chosen by `@tool(params=...)`.

---

## Running the examples

```bash
pip install -e ".[fastapi]"
uvicorn examples.fastapi_app:app --reload
curl -N -X POST localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"order 123"}'
```

Without `LLM_API_KEY` the built-in EchoLLM replies, so you can still verify the chain.

---

## Tests

```bash
pip install -e ".[dev]"
pytest -q
```

Covers: chain integrity, argument validation, permissions, confirmation flow,
masking, SSE, trace queries, framework × model matrix, OTel export, gateway flow.

Verified on Python **3.10 and 3.12**. CI runs both versions on every push, plus a base
install check (core imports without a web framework) and a wheel content check.

---

## Design boundaries

- Only depends on the OpenAI-compatible protocol — no vendor lock-in
- The core imports no web framework
- No user system: plug `user_resolver` into your own auth
- No database: pending actions live in memory by default, swappable for Redis/DB

## License

MIT

## OpenTelemetry (optional)

```bash
pip install -e ".[otel]"
```

```python
from opentelemetry.sdk.trace import TracerProvider
from asgi_ai_toolkit.core import otel

provider = TracerProvider()
otel.configure(service_name="my-service", tracer_provider=provider)
```

The span tree is mirrored into OTel spans with the same parent/child relations
(`tool.execute → tool.run → upstream.call`). Without `opentelemetry-api`
installed, nothing changes.

---

## Gateway example

Runs "legacy system + AI gateway + panel" in one process:

```bash
pip install -e ".[fastapi]"
uvicorn examples.gateway.app:app --port 8080
```

Open http://127.0.0.1:8080 :

| Try | You will see |
|---|---|
| "search orders for keyboard" | calls the legacy `/legacy/orders` endpoint |
| "phone number of customer 1" | model side `*******1234`, card shows the full number |
| "refund 100 for order 1001" | a confirmation card; nothing runs until you click |

Switch roles in the top right: a regular employee cannot see the refund tool (it is
absent from the tool list).

The legacy system in `examples/gateway/mock_legacy.py` knows nothing about AI — it is
simply called a few more times.
