"""会话对象与注册表。

全系统唯一的有状态之处（见 docs/backend/index.md）。推理服务必须保持无状态、可随时重启。
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field

from fastapi import WebSocket
from pydantic import BaseModel

from .admin.service import recorder
from .media.transport import Transport
from .pipeline.fsm import SessionFSM, State
from .pipeline.interrupt import InterruptController

log = logging.getLogger(__name__)


@dataclass
class Turn:
    role: str  # "user" | "assistant"
    text: str


@dataclass
class Session:
    id: str
    control: WebSocket
    avatar_id: str = "default"
    render_backend: str = "musetalk"
    voice_id: str = "voice_default"
    kb_id: str = "kb_default"
    created_at: float = field(default_factory=time.monotonic)
    persona_version: int | None = None
    system_prompt: str = ""
    welcome_message: str = ""

    fsm: SessionFSM = field(init=False)
    interrupt: InterruptController = field(default_factory=InterruptController)
    media: Transport | None = None
    history: list[Turn] = field(default_factory=list)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _tasks: set[asyncio.Task] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.fsm = SessionFSM(on_change=self._on_state_change)
        self._pending_state: State | None = None

    def _on_state_change(self, _prev: State, nxt: State) -> None:
        # FSM 回调是同步的，这里只记录，由调用方负责推送
        self._pending_state = nxt
        recorder.emit("session.state", session_id=self.id, state=nxt.value)

    def take_pending_state(self) -> State | None:
        s, self._pending_state = self._pending_state, None
        return s

    async def send(self, msg: BaseModel) -> None:
        """向控制通道推送消息。控制通道与媒体通道分离，不会被媒体流阻塞。"""
        try:
            await self.control.send_text(msg.model_dump_json(exclude_none=True))
            if getattr(msg, "type", None) == "error":
                recorder.emit(
                    "event",
                    session_id=self.id,
                    utterance_id=self.interrupt.current.id if self.interrupt.current else None,
                    event="error",
                    value=f"{getattr(msg, 'code', '')}: {getattr(msg, 'msg', '')}",
                )
        except Exception as exc:  # noqa: BLE001 - a dead control socket must not break cleanup
            log.debug("会话 %s 控制通道发送失败: %s", self.id, exc)

    def append_history(
        self,
        role: str,
        text: str,
        *,
        utterance_id: str | None = None,
        interrupted: bool = False,
    ) -> None:
        if text:
            self.history.append(Turn(role, text))
            recorder.emit(
                "turn",
                session_id=self.id,
                utterance_id=utterance_id,
                role=role,
                text=text,
                interrupted=interrupted,
            )

    def recent_history(self, turns: int) -> list[Turn]:
        return self.history[-turns * 2 :] if turns > 0 else []

    def spawn(self, coro, *, name: str) -> asyncio.Task:
        """Start session-owned work which is always cancelled during cleanup."""
        task = asyncio.create_task(coro, name=f"{name}:{self.id}")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def close(self) -> None:
        current = asyncio.current_task()
        tasks = [task for task in self._tasks if task is not current and not task.done()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.media:
            await self.media.close()


class SessionRegistry:
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def create(self, control: WebSocket) -> Session:
        sid = f"s_{uuid.uuid4().hex[:12]}"
        s = Session(id=sid, control=control)
        self._sessions[sid] = s
        recorder.emit("session.created", session_id=sid)
        log.info("会话创建 %s（当前 %d 个）", sid, len(self._sessions))
        return s

    def get(self, sid: str) -> Session | None:
        return self._sessions.get(sid)

    async def drop(self, sid: str) -> None:
        s = self._sessions.pop(sid, None)
        if s:
            await s.close()
            log.info("会话结束 %s（剩余 %d 个）", sid, len(self._sessions))

    def __len__(self) -> int:
        return len(self._sessions)

    @property
    def all(self) -> list[Session]:
        return list(self._sessions.values())


registry = SessionRegistry()
