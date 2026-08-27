"""浏览器媒体传输抽象。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable

from .framing import FrameType

InboundAudioHandler = Callable[[bytes, int], Awaitable[None]]  # (pcm, pts_us)


class Transport(ABC):
    """下行媒体发送 + 上行音频接收。"""

    @abstractmethod
    async def send(self, ftype: FrameType, pts_us: int, payload: bytes) -> None: ...

    @abstractmethod
    async def close(self) -> None: ...

    @property
    @abstractmethod
    def is_open(self) -> bool: ...

    @abstractmethod
    def clear(self) -> None: ...

    def set_generation(self, generation: int) -> None:
        """Set the generation attached to subsequent downlink media."""
        self._generation = generation

    def on_inbound_audio(self, handler: InboundAudioHandler) -> None:
        self._inbound_handler = handler

    async def send_audio(self, pcm: bytes, pts_us: int) -> None:
        await self.send(FrameType.AUDIO, pts_us, pcm)

    async def send_video(self, nal: bytes, pts_us: int, *, key: bool) -> None:
        await self.send(FrameType.VIDEO_KEY if key else FrameType.VIDEO_DELTA, pts_us, nal)

    async def send_video_config(self, sps_pps: bytes) -> None:
        await self.send(FrameType.VIDEO_CONFIG, 0, sps_pps)
