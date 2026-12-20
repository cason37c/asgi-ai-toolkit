# 更新日志

中文 · [English](CHANGELOG.en.md)

## 0.2.3

- `ToolSpec` 构造时强制校验 `description` 必须是字符串；传错类型会立即抛出带工具名的 `TypeError`，避免到模型请求时才出现 400。

## 0.2.2

- 写操作确认支持可选 Action Guard：提议时保存目标基线，确认时重算。记录发生变化时旧动作标记为 `superseded`，不执行，系统生成新的待确认动作并通过确认接口返回新的 `pending_action_id`。
- 待确认结果的数据中包含 `args`、`tool`、`title`，供前端展示当前确认内容；确认接口会返回 `pending_action_id`，供重新确认流程使用。
- 新增 `ActionRecheck` 以及 `ToolSpec.guard` / `@tool(guard=...)`，自定义写工具可接入重算机制。

## 0.2.1

- `LLMClient` 加入有界重试：连接错误、超时、429、5xx 按指数退避重试
  （`max_retries=2` / `retry_backoff=0.5` 构造参数可配）。
- 已经输出 token 后不再重试，避免重复输出和重复计费；400 / 401 / 403 立即抛出。
- `llm.retry` 事件记录尝试次数、状态码和退避时长；`llm.response` 增加 `attempts`。

## 0.2.0

- 工具列表、详情和执行使用同一套权限判断。待确认动作按用户 ID 和入口限制查询、确认及取消。
- 写操作确认使用原子状态更新。状态接口会报告 `executing`、`succeeded`、`failed` 或 `unknown`。工具可用 `ctx.action_id` 作为下游幂等键。
- `mask=0` 会遮盖完整字段。模型只接收专门生成的工具结果，其中结构化 `data` 按字段规则脱敏。
- `@tool` 遇到同名注册时抛出 `ToolNameConflict`。可为不同工具设置唯一的 `name=`。

升级时，请为待确认写操作配置能提供稳定用户 ID 的 `user_resolver`。自定义 `ActionStore` 需实现 `transition(action_id, *, expected_status, status)`，在同一个原子操作中检查当前状态、过期时间并更新状态。

## 0.1.0

首个版本。

**接入**

- FastAPI 与 Litestar 快速入门示例
- 工具参数支持 Pydantic / msgspec / 裸 JSON Schema
- 网关示例（模拟业务接口、助手和面板）

**核心**

- `@tool` 声明 + 执行器（校验 → 鉴权 → 确认 → 执行 → 合规）
- 写操作挂起确认，默认 10 分钟过期。动作记录了发起人 ID 时检查确认者身份
- 权限过滤：没权限的工具不出现在模型看到的列表里

**安全**

- 字段脱敏/屏蔽，支持嵌套结构与点号路径
- 模型通道（`model_payload`）与界面通道（`ui`）分离
- 上游调用 URL 脱敏，工具调用事件记录参数名

**可观测**

- trace 树 + `GET /traces/{id}` 查询
- structlog 结构化日志（`trace_id` / `span_id` 自动注入）
- OpenTelemetry 可选导出，父子关系一致

**扩展点**

- `PolicyProvider`：脱敏规则从数据库/配置中心来
- `AuditSink`：每次调用结束通知使用方

**工程**

- 42 个测试，Python 3.10 / 3.12 双通过
- ruff 零问题；CI 含 base 安装与 wheel 内容检查
