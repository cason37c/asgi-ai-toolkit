"""写操作确认前的记录基线校验结果。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class ActionRecheck:
    """确认时重新校验目标记录的结果。

    工具可以从 ``snapshot`` 返回一个可 JSON 序列化的基线；确认时
    ``recheck`` 返回此对象。``changed=True`` 时不会执行原动作，
    而是由框架生成新的待确认动作，让用户按最新记录再次确认。
    """

    changed: bool = False
    can_rebase: bool = True
    baseline: Any = None
    args: dict[str, Any] | None = None
    message: str = ""
