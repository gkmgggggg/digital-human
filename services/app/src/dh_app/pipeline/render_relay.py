"""Continuous render-session lifecycle and browser media forwarding."""

from __future__ import annotations

import asyncio
import logging

from ..clients import RenderClientRouter, RenderFrame, RenderSessionStream, RenderSpeechEnded
from ..clients.common import ServiceError
from ..config import Settings
from ..media.framing import FrameType
from ..models.messages import ErrorCode, ErrorMessage, MediaStart, SpeakStart
from ..session import Session
from .runtime import RenderRuntime
from .telemetry import EventMark, record_event

log = logging.getLogger(__name__)


class RenderRelay:
    def __init__(self, clients: RenderClientRouter, *, config: Settings) -> None:
        self.clients = clients
        self.config = config

    async def start(self, session: Session, runtime: RenderRuntime) -> None:
        if runtime.stream is not None:
            return
        if session.media is None or not session.media.is_open:
            raise ServiceError("render", "media channel is not connected", retryable=False)
        client = self.clients.for_backend(session.render_backend)
        stream = await client.open_session(
            avatar_id=session.avatar_id,
            session_id=session.id,
            sample_rate=self.config.tts_sample_rate,
        )
        runtime.stream = stream
        runtime.error = None
        session.media.set_generation(0)
        runtime.task = session.spawn(self._forward(session, runtime, stream), name="render")
        await session.send(MediaStart(mediaGeneration=0))

    async def pause_forwarding(self, session: Session, runtime: RenderRuntime) -> None:
        async with runtime.forward_lock:
            runtime.epoch += 1
            runtime.clear_speech_timing()
            if session.media:
                session.media.clear()

    async def interrupt_speech(self, runtime: RenderRuntime, utterance_id: str) -> bool:
        if runtime.stream is None:
            return False
        try:
            await asyncio.wait_for(
                runtime.stream.interrupt(utterance_id),
                timeout=self.config.abort_timeout_s,
            )
            return True
        except Exception:
            log.debug("render 流内打断发送失败", exc_info=True)
            return False

    async def resume_forwarding(
        self,
        session: Session,
        runtime: RenderRuntime,
        *,
        generation: int,
        announce: bool,
    ) -> None:
        async with runtime.forward_lock:
            runtime.epoch += 1
            if session.media:
                session.media.set_generation(generation)
            if announce:
                await session.send(MediaStart(mediaGeneration=generation))

    async def begin_speech(
        self,
        session: Session,
        runtime: RenderRuntime,
        *,
        utterance_id: str,
        generation: int,
    ) -> None:
        stream = self._ready_stream(runtime)
        if session.media is None or not session.media.is_open:
            raise ServiceError("render", "media channel is not connected", retryable=False)
        async with runtime.forward_lock:
            runtime.clear_speech_timing()
            runtime.speech_utterance_id = utterance_id
            runtime.speech_generation = generation
            session.media.set_generation(generation)
            await session.send(SpeakStart(utteranceId=utterance_id, mediaGeneration=generation))
            await stream.start_speech(utterance_id)

    def prepare_speech_end(self, runtime: RenderRuntime, utterance_id: str) -> asyncio.Future[int]:
        self._ready_stream(runtime)
        future = asyncio.get_running_loop().create_future()
        runtime.ends[utterance_id] = future
        return future

    async def finish_speech(
        self,
        runtime: RenderRuntime,
        utterance_id: str,
        future: asyncio.Future[int],
    ) -> int:
        stream = self._ready_stream(runtime)
        await stream.end_speech(utterance_id)
        try:
            return await asyncio.wait_for(future, timeout=self.config.downstream_timeout_s)
        finally:
            runtime.ends.pop(utterance_id, None)

    def discard_speech_end(self, runtime: RenderRuntime, utterance_id: str) -> None:
        runtime.ends.pop(utterance_id, None)

    async def send_audio(self, runtime: RenderRuntime, pcm: bytes) -> None:
        await self._ready_stream(runtime).send_audio(pcm)

    async def close(self, runtime: RenderRuntime) -> None:
        runtime.closing = True
        runtime.clear_speech_timing()
        if runtime.stream is not None:
            await runtime.stream.close()
            runtime.stream = None
        if runtime.task and not runtime.task.done():
            runtime.task.cancel()
        if runtime.task:
            await asyncio.gather(runtime.task, return_exceptions=True)

    async def _forward(
        self,
        session: Session,
        runtime: RenderRuntime,
        stream: RenderSessionStream,
    ) -> None:
        try:
            async for event in stream.events():
                if isinstance(event, RenderSpeechEnded):
                    future = runtime.ends.pop(event.utterance_id, None)
                    if future is not None and not future.done():
                        future.set_result(event.final_pts_us)
                    if runtime.speech_utterance_id == event.utterance_id:
                        runtime.clear_speech_timing()
                    continue
                assert isinstance(event, RenderFrame)
                needs_mark = runtime.speech_utterance_id is not None and (
                    (event.type is FrameType.AUDIO and not runtime.first_audio_recorded)
                    or (
                        event.type in {FrameType.VIDEO_KEY, FrameType.VIDEO_DELTA}
                        and not runtime.first_video_recorded
                        and event.pts_us == runtime.speech_audio_pts
                    )
                )
                mark = EventMark.capture(session) if needs_mark else None
                event_epoch = runtime.epoch
                if session.media is None or not session.media.is_open:
                    continue
                async with runtime.forward_lock:
                    if event_epoch != runtime.epoch or event_epoch % 2:
                        continue
                    self._record_media(session, runtime, event, mark)
                    if event.type is FrameType.AUDIO:
                        await session.media.send_audio(event.payload, event.pts_us)
                    elif event.type is FrameType.VIDEO_CONFIG:
                        await session.media.send_video_config(event.payload)
                    elif event.type in {FrameType.VIDEO_KEY, FrameType.VIDEO_DELTA}:
                        await session.media.send_video(
                            event.payload,
                            event.pts_us,
                            key=event.type is FrameType.VIDEO_KEY,
                        )
            # 迭代自然结束 = 渲染服务单方面关闭了连接。即便对端用 1000 正常关闭，
            # 对本会话也是故障：媒体已经停了，必须显式失败而不是静默留下黑屏。
            await self._fail(session, runtime, ServiceError("render", "渲染流已被下游关闭"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - propagate stream failure to speech waiters
            await self._fail(session, runtime, exc)

    async def _fail(self, session: Session, runtime: RenderRuntime, exc: BaseException) -> None:
        if runtime.closing or runtime.error is not None:
            return
        runtime.error = exc
        runtime.clear_speech_timing()
        for future in runtime.ends.values():
            if not future.done():
                future.set_exception(exc)
        runtime.ends.clear()
        log.warning("会话 %s 持续 render 流异常: %s", session.id, exc)
        try:
            await session.send(
                ErrorMessage(code=ErrorCode.RENDER_BUSY, msg="数字人渲染中断，请重新开始会话")
            )
        except Exception:  # 控制通道可能已经断开
            log.debug("会话 %s 渲染故障通知发送失败", session.id, exc_info=True)

    @staticmethod
    def _record_media(
        session: Session, runtime: RenderRuntime, frame: RenderFrame, mark: EventMark | None
    ) -> None:
        current = session.interrupt.current
        if (
            current is None
            or current.interrupted
            or current.id != runtime.speech_utterance_id
            or current.generation != runtime.speech_generation
        ):
            return
        if frame.type is FrameType.AUDIO and frame.payload:
            if not runtime.first_video_recorded:
                runtime.speech_audio_pts = frame.pts_us
            if not runtime.first_audio_recorded:
                runtime.first_audio_recorded = True
                record_event(session, current.id, "render_first_audio", mark=mark)
        elif (
            frame.type in {FrameType.VIDEO_KEY, FrameType.VIDEO_DELTA}
            and frame.payload
            and frame.pts_us == runtime.speech_audio_pts
            and not runtime.first_video_recorded
        ):
            runtime.first_video_recorded = True
            record_event(session, current.id, "render_first_video", mark=mark)

    @staticmethod
    def _ready_stream(runtime: RenderRuntime) -> RenderSessionStream:
        if runtime.stream is None:
            raise ServiceError("render", "continuous render stream is not ready")
        if runtime.error is not None:
            raise runtime.error
        return runtime.stream
