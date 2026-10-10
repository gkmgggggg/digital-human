"""Streaming LLM segmentation, TTS synthesis, and render speech production."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

from ..clients import LLMClient, TTSClient
from ..clients.common import ServiceError
from ..config import Settings
from ..models.messages import AssistantText, ErrorCode, ErrorMessage, LlmDelta, SpeakStop
from ..session import Session
from .fsm import State
from .render_relay import RenderRelay
from .runtime import SessionRuntime
from .segmenter import Segmenter
from .state import set_session_state
from .telemetry import record_event

log = logging.getLogger(__name__)
_SEGMENT_END = object()


class ReplyPipeline:
    def __init__(
        self,
        llm: LLMClient,
        tts: TTSClient,
        render: RenderRelay,
        *,
        config: Settings,
    ) -> None:
        self.llm = llm
        self.tts = tts
        self.render = render
        self.config = config

    async def run(
        self,
        session: Session,
        runtime: SessionRuntime,
        *,
        utterance_id: str | None = None,
        on_interrupt: Callable[[Session, str], Awaitable[None]],
    ) -> None:
        utterance_id = utterance_id or f"u_{uuid.uuid4().hex[:12]}"
        utterance = session.interrupt.begin(utterance_id)
        generation = utterance.generation
        runtime.telemetry_events.clear()
        segments: asyncio.Queue[str | object] = asyncio.Queue(maxsize=8)
        consumer = asyncio.create_task(
            self._consume_segments(session, runtime, segments, utterance_id, generation),
            name=f"speech:{utterance_id}",
        )

        async def enqueue_segment(segment: str | object) -> None:
            if isinstance(segment, str):
                self._record_once(session, runtime, utterance_id, "first_segment_ready")
            if consumer.done():
                await consumer
            put_task = asyncio.create_task(segments.put(segment))
            done, _ = await asyncio.wait({put_task, consumer}, return_when=asyncio.FIRST_COMPLETED)
            if consumer in done:
                put_task.cancel()
                await asyncio.gather(put_task, return_exceptions=True)
                await consumer
            await put_task

        try:
            segmenter = Segmenter(
                first_min_chars=self.config.seg_first_min_chars,
                comma_min_chars=self.config.seg_comma_min_chars,
                force_max_chars=self.config.seg_force_max_chars,
            )
            messages = [
                {"role": "system", "content": session.system_prompt or self.config.system_prompt}
            ]
            messages.extend(
                {"role": turn.role, "content": turn.text}
                for turn in session.recent_history(self.config.history_turns)
            )
            # 长度主要靠提示词软约束，remaining 只是防止模型跑飞的兜底。
            hard_limit = self.config.reply_hard_limit
            remaining = hard_limit
            first_delta = True
            self._record_once(session, runtime, utterance_id, "llm_request_started")
            async for delta in self.llm.stream(
                messages,
                session_id=session.id,
                utterance_id=utterance_id,
                max_chars=self.config.max_reply_chars,
                hard_limit_chars=hard_limit,
            ):
                if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                    return
                piece = delta[:remaining]
                if not piece:
                    break
                remaining -= len(piece)
                utterance.full_text += piece
                if first_delta:
                    self._record_once(session, runtime, utterance_id, "llm_first_delta")
                    first_delta = False
                await session.send(LlmDelta(text=piece))
                for segment in segmenter.feed(piece):
                    await enqueue_segment(segment)
                if remaining == 0:
                    break
            for segment in segmenter.flush():
                await enqueue_segment(segment)
            await enqueue_segment(_SEGMENT_END)
            final_pts_us = await consumer

            if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                return
            if session.fsm.state is State.SPEAKING:
                assert final_pts_us is not None
                runtime.awaiting_playback_generation = generation
                runtime.awaiting_playback_utterance_id = utterance_id
                await session.send(
                    SpeakStop(
                        utteranceId=utterance_id,
                        reason="finished",
                        finalPtsUs=final_pts_us,
                    )
                )
            elif session.fsm.state is State.THINKING:
                await set_session_state(session, State.LISTENING, reason="empty.reply")
                record_event(session, utterance_id, "reply_empty")
                runtime.telemetry_events.clear()
                session.interrupt.complete(generation)
        except asyncio.CancelledError:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            raise
        except ServiceError as exc:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            log.warning("会话 %s 下游失败: %s", session.id, exc)
            code = ErrorCode.LLM_TIMEOUT if exc.service == "llm" else ErrorCode.RENDER_BUSY
            await session.send(ErrorMessage(code=code, msg=f"{exc.service} 服务暂不可用"))
            if session.fsm.state is State.SPEAKING:
                await on_interrupt(session, f"{exc.service}.error")
            elif session.fsm.state is State.THINKING:
                await set_session_state(session, State.LISTENING, reason=f"{exc.service}.error")
                session.interrupt.complete(generation)
        except Exception:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            log.exception("会话 %s 回复流水线异常", session.id)
            await session.send(ErrorMessage(code=ErrorCode.RENDER_BUSY, msg="回复流水线异常"))
            if session.fsm.state is State.SPEAKING:
                await on_interrupt(session, "pipeline.error")
            elif session.fsm.state is State.THINKING:
                await set_session_state(session, State.LISTENING, reason="pipeline.error")
                session.interrupt.complete(generation)

        finally:
            runtime.clear_reply_timing(utterance_id)

    async def run_precomposed(
        self,
        session: Session,
        runtime: SessionRuntime,
        text: str,
        *,
        utterance_id: str,
        on_interrupt: Callable[[Session, str], Awaitable[None]],
    ) -> None:
        utterance = session.interrupt.begin(utterance_id)
        utterance.full_text = text
        generation = utterance.generation
        runtime.telemetry_events.clear()
        segments: asyncio.Queue[str | object] = asyncio.Queue(maxsize=8)
        consumer = asyncio.create_task(
            self._consume_segments(session, runtime, segments, utterance_id, generation),
            name=f"welcome-speech:{utterance_id}",
        )
        try:
            await session.send(AssistantText(text=text))
            segmenter = Segmenter(
                first_min_chars=self.config.seg_first_min_chars,
                comma_min_chars=self.config.seg_comma_min_chars,
                force_max_chars=self.config.seg_force_max_chars,
            )
            for segment in [*segmenter.feed(text), *segmenter.flush()]:
                self._record_once(session, runtime, utterance_id, "first_segment_ready")
                await segments.put(segment)
            await segments.put(_SEGMENT_END)
            final_pts_us = await consumer
            if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                return
            if final_pts_us is not None:
                runtime.awaiting_playback_generation = generation
                runtime.awaiting_playback_utterance_id = utterance_id
                await session.send(
                    SpeakStop(utteranceId=utterance_id, reason="finished", finalPtsUs=final_pts_us)
                )
        except asyncio.CancelledError:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            raise
        except Exception:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            log.exception("会话 %s 欢迎语流水线异常", session.id)
            await session.send(ErrorMessage(code=ErrorCode.RENDER_BUSY, msg="欢迎语播放失败"))
            await on_interrupt(session, "welcome.error")

        finally:
            runtime.clear_reply_timing(utterance_id)

    async def _consume_segments(
        self,
        session: Session,
        runtime: SessionRuntime,
        segments: asyncio.Queue[str | object],
        utterance_id: str,
        generation: int,
    ) -> int | None:
        started = False
        render_end = self.render.prepare_speech_end(runtime.render, utterance_id)

        while True:
            try:
                item = await segments.get()
            except BaseException:
                self.render.discard_speech_end(runtime.render, utterance_id)
                raise
            if item is _SEGMENT_END:
                if not started:
                    self.render.discard_speech_end(runtime.render, utterance_id)
                    return None
                return await self.render.finish_speech(runtime.render, utterance_id, render_end)
            assert isinstance(item, str)
            if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                self.render.discard_speech_end(runtime.render, utterance_id)
                return None
            if not started:
                await set_session_state(session, State.SPEAKING, reason="tts.first-segment")
                self._record_once(session, runtime, utterance_id, "speaking_started")
                await self.render.begin_speech(
                    session,
                    runtime.render,
                    utterance_id=utterance_id,
                    generation=generation,
                )
                started = True
            try:
                await self._synthesize_segment(
                    session,
                    runtime,
                    item,
                    utterance_id=utterance_id,
                    generation=generation,
                )
            except BaseException:
                self.render.discard_speech_end(runtime.render, utterance_id)
                raise

    async def _synthesize_segment(
        self,
        session: Session,
        runtime: SessionRuntime,
        text: str,
        *,
        utterance_id: str,
        generation: int,
    ) -> None:
        pending = bytearray()
        first_pcm = True
        frame_bytes = self.config.tts_sample_rate * self.config.audio_frame_ms // 1000 * 2
        self._record_once(session, runtime, utterance_id, "tts_request_started")
        async for chunk in self.tts.stream(
            text,
            voice_id=session.voice_id,
            session_id=session.id,
            utterance_id=utterance_id,
            sample_rate=self.config.tts_sample_rate,
        ):
            if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                return
            if not chunk:
                continue
            if first_pcm:
                self._record_once(session, runtime, utterance_id, "tts_first_pcm")
                first_pcm = False
            pending.extend(chunk)
            while len(pending) >= frame_bytes:
                pcm = bytes(pending[:frame_bytes])
                del pending[:frame_bytes]
                await self.render.send_audio(runtime.render, pcm)
        if len(pending) % 2:
            raise ServiceError("tts", "odd-length s16le PCM stream", retryable=False)
        if pending:
            await self.render.send_audio(runtime.render, bytes(pending))

    @staticmethod
    def _record_once(
        session: Session,
        runtime: SessionRuntime,
        utterance_id: str,
        event: str,
    ) -> None:
        current = session.interrupt.current
        if current is None or current.id != utterance_id or current.interrupted:
            return
        key = (utterance_id, event)
        if key in runtime.telemetry_events:
            return
        runtime.telemetry_events.add(key)
        record_event(session, utterance_id, event)
