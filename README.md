# asgi-ai-toolkit

中文 · [English](README.en.md)

[![CI](https://github.com/cason37c/asgi-ai-toolkit/actions/workflows/ci.yml/badge.svg)](https://github.com/cason37c/asgi-ai-toolkit/actions/workflows/ci.yml)

给 Python 服务接入 AI 助手。用 `@tool` 注册业务函数，即可通过对话调用工具。工具包提供写操作确认、字段脱敏和链路追踪。

支持 FastAPI 与 Litestar（Django 版见 [django-ai-toolkit](https://github.com/cason37c/django-ai-toolkit)）。

## 在线演示

网络合规平台（FastAPI + Vue 3）：**<http://111.228.38.7:28397/asgi/>**

- 演示源码：[demo-network](https://github.com/cason37c/demo-network)
- 同场景 Django 版：<http://111.228.38.7:28397/>
- 演示账号在登录页直接列出；演示环境可能随时下线

---

## 安装

需要 Python 3.10 或更新版本，安装命令固定到 `v0.2.0`。

```bash
# FastAPI 项目
python -m pip install "asgi-ai-toolkit[fastapi] @ git+https://github.com/cason37c/asgi-ai-toolkit.git@v0.2.0"

# Litestar 项目
python -m pip install "asgi-ai-toolkit[litestar] @ git+https://github.com/cason37c/asgi-ai-toolkit.git@v0.2.0"
```

运行仓库示例或测试前，先克隆仓库并进入项目目录。

```bash
git clone https://github.com/cason37c/asgi-ai-toolkit.git
cd asgi-ai-toolkit
```

## 接入应用

先设置 `LLM_BASE_URL`、`LLM_API_KEY` 和 `LLM_MODEL`，选择支持工具调用的 OpenAI 兼容服务。`LLM_BASE_URL` 填服务的 API 根地址，例如 `https://api.openai.com/v1`，客户端会拼接 `/chat/completions`。

用下面的配置创建 `llm`，再选择一个框架接入。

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
    title="查订单",
    params=JsonSchemaAdapter({
        "type": "object",
        "properties": {"order_id": {"type": "integer", "title": "订单号"}},
        "required": ["order_id"],
    }),
)
async def order_get(ctx, args):
    return ToolResult.success(data={"id": args["order_id"], "status": "已发货"})

AIToolkit(path="/api/ai", llm=llm).install(app)
```

Litestar 用相同的 `llm` 配置。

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

ai = LitestarToolkit(path="/api/ai", llm=llm)
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
```

这两个接入片段演示只读工具。业务服务可以通过 `user_resolver` 接入自己的身份验证，待确认写操作要求稳定的用户 ID。

挂上这些端点：

| 方法 | 路径 | 作用 |
|---|---|---|
| POST | `/api/ai/chat` | SSE 流式对话 |
| GET | `/api/ai/capabilities` | 当前用户可见的工具 |
| GET | `/api/ai/tools/{name}` | 单个工具定义 |
| GET | `/api/ai/actions/{id}` | 查询本人在同一入口发起的动作 |
| POST | `/api/ai/actions/{id}/confirm` | 确认执行 |
| POST | `/api/ai/actions/{id}/reject` | 取消 |
| GET | `/api/ai/traces/{trace_id}` | **整条链路** |
| GET | `/api/ai/health` | 健康检查 |

---

## 扩展点：策略和审计由你决定

用 `policy_provider` 提供字段脱敏规则，用 `audit_sink` 接收工具执行结果的审计记录。

```python
from asgi_ai_toolkit.adapters.fastapi import AIToolkit
from asgi_ai_toolkit.core import CallbackAuditSink, FieldMeta

# ① 脱敏规则从哪来：数据库、配置中心、代码都行
class MyPolicy:
    def meta_for(self, spec):
        return {"phone": FieldMeta(mask=4)}       # 也可以 async def

# ② 示例把审计记录写到标准输出；也可以把回调接到自己的存储。
def write_audit(entry):
    print(entry.as_dict())

ai = AIToolkit(
    path="/api/ai",
    llm=llm,
    policy_provider=MyPolicy(),
    audit_sink=CallbackAuditSink(write_audit),
)
```

内置三个小工具：`DictPolicyProvider`（字典版策略）、`CallbackAuditSink`（任意函数）、
`MemoryAuditSink`（测试用）。

审计失败不会影响业务调用——库会吞掉异常并记一条 `audit.error`。

---

## 全链路日志（structlog）

对话请求以 `chat.turn` 为根记录 span。下面是使用内置 `LLMClient` 调用工具时的部分链路。HTTP 请求、响应和工具结果是结构化日志事件，通过 `trace_id` 关联。

```
chat.turn
├─ llm.call
├─ llm.request
└─ tool.execute
   ├─ tool.check
   ├─ tool.validate
   └─ tool.run
```

日志用 **structlog** 输出，一行一个 JSON，`trace_id` / `span_id` 由 processor 自动注入：

```json
{"level":"info","event":"tool.result","trace_id":"abc123","span_id":"a1b2c3d4",
 "ts":"2026-12-11T06:27:14.646Z","tool":"book_search","ok":true,"latency_ms":83}
```

工具调用事件用 `args_keys` 记录参数名。对额外写入的日志事件，默认也只保留 `args`、`payload` 和 `data` 字典的键名。`configure(log_args=True)` 可保留这些字典，日志处理器只遮盖名称匹配的顶层敏感字段。

用响应的 `X-Trace-Id` 请求 `GET /api/ai/traces/{trace_id}` 可查看当前进程仍保留的链路。应用可以在宿主层限制该诊断接口的访问。

```python
from asgi_ai_toolkit.core import configure

def write_log(record):
    print(record)

configure(sink=write_log, level="info", log_args=False)
```

---

## 参数声明

| 框架 | 参数模型 | 适配器 |
|---|---|---|
| **FastAPI** | Pydantic `BaseModel` | `PydanticAdapter` |
| **Litestar**（原生） | `msgspec.Struct` | `MsgspecAdapter` |
| **Litestar** | Pydantic `BaseModel` | `PydanticAdapter` |
| 任意 | JSON Schema 字典 | `JsonSchemaAdapter` |

`JsonSchemaAdapter` 支持顶层必填字段、基本类型、枚举、数值范围和默认值。字段上的 `ai` 元信息可以作为同名工具结果字段的脱敏规则。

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

用 `upstream()` 调用 HTTP 接口并记录链路。示例假定已经定义 `OrderQuery` 且配置了 `ERP_BASE_URL`。

```python
import os

from asgi_ai_toolkit.core import ToolResult, tool, upstream

erp_base_url = os.environ["ERP_BASE_URL"].rstrip("/")

@tool(title="通过 ERP 查订单", params=OrderQuery)
async def erp_order_get(ctx, args):
    async with upstream("erp", "GET", f"{erp_base_url}/api/orders/{args['order_id']}") as resp:
        data = resp.json()
    return ToolResult.success(data=data["data"])
```

网络请求异常或 HTTP 状态码达到 400 时会抛出 `UpstreamError`。默认创建的客户端会应用 `timeout`，传入 `client=` 时使用该客户端自己的超时配置。

## 写操作确认

```python
@tool(kind="action", confirm=True, risk="high")
async def refund(ctx, args): ...
```

模型调用时不会执行，而是返回 `pending_action_id`；前端确认后走
`POST /api/ai/actions/{id}/confirm` 才真正执行。默认内存存储中的待确认动作有效期为 10 分钟。

`check=` 和 `surface` 同时约束工具列表、详情和执行。`@tool` 默认用函数名注册，重名时报错，可用 `name=` 指定唯一名称。

待确认动作要求 `user_resolver` 提供稳定的 `user.id`。使用非默认 `surface` 时，发起人在查询、确认或取消请求中通过 `X-AI-Surface` 传入同一个值。
查询状态可以区分 `pending`、`executing`、`succeeded`、`failed`、`unknown`、`rejected` 和 `expired`。
下游执行结果无法确定时会记录 `unknown`，需要核对业务结果。工具可把 `ctx.action_id` 传给支持幂等的下游接口。

---

## 合规：两条通道

- `data` → 进模型上下文，按字段策略脱敏/屏蔽
- `ui` → 随聊天 SSE 的 `tool_result` 事件交给前端，前端可按需渲染卡片

```python
from asgi_ai_toolkit.core import ToolResult, tool

@tool(title="查客户", mask={"phone": 4})
async def customer_get(ctx, args):
    phone = "13800001234"
    return ToolResult.success(
        data={"phone": phone},
        ui={"type": "entity.detail", "props": {"fields": [{"label": "手机号", "value": phone}]}},
    )
```

模型看到 `*******1234`。聊天 SSE 仍包含原始 `data` 和 `ui`，可供前端展示完整值。

### 嵌套结构与上游 URL

- **任意层级**的同名字段都会打码：`{"customer": {"phone": ...}}`、`[{"phone": ...}]` 都覆盖
- `mask=0` 遮盖整个值，正整数表示最多保留的尾部字符数。
- `mask={"id_card": {"block": True}}` 将匹配字段替换为 `[已屏蔽]`。
- 也可以用点号精确指定：`mask={"customer.phone": 4}`（顶层的 `phone` 不受影响）
- 上游调用日志里的 URL 会去掉 userinfo，query 值一律变成 `***`：

```json
{"event":"upstream.request","url":"https://legacy/api/orders?phone=***&token=***"}
```

- `message` 会发给前端和模型。敏感值应放在配置了字段规则的 `data` 中。
- 字段脱敏适用于字典或列表形式的 `data`，纯字符串会原样传给模型。

---

## Litestar

```python
from litestar import Litestar
from asgi_ai_toolkit.adapters.litestar import LitestarToolkit

ai = LitestarToolkit(path="/api/ai", llm=llm)
app = Litestar(route_handlers=[ai.router], middleware=ai.middleware)
```

工具参数可以使用 `msgspec.Struct` 或 Pydantic `BaseModel`。使用 Pydantic 时安装 `pydantic`，并将模型传给 `@tool(params=...)`。

```python
from pydantic import BaseModel, Field

class OrderQuery(BaseModel):
    order_id: int = Field(title="订单号")
```

Litestar 适配器的 `/api/ai/chat` 请求体使用 `msgspec.Struct`。工具参数由 `@tool(params=...)` 选择对应的适配器。

---

## 运行示例

在仓库根目录任选一组命令启动服务。两个快速入门示例使用内置回显模型来验证 SSE 接入。

```bash
python -m pip install -e ".[fastapi]" uvicorn
python -m uvicorn examples.fastapi_quickstart:app --reload
```

```bash
python -m pip install -e ".[litestar]" uvicorn
python -m uvicorn examples.litestar_quickstart:app --reload
```

在另一个终端发送请求。

```bash
curl -N -X POST http://127.0.0.1:8000/api/ai/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"查订单 123"}'
```

使用真实模型验证工具调用时，先设置 `LLM_API_KEY`，再启动 `python -m uvicorn examples.fastapi_app:app --reload`。示例默认使用 DeepSeek，可通过 `LLM_BASE_URL` 和 `LLM_MODEL` 指定其他兼容服务。

---

## 测试

```bash
python -m pip install -e ".[dev]"
python -m pytest -q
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

[MIT](LICENSE)

## OpenTelemetry（可选）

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

应用启动时调用上述配置，工具包的 span 会保留父子关系并通过配置的导出器输出。

---

## 网关示例

网关示例在同一进程运行模拟业务接口、AI 网关和面板。在仓库根目录启动。

```bash
python -m pip install -e ".[fastapi]" uvicorn
python -m uvicorn examples.gateway.app:app --port 8080
```

打开 <http://127.0.0.1:8080>。要尝试下表中的工具调用，请设置 `LLM_API_KEY`。示例默认使用 DeepSeek，可通过 `LLM_BASE_URL` 和 `LLM_MODEL` 指定其他兼容服务。未设置密钥时，面板使用回显模式。

| 试试 | 会看到 |
|---|---|
| 「查一下键盘的订单」 | 调老系统 `/legacy/orders`，返回订单 |
| 「客户 1 的手机号」 | 模型侧 `*******1234`，卡片里是完整号码 |
| 「给 1001 退 100 元」 | 弹出确认卡片，点确认才执行 |

右上角可以切换演示角色。普通员工的工具列表里没有退款，主管可以发起退款确认。面板用请求头模拟角色，集成到业务应用时应通过 `user_resolver` 获取已验证的身份。

## 可选的 OpenAI SDK 客户端

默认使用 HTTPX。用 \`pip install "asgi-ai-toolkit[openai]"\` 安装 SDK 2.x，在应用里设置

\`\`\`python
LLMClient(provider="openai", base_url=base_url, api_key=api_key, model=model)
\`\`\`

切回 \`"httpx"\` 即可恢复默认实现。两种客户端使用原有的模型名、密钥与 Chat Completions 地址，支持兼容服务。工具授权和确认仍由 Toolkit 处理。SDK 自带的重试已关闭，由 Toolkit 统一控制。自定义适配器可实现 Provider.stream 上下文管理器，返回流式响应字典迭代器。
