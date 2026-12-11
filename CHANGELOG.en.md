# Changelog

[中文](CHANGELOG.md) · English

## 0.2.0

- Tool listing, details, and execution share one permission check. Reading, confirming, and rejecting pending actions requires a matching user ID and surface.
- Write confirmation uses atomic state transitions. Action status can report `executing`, `succeeded`, `failed`, or `unknown`. Handlers can use `ctx.action_id` as a downstream idempotency key.
- `mask=0` masks the entire field. The model receives a separate tool result with field rules applied to structured `data`.
- `@tool` raises `ToolNameConflict` on duplicate registration. Set a unique `name=` for each tool.

To upgrade, configure a `user_resolver` that supplies a stable user ID for writes that require confirmation. Custom `ActionStore` implementations need `transition(action_id, *, expected_status, status)` to check the current status and expiration and apply the update atomically.

## 0.1.0

Initial release.

**Integration**

- Quickstart examples for FastAPI and Litestar
- Tool parameters via Pydantic / msgspec / raw JSON Schema
- Gateway demo with a mock business backend, assistant, and panel

**Core**

- `@tool` declaration plus an executor (validate → authorize → confirm → run → comply)
- Pending writes expire after 10 minutes by default. Confirmation checks the requester when the action records a user ID
- Permission filtering: tools you may not use never reach the model's tool list

**Safety**

- Field masking/blocking, including nested structures and dot paths
- Separate channels for the model (`model_payload`) and the UI (`ui`)
- Redaction for upstream URLs and argument names in tool call events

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
