"""WebSocket 媒体传输实现（M1）。"""
from __future__ import annotations

import asyncio
import logging

from fastapi import WebSocket

from .backpressure import BackpressurePolicy
from .framing import Frame, FrameType, decode
from .transport import Transport

log = logging.getLogger(__name__)


class WebSocketTransport(Transport):
    def __init__(self, ws: WebSocket, *, queue_size: int = 120) -> None:
        self._ws = ws
        self._queue: asyncio.Queue[Frame | None] = asyncio.Queue(maxsize=queue_size)
        self._policy = BackpressurePolicy()
        self._sender: asyncio.Task | None = None
        self._open = True
        self._inbound_handler = None

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def stats(self):
        return self._policy.stats

    async def start(self) -> None:
        self._sender = asyncio.create_task(self._send_loop(), name="ws-media-sender")

    async def send(self, ftype: FrameType, pts_us: int, payload: bytes) -> None:
        if not self._open:
            return
        if self._policy.should_drop(ftype, self._queue.qsize()):
            return
        try:
            self._queue.put_nowait(Frame(ftype, pts_us, payload))
        except asyncio.QueueFull:
            # 队列打满仍要保住音频与关键帧：挤掉队列中最老的可丢弃帧
            if not self._evict_droppable():
                log.warning("媒体队列已满且无可丢弃帧，丢弃 %s", ftype.name)
                return
            self._queue.put_nowait(Frame(ftype, pts_us, payload))

    def _evict_droppable(self) -> bool:
        """从队列中移除最早的一个可丢弃帧。"""
        kept: list[Frame] = []
        evicted = False
        while not self._queue.empty():
            f = self._queue.get_nowait()
            if f is None:
                continue
            if not evicted and f.type.is_droppable:
                evicted = True
                continue
            kept.append(f)
        for f in kept:
            self._queue.put_nowait(f)
        return evicted

    def clear(self) -> None:
        """打断时清空待发媒体。必须同步执行，不能 await。"""
        dropped = 0
        while not self._queue.empty():
            if self._queue.get_nowait() is not None:
                dropped += 1
        if dropped:
            log.info("打断清空媒体队列，丢弃 %d 帧", dropped)

    async def _send_loop(self) -> None:
        try:
            while True:
                frame = await self._queue.get()
                if frame is None:
                    break
                await self._ws.send_bytes(frame.encode())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - WebSocket backends raise several runtime types
            log.info("媒体发送循环结束: %s", exc)
        finally:
            self._open = False

    async def handle_inbound(self, data: bytes) -> None:
        """处理上行二进制帧。"""
        try:
            frame = decode(data)
        except ValueError as exc:
            log.warning("上行帧解析失败: %s", exc)
            return
        if frame.type is not FrameType.MIC_AUDIO:
            log.warning("上行收到非麦克风帧: %s", frame.type.name)
            return
        if self._inbound_handler:
            await self._inbound_handler(frame.payload, frame.pts_us)

    async def close(self) -> None:
        self._open = False
        if self._sender:
            await self._queue.put(None)
            try:
                await asyncio.wait_for(self._sender, timeout=2)
            except (TimeoutError, asyncio.CancelledError):
                self._sender.cancel()
