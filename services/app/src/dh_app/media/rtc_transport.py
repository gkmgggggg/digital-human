"""WebRTC DataChannel transport for browser PCM and encoded H.264 media."""
from __future__ import annotations

import asyncio
import logging
import struct
from contextlib import suppress
from dataclasses import dataclass

from aiortc import RTCPeerConnection
from aiortc.rtcdatachannel import RTCDataChannel

from .backpressure import BackpressurePolicy
from .framing import Frame, FrameType, decode
from .transport import Transport

log = logging.getLogger(__name__)
_GENERATION = struct.Struct(">I")


@dataclass(slots=True, frozen=True)
class _Outbound:
    frame: Frame
    generation: int


class WebRTCTransport(Transport):
    """Two-channel WebRTC transport.

    The audio channel is bidirectional and the video channel is downlink-only.
    Downlink messages prepend a generation so the browser can discard media
    already handed to SCTP before an interrupt.
    """

    def __init__(
        self,
        pc: RTCPeerConnection,
        *,
        audio_queue_size: int = 250,
        video_queue_size: int = 120,
        audio_buffer_bytes: int = 64 * 1024,
        video_buffer_bytes: int = 512 * 1024,
    ) -> None:
        self._pc = pc
        self._audio: RTCDataChannel | None = None
        self._video: RTCDataChannel | None = None
        self._audio_queue: asyncio.Queue[_Outbound | None] = asyncio.Queue(
            maxsize=audio_queue_size
        )
        self._video_queue: asyncio.Queue[_Outbound | None] = asyncio.Queue(
            maxsize=video_queue_size
        )
        self._inbound_queue: asyncio.Queue[bytes | None] = asyncio.Queue(maxsize=500)
        self._policy = BackpressurePolicy()
        self._buffer_limits = {"audio": audio_buffer_bytes, "video": video_buffer_bytes}
        self._buffer_low = {"audio": asyncio.Event(), "video": asyncio.Event()}
        self._buffer_low["audio"].set()
        self._buffer_low["video"].set()
        self._tasks: list[asyncio.Task] = []
        self._ready = asyncio.Event()
        self._closed = False
        self._inbound_handler = None
        self._generation = 0

        @pc.on("datachannel")
        def on_datachannel(channel: RTCDataChannel) -> None:
            self._register_channel(channel)

        @pc.on("connectionstatechange")
        async def on_connectionstatechange() -> None:
            if pc.connectionState in {"failed", "closed"}:
                await self.close()

    @property
    def is_open(self) -> bool:
        return (
            not self._closed
            and self._audio is not None
            and self._video is not None
            and self._audio.readyState == "open"
            and self._video.readyState == "open"
        )

    async def start(self) -> None:
        self._tasks = [
            asyncio.create_task(self._send_loop(self._audio_queue, "audio"), name="rtc-audio"),
            asyncio.create_task(self._send_loop(self._video_queue, "video"), name="rtc-video"),
            asyncio.create_task(self._inbound_loop(), name="rtc-inbound"),
        ]

    async def wait_ready(self, timeout: float) -> None:
        await asyncio.wait_for(self._ready.wait(), timeout=timeout)

    async def send(self, ftype: FrameType, pts_us: int, payload: bytes) -> None:
        if self._closed:
            return
        outbound = _Outbound(Frame(ftype, pts_us, payload), self._generation)
        queue = self._video_queue if ftype.is_video else self._audio_queue
        if queue is self._video_queue and self._policy.should_drop(ftype, queue.qsize()):
            return
        try:
            queue.put_nowait(outbound)
        except asyncio.QueueFull:
            if queue is self._video_queue and self._evict_video_delta():
                queue.put_nowait(outbound)
            elif ftype.is_droppable:
                log.debug("WebRTC video queue full; dropping delta frame")
            else:
                # Audio/config/key frames apply backpressure to the producer instead of
                # silently breaking speech or decoder recovery.
                await queue.put(outbound)

    def clear(self) -> None:
        self._generation += 1
        self._drain(self._audio_queue)
        self._drain(self._video_queue)

    def set_generation(self, generation: int) -> None:
        self._generation = generation

    def _register_channel(self, channel: RTCDataChannel) -> None:
        if channel.label == "audio":
            self._audio = channel

            @channel.on("message")
            def on_message(message: bytes | str) -> None:
                if not isinstance(message, bytes):
                    return
                try:
                    self._inbound_queue.put_nowait(message)
                except asyncio.QueueFull:
                    log.warning("WebRTC microphone queue full; dropping packet")
        elif channel.label == "video":
            self._video = channel
        else:
            log.warning("Ignoring unknown WebRTC data channel %s", channel.label)
            channel.close()
            return
        label = channel.label
        channel.bufferedAmountLowThreshold = self._buffer_limits[label] // 2

        @channel.on("bufferedamountlow")
        def on_buffered_amount_low() -> None:
            self._buffer_low[label].set()

        if self.is_open:
            self._ready.set()

    async def _inbound_loop(self) -> None:
        while True:
            data = await self._inbound_queue.get()
            if data is None:
                return
            try:
                frame = decode(data)
            except ValueError as exc:
                log.warning("Invalid WebRTC uplink frame: %s", exc)
                continue
            if frame.type is not FrameType.MIC_AUDIO:
                log.warning("Ignoring non-microphone WebRTC uplink frame: %s", frame.type.name)
                continue
            if self._inbound_handler is not None:
                await self._inbound_handler(frame.payload, frame.pts_us)

    async def _send_loop(self, queue: asyncio.Queue[_Outbound | None], label: str) -> None:
        try:
            while True:
                outbound = await queue.get()
                if outbound is None:
                    return
                frame = outbound.frame
                await self._ready.wait()
                channel = self._audio if label == "audio" else self._video
                if channel is None or channel.readyState != "open":
                    continue
                if not await self._wait_writable(channel, label, frame.type):
                    continue
                channel.send(_GENERATION.pack(outbound.generation) + frame.encode())
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - aiortc raises several runtime types
            log.info("WebRTC %s sender stopped: %s", label, exc)

    async def _wait_writable(
        self, channel: RTCDataChannel, label: str, ftype: FrameType
    ) -> bool:
        limit = self._buffer_limits[label]
        event = self._buffer_low[label]
        while channel.readyState == "open" and channel.bufferedAmount > limit:
            if ftype.is_droppable:
                return False
            event.clear()
            if channel.bufferedAmount <= channel.bufferedAmountLowThreshold:
                event.set()
                continue
            await event.wait()
        return channel.readyState == "open"

    def _evict_video_delta(self) -> bool:
        kept: list[_Outbound] = []
        evicted = False
        while not self._video_queue.empty():
            outbound = self._video_queue.get_nowait()
            if outbound is None:
                continue
            if not evicted and outbound.frame.type is FrameType.VIDEO_DELTA:
                evicted = True
                continue
            kept.append(outbound)
        for outbound in kept:
            self._video_queue.put_nowait(outbound)
        return evicted

    @staticmethod
    def _drain(queue: asyncio.Queue[_Outbound | None]) -> None:
        while not queue.empty():
            queue.get_nowait()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._ready.set()
        self._drain(self._audio_queue)
        self._drain(self._video_queue)
        with suppress(asyncio.QueueFull):
            self._inbound_queue.put_nowait(None)
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        for channel in (self._audio, self._video):
            if channel is not None:
                channel.close()
        if self._pc.connectionState != "closed":
            await self._pc.close()
