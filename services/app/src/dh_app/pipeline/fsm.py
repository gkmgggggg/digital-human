"""会话状态机。

状态转换见 plans/technical-roadmap.md §5.3。状态是前端 UI 的唯一依据，
每次变更都必须推送到控制通道，否则界面会与实际不符。
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from enum import StrEnum

log = logging.getLogger(__name__)


class State(StrEnum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"


# 合法转换。刻意不允许 IDLE→SPEAKING：任何发声都必须经过 THINKING，
# 否则说明流水线被绕过了，是 bug 而非正常路径。
_ALLOWED: dict[State, frozenset[State]] = {
    State.IDLE: frozenset({State.LISTENING}),
    State.LISTENING: frozenset({State.THINKING, State.IDLE}),
    State.THINKING: frozenset({State.SPEAKING, State.IDLE, State.LISTENING}),
    State.SPEAKING: frozenset({State.LISTENING, State.IDLE}),
}


class IllegalTransition(RuntimeError):
    pass


class SessionFSM:
    def __init__(self, on_change: Callable[[State, State], None] | None = None) -> None:
        self._state = State.IDLE
        self._on_change = on_change

    @property
    def state(self) -> State:
        return self._state

    def can(self, target: State) -> bool:
        return target in _ALLOWED[self._state]

    def to(self, target: State, *, reason: str = "") -> None:
        if target is self._state:
            return
        if not self.can(target):
            raise IllegalTransition(f"非法转换 {self._state} -> {target} ({reason or 'n/a'})")
        prev, self._state = self._state, target
        log.debug("状态 %s -> %s (%s)", prev, target, reason)
        if self._on_change:
            self._on_change(prev, target)

    def force(self, target: State, *, reason: str = "") -> None:
        """绕过校验强制切换。仅用于错误兜底与会话回收。"""
        if target is self._state:
            return
        prev, self._state = self._state, target
        log.warning("强制状态切换 %s -> %s (%s)", prev, target, reason)
        if self._on_change:
            self._on_change(prev, target)
