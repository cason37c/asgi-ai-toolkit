"""写操作确认：挂起 → 人确认 → 执行。存储可插拔。"""
from __future__ import annotations

import time
import uuid
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Protocol

from .logging import emit


@dataclass
class PendingAction:
    id: str
    tool: str
    args: dict[str, Any]
    user_id: str = ""
    surface: str = "app"
    trace_id: str = ""
    title: str = ""
    status: str = "pending"
    created_at: float = field(default_factory=time.time)
    expires_at: float = 0.0
    result: dict[str, Any] | None = None
    baseline: Any = None

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_at) and time.time() >= self.expires_at

    @property
    def effective_status(self) -> str:
        if self.status == "pending" and self.is_expired:
            return "expired"
        return self.status

    def as_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.id,
            "tool": self.tool,
            "title": self.title,
            "args": deepcopy(self.args),
            "status": self.effective_status,
            "expires_at": self.expires_at,
        }


class ActionStore(Protocol):
    async def create(self, action: PendingAction) -> PendingAction: ...

    async def get(self, action_id: str) -> PendingAction | None: ...

    async def transition(self, action_id: str, *, expected_status: str, status: str) -> bool:
        """原子地比较 effective_status（含过期判断）并更新，只有实际更新才返回 True。"""
        ...


class MemoryActionStore:
    """单机实现：进程内字典 + TTL。"""

    def __init__(self, ttl_seconds: int = 600) -> None:
        self.ttl = ttl_seconds
        self._items: dict[str, PendingAction] = {}

    async def create(self, action: PendingAction) -> PendingAction:
        action.id = action.id or uuid.uuid4().hex
        if action.id in self._items:
            raise ValueError("动作 ID 已存在")
        action.expires_at = action.expires_at or (time.time() + self.ttl)
        self._items[action.id] = action
        emit(
            "action.pending",
            action_id=action.id,
            tool=action.tool,
            expires_at=action.expires_at,
            args_keys=sorted(action.args),
        )
        return action

    async def get(self, action_id: str) -> PendingAction | None:
        return self._items.get(action_id)

    async def transition(self, action_id: str, *, expected_status: str, status: str) -> bool:
        action = self._items.get(action_id)
        if action is None or action.effective_status != expected_status:
            return False
        action.status = status
        return True

    async def decide(self, action_id: str, ok: bool) -> PendingAction | None:
        """兼容旧版直接调用存储的用法。执行器使用 transition。"""
        status = "confirmed" if ok else "rejected"
        if await self.transition(action_id, expected_status="pending", status=status):
            emit("action.decided", action_id=action_id, tool=self._items[action_id].tool, ok=ok)
        return self._items.get(action_id)

    def clear(self) -> None:
        self._items.clear()
