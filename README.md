# asgi-ai-toolkit

中文 · [English](README.en.md)

[![CI](https://github.com/cason37c/asgi-ai-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/cason37c/asgi-ai-toolkit/actions/workflows/ci.yml)

给任意 Python 服务加一个 AI 助手：**声明工具的输入输出，就得到对话、确认、合规和全链路日志**。

支持 FastAPI 与 Litestar（Django 版见 [django-ai-toolkit](https://github.com/cason37c/django-ai-toolkit)）。

---

## 安装

不发 PyPI，直接从 git 装，按 tag 锁版本：

```bash
# FastAPI 项目
pip install "asgi-ai-toolkit[fastapi] @ git+https://github.com/cason37c/asgi-ai-toolkit.git@v0.2.0"

# Litestar 项目
pip install "asgi-ai-toolkit[litestar] @ git+https://github.com/cason37c/asgi-ai-toolkit.git@v0.2.0"
```

本地开发：

```bash
git clone https://github.com/cason37c/asgi-ai-toolkit.git
cd asgi-ai-toolkit
pip install -e ".[dev]"
pytest -q
```

> 将 `@v0.2.0` 换成其他标签即可锁定对应版本。去掉标签会跟随 `main`。

## 30 秒接入

```python
from fastapi import FastAPI
from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core import JsonSchemaAdapter, ToolResult, tool

app = FastAPI()

@tool(
    title="查订单",
    params=JsonSchemaAdapter({
        "type": "object",
        "properties": {"order_id": {"type": "integer", "title": "订单号"}},
        "required": ["order_id"],
    }),
)
async def order_get(ctx, args):
    return ToolResult.success(data={"id": args["order_id"], "status": "已发货"})

AIToolkit(path="/api/ai", llm=your_llm, user_resolver=get_user).install(app)
```

Litestar 版本（`examples/litestar_quickstart.py`）：

```python
import msgspec
from litestar import Litestar
from asgi_ai_toolkit.adapters.litestar import LitestarToolkit
from asgi_ai_toolkit.core import ToolResult, tool

class OrderQuery(msgspec.Struct):
    order_id: int

@tool(title="查订单", params=OrderQuery)
async def order_get(ctx, args):
    return ToolResult.success(data={"id": args["order_id"], "status": "已发货"})

ai = LitestarToolkit(path="/api/ai", llm=your_llm)
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
```

可直接运行的完整示例：

```bash
uvicorn examples.fastapi_quickstart:app --reload
uvicorn examples.litestar_quickstart:app --reload
```

挂上这些端点：

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/ai/chat` | SSE 流式对话 |
| GET | `/api/ai/capabilities` | 当前用户可见的工具 |
| GET | `/api/ai/tools/{name}` | 单个工具定义 |
| GET | `/api/ai/actions/{id}` | 动作状态 |
| POST | `/api/ai/actions/{id}/confirm` | 确认执行 |
| POST | `/api/ai/actions/{id}/reject` | 取消 |
| GET | `/api/ai/traces/{trace_id}` | **整条链路** |
| GET | `/api/ai/health` | 健康检查 |

---

## 扩展点：策略和审计由你决定

库不存策略、不存审计——只在这两个时机通知你。

```python
from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core import CallbackAuditSink, FieldMeta

# ① 脱敏规则从哪来：数据库、配置中心、代码都行
class MyPolicy:
    def meta_for(self, spec):
        return {"phone": FieldMeta(mask=4)}       # 也可以 async def

# ② 每次调用结束都要通知你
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

内置三个小工具：`DictPolicyProvider`（字典版策略）、`CallbackAuditSink`（任意函数）、
`MemoryAuditSink`（测试用）。

审计失败不会影响业务调用——库会吞掉异常并记一条 `audit.error`。

---

## 全链路日志（structlog）

一次请求产生一棵 span 树，所有日志共享同一个 `trace_id`：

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

日志用 **structlog** 输出，一行一个 JSON，`trace_id` / `span_id` 由 processor 自动注入：

```json
{"level":"info","event":"tool.result","trace_id":"abc123","span_id":"a1b2c3d4",
 "ts":"2026-12-11T06:27:14.646Z","tool":"book_search","ok":true,"latency_ms":83}
```

### 四条规则

1. **只记参数名**（`args_keys`），需要时 `configure(log_args=True)`
2. 敏感字段（password / token / phone…）在 processor 层统一打码
3. `GET /traces/{trace_id}` 返回树形链路
4. 换 sink 接观测系统：`configure(sink=my_writer)`；或接 structlog 的 processor

```python
from asgi_ai_toolkit.core import configure
configure(sink=my_writer, level="info", log_args=False)
```

> 想要 OpenTelemetry？span 树已经独立成层，后续加 `opentelemetry-api` 导出即可，不影响日志。

---

## 参数声明

| 框架 | 参数模型 | 适配器 |
|---|---|---|
| **FastAPI** | Pydantic `BaseModel` | `PydanticAdapter` |
| **Litestar**（原生） | `msgspec.Struct` | `MsgspecAdapter` |
| **Litestar**（Pydantic 插件） | Pydantic `BaseModel` | `PydanticAdapter` |
| 任意 | 裸 JSON Schema | `JsonSchemaAdapter` |

```python
from pydantic import BaseModel, Field

class BlockIp(BaseModel):
    ip: str = Field(title="IP 地址")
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

## 调用老系统接口

不需要声明式封装：写普通函数，用 `upstream()` 收掉重复的超时/状态码/日志：

```python
from asgi_ai_toolkit.core import upstream

@tool(title="查订单", params=OrderQuery)
async def order_get(ctx, args):
    async with upstream("erp", "GET", f"{ERP}/api/orders/{args['order_id']}") as resp:
        data = resp.json()
    return ToolResult.success(data=data["data"])
```

它自动做四件事：写入链路 span、记录状态码与耗时、非 2xx 抛 `UpstreamError`、超时控制。

> 接口很多（10+）且逻辑一致时，才值得再加 `HttpTool` / YAML 声明层。当前不提供。

## 写操作确认

```python
@tool(kind="action", confirm=True, risk="high")
async def refund(ctx, args): ...
```

模型调用时不会执行，而是返回 `pending_action_id`；前端确认后走
`POST /actions/{id}/confirm` 才真正执行。动作默认 10 分钟过期。

`check=` 和 `surface` 同时约束工具列表、详情和执行。`@tool` 默认用函数名注册，重名时报错，可用 `name=` 指定唯一名称。

待确认动作要求 `user_resolver` 提供稳定的 `user.id`。发起人使用同一个 `surface` 查询、确认或取消动作。
查询状态可以区分 `pending`、`executing`、`succeeded`、`failed`、`unknown`、`rejected` 和 `expired`。
下游执行结果无法确定时会记录 `unknown`，需要核对业务结果。工具可把 `ctx.action_id` 传给支持幂等的下游接口。

---

## 合规：两条通道

- `data` → 进模型上下文，按字段策略脱敏/屏蔽
- `ui` → 只渲染成卡片，**永不进模型**

```python
@tool(title="查客户", mask={"phone": 4}, params=CustomerQuery)
async def customer_get(ctx, args):
    return ToolResult.success(
        data={"phone": "13800001234"},     # 模型看到 *******1234
        ui={"type": "entity.detail", ...}, # 界面看到完整值
    )
```

> 模型拿到的 tool 消息用的是脱敏后的 payload，界面拿到完整值——两条通道在 agent 层就分开了。

### 嵌套结构与上游 URL

```python
@tool(title="查客户", mask={"phone": 4, "id_card": {"block": True}}, params=CustomerQuery)
```

- **任意层级**的同名字段都会打码：`{"customer": {"phone": ...}}`、`[{"phone": ...}]` 都覆盖
- `mask=0` 遮盖整个值，正整数表示最多保留的尾部字符数。
- 也可以用点号精确指定：`mask={"customer.phone": 4}`（顶层的 `phone` 不受影响）
- 上游调用日志里的 URL 会去掉 userinfo，query 值一律变成 `***`：

```json
{"event":"upstream.request","url":"https://legacy/api/orders?phone=***&token=***"}
```

> 原始 `payload` 不会被改坏——脱敏只发生在模型通道的副本上。

**已知边界**（别踩）：

- `message` 是给用户看的文本，不做自动脱敏——别把敏感值拼进 message
- `data` 不是 dict/list 时（例如纯字符串）不脱敏

---

## Litestar

```python
from litestar import Litestar
from asgi_ai_toolkit.adapters.litestar import LitestarToolkit

ai = LitestarToolkit(path="/api/ai", llm=your_llm)
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
```

同一份 core、同一个链路中间件。工具参数两种都可以：

```python
# ① msgspec（Litestar 原生）
import msgspec

class OrderQuery(msgspec.Struct):
    order_id: int

# ② Pydantic（启用插件，路由模型也能用 Pydantic）
from litestar.plugins.pydantic import PydanticPlugin
from pydantic import BaseModel, Field

class OrderQuery(BaseModel):
    order_id: int = Field(title="订单号")

app = Litestar(
    route_handlers=[ai.router],
    middleware=ai.middleware,
    plugins=[PydanticPlugin()],
)
```

> 适配器的 `/chat` 请求体固定用 `msgspec.Struct` + `JSONBody`，与**工具参数**用哪个库无关——
> 工具参数走 `SchemaAdapter`，由 `@tool(params=...)` 决定。

---

## 运行示例

```bash
pip install -e ".[fastapi]"
uvicorn examples.fastapi_app:app --reload
curl -N -X POST localhost:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"查订单 123"}'
```

不配 `LLM_API_KEY` 时用内置 EchoLLM，方便验证链路。

---

## 测试

```bash
pip install -e ".[dev]"
pytest -q
```

覆盖：链路完整性、参数校验、权限、确认流、脱敏、SSE、trace 查询。

在 Python **3.10 与 3.12** 上验证通过。CI 每次 push 跑这两个版本，另外检查 base 安装（不装 Web 框架也能 import core）和 wheel 内容。

---

## 设计边界

- 只依赖 OpenAI 兼容协议，不绑定某家模型
- 核心不依赖任何 Web 框架
- 不内置用户体系：通过 `user_resolver` 接你的鉴权
- 不内置数据库：确认动作默认内存存储，可换 Redis/DB

## License

MIT

## OpenTelemetry（可选）

```bash
pip install -e ".[otel]"
```

```python
from opentelemetry.sdk.trace import TracerProvider
from asgi_ai_toolkit.core import otel

provider = TracerProvider()
otel.configure(service_name="my-service", tracer_provider=provider)
```

我们的 span 树会同步导出为 OTel span，父子关系保持一致（`tool.execute → tool.run → upstream.call`）。
没装 `opentelemetry-api` 时功能完全不受影响。

---

## 网关示例

一个进程里同时跑"老系统 + AI 网关 + 面板"：

```bash
pip install -e ".[fastapi]"
uvicorn examples.gateway.app:app --port 8080
```

打开 http://127.0.0.1:8080 ：

| 试试 | 会看到 |
|---|---|
| 「查一下键盘的订单」 | 调老系统 `/legacy/orders`，返回订单 |
| 「客户 1 的手机号」 | 模型侧 `*******1234`，卡片里是完整号码 |
| 「给 1001 退 100 元」 | 弹出确认卡片，点确认才执行 |

右上角切换角色：普通员工看不到退款工具（工具列表里就没有）。

老系统 `examples/gateway/mock_legacy.py` 完全不知道 AI 的存在——它只是被多调了几次。

