# 更新日志

中文 · [English](CHANGELOG.en.md)

## 0.1.0

首个可用版本，从 git 安装。

**接入**

- FastAPI 与 Litestar 各 15 行示例
- 工具参数支持 Pydantic / msgspec / 裸 JSON Schema
- 一条命令起的网关示例（老系统 + 助手 + 面板）

**核心**

- `@tool` 声明 + 执行器（校验 → 鉴权 → 确认 → 执行 → 合规）
- 写操作挂起确认，默认 10 分钟过期，只能本人确认
- 权限过滤：没权限的工具不出现在模型看到的列表里

**安全**

- 字段脱敏/屏蔽，支持嵌套结构与点号路径
- 模型通道（`model_payload`）与界面通道（`ui`）分离
- 上游调用 URL 打码、日志只记参数名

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
