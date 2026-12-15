# asgi-ai-toolkit

[中文](README.md) · English

[![CI](https://github.com/cason37c/asgi-ai-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/cason37c/asgi-ai-toolkit/actions/workflows/ci.yml)

Add an AI assistant to a Python service. Register business functions with `@tool` to call them in chat, require confirmation for writes, mask fields, and trace requests.

Works with FastAPI and Litestar. (The Django version lives in
[django-ai-toolkit](https://github.com/cason37c/django-ai-toolkit).)

## Live demo

Network compliance platform (FastAPI + Vue 3): **<http://111.228.38.7:28397/asgi/>**

- Demo source: [demo-network](https://github.com/cason37c/demo-network)
- Same scenario with Django: <http://111.228.38.7:28397/>
- Demo accounts are listed on the login page; the live demo may be taken offline at any time.

---

## Install

Requires Python 3.10 or later. These commands install `v0.2.0`.

```bash
# FastAPI project
python -m pip install "asgi-ai-toolkit[fastapi] @ git+https://github.com/cason37c/asgi-ai-toolkit.git@v0.2.0"

# Litestar project
python -m pip install "asgi-ai-toolkit[litestar] @ git+https://github.com/cason37c/asgi-ai-toolkit.git@v0.2.0"
```

Clone the repository and enter its root before running the bundled examples or tests.

```bash
git clone https://github.com/cason37c/asgi-ai-toolkit.git
cd asgi-ai-toolkit
```

## Integrating with an application

Set `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL` for an OpenAI-compatible service that supports tool calling. Use the API base URL, such as `https://api.openai.com/v1`. The client appends `/chat/completions`.

Create `llm` with the configuration below, then choose your framework.

```python
import os

from asgi_ai_toolkit.core.llm import LLMClient

llm = LLMClient(
    base_url=os.environ["LLM_BASE_URL"],
    api_key=os.environ["LLM_API_KEY"],
    model=os.environ["LLM_MODEL"],
)
```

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

AIToolkit(path="/api/ai", llm=llm).install(app)
```

Litestar uses the same `llm` configuration.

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

ai = LitestarToolkit(path="/api/ai", llm=llm)
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
```

Both snippets demonstrate read-only tools. Connect `user_resolver` to your application's authentication when you need an identity. Writes that require confirmation need a stable user ID.

These endpoints are mounted:

| Method | Path | Purpose |
|---|---|---|
| POST | `/api/ai/chat` | SSE streaming chat |
| GET | `/api/ai/capabilities` | tools visible to the current user |
| GET | `/api/ai/tools/{name}` | one tool definition |
| GET | `/api/ai/actions/{id}` | status of a requester's action on the same surface |
| POST | `/api/ai/actions/{id}/confirm` | confirm and execute |
| POST | `/api/ai/actions/{id}/reject` | cancel |
| GET | `/api/ai/traces/{trace_id}` | **the whole chain** |
| GET | `/api/ai/health` | health check |

---

## Extension points: policy and audit are yours

Use `policy_provider` to supply field-masking rules and `audit_sink` to receive audit records for tool results.

```python
from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core import CallbackAuditSink, FieldMeta

# 1) Where masking rules come from: a database, a config service, plain code
class MyPolicy:
    def meta_for(self, spec):
        return {"phone": FieldMeta(mask=4)}       # may also be `async def`

# 2) Print the audit record or replace this callback with your own storage.
def write_audit(entry):
    print(entry.as_dict())

ai = AIToolkit(
    path="/api/ai",
    llm=llm,
    policy_provider=MyPolicy(),
    audit_sink=CallbackAuditSink(write_audit),
)
```

Three small helpers ship with it: `DictPolicyProvider` (dict-based policies),
`CallbackAuditSink` (any function), `MemoryAuditSink` (tests).

A failing audit sink never breaks the business call — the library swallows the
exception and logs an `audit.error` event.

---

## Full-chain logging (structlog)

A chat request records spans rooted at `chat.turn`. This example shows part of a trace for a tool call using the built-in `LLMClient`. HTTP requests, HTTP responses, and tool results are structured log events linked by `trace_id`.

```
chat.turn
├─ llm.call
├─ llm.request
└─ tool.execute
   ├─ tool.check
   ├─ tool.validate
   └─ tool.run
```

Logging is powered by **structlog**: one JSON object per line, with `trace_id` /
`span_id` injected by a processor:

```json
{"level":"info","event":"tool.result","trace_id":"abc123","span_id":"a1b2c3d4",
 "ts":"2026-12-11T06:27:14.646Z","tool":"book_search","ok":true,"latency_ms":83}
```

Tool call events log argument names in `args_keys`. For additional log events, dictionary fields such as `args`, `payload`, and `data` retain only their keys by default. `configure(log_args=True)` preserves those dictionaries. The log processor masks sensitive keys at the top level.

Use the response's `X-Trace-Id` with `GET /api/ai/traces/{trace_id}` to inspect a trace still held in the current process. The host application can restrict access to this diagnostic endpoint.

```python
from asgi_ai_toolkit.core import configure

def write_log(record):
    print(record)

configure(sink=write_log, level="info", log_args=False)
```

---

## Parameter declarations

| Framework | Model layer | Adapter |
|---|---|---|
| **FastAPI** | Pydantic `BaseModel` | `PydanticAdapter` |
| **Litestar** (native) | `msgspec.Struct` | `MsgspecAdapter` |
| **Litestar** | Pydantic `BaseModel` | `PydanticAdapter` |
| any | JSON Schema dictionary | `JsonSchemaAdapter` |

`JsonSchemaAdapter` supports top-level required fields, basic types, enums, numeric bounds, and defaults. A field's `ai` metadata can provide the masking rule for tool result fields with the same name.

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

Use `upstream()` for traced HTTP requests. This example assumes you have defined `OrderQuery` and set `ERP_BASE_URL`.

```python
import os

from asgi_ai_toolkit.core import ToolResult, tool, upstream

erp_base_url = os.environ["ERP_BASE_URL"].rstrip("/")

@tool(title="Get order from ERP", params=OrderQuery)
async def erp_order_get(ctx, args):
    async with upstream("erp", "GET", f"{erp_base_url}/api/orders/{args['order_id']}") as resp:
        data = resp.json()
    return ToolResult.success(data=data["data"])
```

`upstream()` raises `UpstreamError` on network failures or HTTP status codes of 400 or higher. The default HTTP client applies `timeout`. When you pass `client=`, that client's timeout settings apply.

## Write confirmation

```python
@tool(kind="action", confirm=True, risk="high")
async def refund(ctx, args): ...
```

A tool call returns a `pending_action_id` and waits for the requester to confirm through `POST /api/ai/actions/{id}/confirm`. In the default memory store, pending actions expire after 10 minutes.

`check=` and `surface` govern the tool list, tool details, and execution. `@tool`
defaults to the function name and rejects duplicates. Set a unique `name=` when needed.

For writes that require confirmation, `user_resolver` must supply a stable `user.id`.
For a non-default `surface`, send the same value in `X-AI-Surface` when reading, confirming, or rejecting the action.
Status can be `pending`, `executing`, `succeeded`, `failed`, `unknown`, `rejected`, or
`expired`. Check the downstream system if the status is `unknown`. The handler can
pass `ctx.action_id` as an idempotency key to a downstream API that supports one.

---

## Compliance: two channels

- `data` → goes into the model context, masked/blocked per field policy
- `ui` → sent in the chat SSE `tool_result` event so the frontend can render a card

```python
from asgi_ai_toolkit.core import ToolResult, tool

@tool(title="Get customer", mask={"phone": 4})
async def customer_get(ctx, args):
    phone = "13800001234"
    return ToolResult.success(
        data={"phone": phone},
        ui={"type": "entity.detail", "props": {"fields": [{"label": "Phone", "value": phone}]}},
    )
```

The model sees `*******1234`. The chat SSE event contains the original `data` and `ui` for the frontend.

### Nested fields and upstream URLs

- Fields with a matching **name at any depth** are masked: `{"customer": {"phone": ...}}`
  and `[{"phone": ...}]` are both covered
- `mask=0` masks the entire value. A positive integer sets the maximum number of visible trailing characters.
- `mask={"id_card": {"block": True}}` replaces the matching value with `[已屏蔽]`.
- Dot paths give precision: `mask={"customer.phone": 4}` leaves a top-level `phone` alone
- Upstream log URLs drop userinfo and mask every query value:

```json
{"event":"upstream.request","url":"https://legacy/api/orders?phone=***&token=***"}
```

- `message` is sent to both the frontend and the model. Put sensitive values in `data` with field rules.
- Field masking applies to dictionaries and lists in `data`. Plain strings are sent to the model as-is.

---

## Litestar

```python
from litestar import Litestar
from asgi_ai_toolkit.adapters.litestar import LitestarToolkit

ai = LitestarToolkit(path="/api/ai", llm=llm)
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
```

Tool parameters can use `msgspec.Struct` or a Pydantic `BaseModel`. To use Pydantic, install `pydantic` and pass the model to `@tool(params=...)`.

```python
from pydantic import BaseModel, Field

class OrderQuery(BaseModel):
    order_id: int = Field(title="Order ID")
```

The Litestar adapter uses `msgspec.Struct` for the `/api/ai/chat` request body. `@tool(params=...)` selects the adapter for tool parameters.

---

## Running the examples

From the repository root, choose one of the following command pairs. Both quickstarts use a built-in echo model to demonstrate SSE.

```bash
python -m pip install -e ".[fastapi]" uvicorn
python -m uvicorn examples.fastapi_quickstart:app --reload
```

```bash
python -m pip install -e ".[litestar]" uvicorn
python -m uvicorn examples.litestar_quickstart:app --reload
```

Send a request from a second terminal.

```bash
curl -N -X POST http://127.0.0.1:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"order 123"}'
```

To try tool calls with a model, set `LLM_API_KEY`, then run `python -m uvicorn examples.fastapi_app:app --reload`. The example defaults to DeepSeek. Set `LLM_BASE_URL` and `LLM_MODEL` to use another compatible service.

---

## Tests

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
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

[MIT](LICENSE)

## OpenTelemetry (optional)

```bash
python -m pip install opentelemetry-sdk
```

```python
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
from asgi_ai_toolkit.core import otel

provider = TracerProvider(resource=Resource.create({"service.name": "my-service"}))
provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))
otel.configure(tracer_provider=provider)
```

Run this configuration when the application starts. The configured exporter receives OpenTelemetry spans with the toolkit's parent-child relationships.

---

## Gateway example

The gateway demo runs a mock business backend, an AI gateway, and a panel in one process. Start it from the repository root.

```bash
python -m pip install -e ".[fastapi]" uvicorn
python -m uvicorn examples.gateway.app:app --port 8080
```

Open <http://127.0.0.1:8080>. Set `LLM_API_KEY` to try the tool calls below. The example defaults to DeepSeek. Set `LLM_BASE_URL` and `LLM_MODEL` to use another compatible service. With no API key, the panel uses the echo model.

| Try | You will see |
|---|---|
| "search orders for keyboard" | calls the legacy `/legacy/orders` endpoint |
| "phone number of customer 1" | model side `*******1234`, card shows the full number |
| "refund 100 for order 1001" | a confirmation card; nothing runs until you click |

Switch demo roles in the top right. The refund tool is available to supervisors for confirmation and hidden from the regular employee's tool list. The panel simulates roles through request headers. Use `user_resolver` to get a verified identity when integrating with a business application.
