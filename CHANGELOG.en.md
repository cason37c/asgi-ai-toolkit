# Changelog

[中文](CHANGELOG.md) · English

## 0.2.0

- Tool listing, details, and execution share one permission check. Reading, confirming, and rejecting pending actions requires a matching user ID and surface.
- Write confirmation uses atomic state transitions. Action status can report `executing`, `succeeded`, `failed`, or `unknown`. Handlers can use `ctx.action_id` as a downstream idempotency key.
- `mask=0` masks the entire field. Only the projected tool result enters the model context.
- `@tool` raises `ToolNameConflict` on duplicate registration. Set a unique `name=` for each tool.

To upgrade, configure a `user_resolver` that supplies a stable user ID for writes that require confirmation. Custom `ActionStore` implementations need `transition(action_id, *, expected_status, status)` to check the current status and expiration and apply the update atomically.

## 0.1.0

First usable release, installed from git.

**Integration**

- 15-line examples for FastAPI and Litestar
- Tool parameters via Pydantic / msgspec / raw JSON Schema
- One-command gateway demo (legacy system + assistant + panel)

**Core**

- `@tool` declaration plus an executor (validate → authorize → confirm → run → comply)
- Writes are suspended until confirmed; expires after 10 minutes; only the requester can confirm
- Permission filtering: tools you may not use never reach the model's tool list

**Safety**

- Field masking/blocking, including nested structures and dot paths
- Separate channels for the model (`model_payload`) and the UI (`ui`)
- Upstream URLs redacted; logs record argument names only

**Observability**

- Span tree plus `GET /traces/{id}`
- structlog JSON events with `trace_id` / `span_id` injected
- Optional OpenTelemetry export with matching parent/child relations

**Extension points**

- `PolicyProvider`: masking rules can come from a database or config service
- `AuditSink`: notified after every tool call

**Engineering**

- 42 tests, green on Python 3.10 and 3.12
- Zero ruff findings; CI covers base install and wheel contents
