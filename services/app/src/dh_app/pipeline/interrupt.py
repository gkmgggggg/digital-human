"""打断（barge-in）控制器。

体验分水岭。要点：
- 打断信号走独立通道，绕过所有队列
  （见 docs/architecture/system-specification.md §6.2）
- 必须记录已播出内容的截断点，写回对话历史 —— 模型要知道自己被打断在哪
- 用代际号（generation）作废在途任务，避免旧任务的产物污染新一轮对话
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class Utterance:
    """一次数字人发言。"""

    id: str
    generation: int
    full_text: str = ""          # LLM 已生成的全部文本
    spoken_chars: int = 0        # 已实际播出的字数（由客户端播放进度回报）
    interrupted: bool = False

    @property
    def spoken_text(self) -> str:
        return self.full_text[: self.spoken_chars]

    def history_text(self) -> str:
        """写入对话历史的文本。

        被打断时只记录真正播出的部分，并标注中断 —— 若记录全文，
        模型会误以为用户听到了后半段，接下来的回复就会驴唇不对马嘴。
        """
        if not self.interrupted:
            return self.full_text
        spoken = self.spoken_text.rstrip()
        return f"{spoken}……（被用户打断）" if spoken else "（尚未出声即被打断）"


class InterruptController:
    """代际号管理 + 中断广播。"""

    def __init__(self) -> None:
        self._generation = 0
        self._event = asyncio.Event()
        self._current: Utterance | None = None
        self._subscribers: list[asyncio.Event] = []

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def current(self) -> Utterance | None:
        return self._current

    def begin(self, utterance_id: str) -> Utterance:
        """开启新一轮发言，代际号 +1，使此前所有在途任务自动失效。"""
        self._generation += 1
        self._event = asyncio.Event()
        self._current = Utterance(id=utterance_id, generation=self._generation)
        return self._current

    def is_stale(self, generation: int) -> bool:
        """在途任务自检：代际号落后即应丢弃自身产出。"""
        return generation != self._generation

    def interrupt(self, *, reason: str = "barge-in") -> Utterance | None:
        """触发打断。返回被中断的发言，供写入历史。"""
        victim = self._current
        if victim is None:
            return None
        victim.interrupted = True
        log.info("打断发言 %s，已播 %d 字（%s）", victim.id, victim.spoken_chars, reason)
        self._event.set()
        for ev in self._subscribers:
            ev.set()
        return victim

    def complete(self, generation: int) -> Utterance | None:
        """Mark the current utterance complete so later idle interrupts cannot mutate it."""
        if self._current is None or self._current.generation != generation:
            return None
        finished, self._current = self._current, None
        return finished

    def subscribe(self) -> asyncio.Event:
        """订阅中断信号。各流水线阶段据此提前退出。"""
        ev = asyncio.Event()
        self._subscribers.append(ev)
        return ev

    def unsubscribe(self, ev: asyncio.Event) -> None:
        if ev in self._subscribers:
            self._subscribers.remove(ev)

    @property
    def interrupted(self) -> bool:
        return self._event.is_set()

    async def wait(self) -> None:
        await self._event.wait()
