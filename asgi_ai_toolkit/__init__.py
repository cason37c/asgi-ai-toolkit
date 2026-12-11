"""asgi_ai_toolkit —— 给任意 Python 服务加一个 AI 助手（FastAPI / Litestar）。"""

__version__ = "0.1.0"

from .core import (  # noqa: F401
    Executor,
    ToolContext,
    ToolResult,
    ToolSpec,
    collector,
    configure,
    executor,
    tool,
)
