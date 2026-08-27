"""Fully streaming ASR -> LLM -> TTS -> renderer orchestration."""
from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass, field

from ..clients import ASRClient, AudioChunk, LLMClient, RenderClient, TTSClient
from ..clients.common import ServiceError
from ..config import Settings, settings
from ..media.framing import FrameType, pcm_bytes_to_samples, samples_to_pts_us
from ..models.messages import (
    AsrFinal,
    AsrPartial,
    ErrorCode,
    ErrorMessage,
    LlmDelta,
    SpeakStart,
    SpeakStop,
    StateChanged,
)
from ..session import Session
from .fsm import State
from .segmenter import Segmenter

log = logging.getLogger(__name__)
_AUDIO_END = object()
_SEGMENT_END = object()


@dataclass
class _Runtime:
    audio_queue: asyncio.Queue[AudioChunk | object] = field(
        default_factory=lambda: asyncio.Queue(maxsize=500)
    )
    asr_task: asyncio.Task | None = None
    reply_task: asyncio.Task | None = None
    audio_samples: int = 0
    history_committed_generation: int = -1
    video_config_generation: int = -1
    awaiting_playback_generation: int = -1
    awaiting_playback_utterance_id: str | None = None


class PipelineOrchestrator:
    def __init__(
        self,
        asr: ASRClient,
        llm: LLMClient,
        tts: TTSClient,
        render: RenderClient,
        *,
        config: Settings = settings,
    ) -> None:
        self.asr = asr
        self.llm = llm
        self.tts = tts
        self.render = render
        self.config = config
        self._runtime: dict[str, _Runtime] = {}

    @classmethod
    def from_settings(cls, config: Settings = settings) -> PipelineOrchestrator:
        timeout = config.downstream_timeout_s
        return cls(
            ASRClient(config.asr_endpoint, timeout_s=timeout),
            LLMClient(
                config.llm_endpoint,
                config.llm_model,
                enable_thinking=config.llm_enable_thinking,
                reasoning_effort=config.llm_reasoning_effort,
                timeout_s=timeout,
            ),
            TTSClient(config.tts_endpoint, timeout_s=timeout),
            RenderClient(config.render_endpoint, timeout_s=timeout),
            config=config,
        )

    def _get_runtime(self, session: Session) -> _Runtime:
        return self._runtime.setdefault(session.id, _Runtime())

    async def start_audio(self, session: Session) -> None:
        runtime = self._get_runtime(session)
        if runtime.asr_task is None or runtime.asr_task.done():
            runtime.asr_task = session.spawn(self._run_asr(session, runtime), name="asr")

    async def push_audio(self, session: Session, pcm: bytes, pts_us: int) -> None:
        if not pcm:
            return
        runtime = self._get_runtime(session)
        await runtime.audio_queue.put(AudioChunk(pcm=pcm, pts_us=pts_us))

    async def submit_text(self, session: Session, text: str) -> None:
        text = text.strip()
        if not text:
            return
        runtime = self._get_runtime(session)
        if session.fsm.state in {State.THINKING, State.SPEAKING}:
            await self.interrupt(session, reason="new-input")

        session.append_history("user", text)
        await self._set_state(session, State.THINKING, reason="input.final")
        runtime.reply_task = session.spawn(self._run_reply(session, runtime), name="reply")

    async def interrupt(self, session: Session, *, reason: str) -> None:
        runtime = self._get_runtime(session)
        if session.media:
            session.media.clear()

        was_speaking = session.fsm.state is State.SPEAKING
        victim = session.interrupt.interrupt(reason=reason)
        runtime.awaiting_playback_generation = -1
        runtime.awaiting_playback_utterance_id = None
        current_task = asyncio.current_task()
        if (
            runtime.reply_task
            and runtime.reply_task is not current_task
            and not runtime.reply_task.done()
        ):
            runtime.reply_task.cancel()

        if victim and runtime.history_committed_generation != victim.generation:
            session.append_history("assistant", victim.history_text())
            runtime.history_committed_generation = victim.generation
        if victim and was_speaking:
            await session.send(SpeakStop(utteranceId=victim.id, reason="interrupted"))
        if session.fsm.state in {State.SPEAKING, State.THINKING}:
            await self._set_state(session, State.LISTENING, reason=f"interrupt:{reason}")

        if victim:
            session.spawn(
                self._abort_downstream(session.id, victim.id), name="abort-downstream"
            )

    async def playback_finished(self, session: Session, utterance_id: str) -> None:
        """Complete a normally produced utterance only after the browser drains audio."""
        runtime = self._get_runtime(session)
        generation = runtime.awaiting_playback_generation
        if runtime.awaiting_playback_utterance_id != utterance_id or generation < 0:
            return
        current = session.interrupt.current
        if current is None or current.id != utterance_id or current.generation != generation:
            return
        if runtime.history_committed_generation != generation:
            session.append_history("assistant", current.full_text)
            runtime.history_committed_generation = generation
        runtime.awaiting_playback_generation = -1
        runtime.awaiting_playback_utterance_id = None
        session.interrupt.complete(generation)
        if session.fsm.state is State.SPEAKING:
            await self._set_state(session, State.LISTENING, reason="playback.finished")

    async def close_session(self, session: Session) -> None:
        runtime = self._runtime.pop(session.id, None)
        if runtime is None:
            return
        for task in (runtime.asr_task, runtime.reply_task):
            if task and not task.done():
                task.cancel()
        tasks = [task for task in (runtime.asr_task, runtime.reply_task) if task]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self) -> None:
        await asyncio.gather(
            self.asr.close(), self.llm.close(), self.tts.close(), self.render.close()
        )

    async def _audio_source(self, runtime: _Runtime):
        while True:
            item = await runtime.audio_queue.get()
            if item is _AUDIO_END:
                return
            assert isinstance(item, AudioChunk)
            yield item

    async def _run_asr(self, session: Session, runtime: _Runtime) -> None:
        try:
            async for event in self.asr.stream(
                self._audio_source(runtime),
                session_id=session.id,
                sample_rate=self.config.mic_sample_rate,
            ):
                if event.type == "vad.start":
                    if session.fsm.state in {State.THINKING, State.SPEAKING}:
                        await self.interrupt(session, reason="barge-in")
                elif event.type == "partial":
                    await session.send(AsrPartial(text=event.text))
                elif event.type == "final" and event.text.strip():
                    await session.send(AsrFinal(text=event.text.strip()))
                    await self.submit_text(session, event.text)
        except asyncio.CancelledError:
            raise
        except ServiceError as exc:
            log.warning("会话 %s ASR 失败: %s", session.id, exc)
            await session.send(ErrorMessage(code=ErrorCode.ASR_TIMEOUT, msg="语音识别服务不可用"))
        except Exception:
            log.exception("会话 %s ASR 流异常", session.id)
            await session.send(ErrorMessage(code=ErrorCode.ASR_TIMEOUT, msg="语音识别流异常"))

    async def _run_reply(self, session: Session, runtime: _Runtime) -> None:
        utterance_id = f"u_{uuid.uuid4().hex[:12]}"
        utterance = session.interrupt.begin(utterance_id)
        generation = utterance.generation
        segments: asyncio.Queue[str | object] = asyncio.Queue(maxsize=8)
        consumer = asyncio.create_task(
            self._consume_segments(session, runtime, segments, utterance_id, generation),
            name=f"speech:{utterance_id}",
        )

        async def enqueue_segment(segment: str | object) -> None:
            if consumer.done():
                await consumer
            put_task = asyncio.create_task(segments.put(segment))
            done, _ = await asyncio.wait(
                {put_task, consumer}, return_when=asyncio.FIRST_COMPLETED
            )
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
            messages = [{"role": "system", "content": self.config.system_prompt}]
            messages.extend(
                {"role": turn.role, "content": turn.text}
                for turn in session.recent_history(self.config.history_turns)
            )
            remaining = self.config.max_reply_chars
            async for delta in self.llm.stream(
                messages,
                session_id=session.id,
                utterance_id=utterance_id,
                max_chars=self.config.max_reply_chars,
            ):
                if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                    return
                piece = delta[:remaining]
                if not piece:
                    break
                remaining -= len(piece)
                utterance.full_text += piece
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
                await self._set_state(session, State.LISTENING, reason="empty.reply")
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
                await self.interrupt(session, reason=f"{exc.service}.error")
            elif session.fsm.state is State.THINKING:
                await self._set_state(session, State.LISTENING, reason=f"{exc.service}.error")
                session.interrupt.complete(generation)
        except Exception:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
            log.exception("会话 %s 回复流水线异常", session.id)
            await session.send(ErrorMessage(code=ErrorCode.RENDER_BUSY, msg="回复流水线异常"))
            if session.fsm.state is State.SPEAKING:
                await self.interrupt(session, reason="pipeline.error")
            elif session.fsm.state is State.THINKING:
                await self._set_state(session, State.LISTENING, reason="pipeline.error")
                session.interrupt.complete(generation)

    async def _consume_segments(
        self,
        session: Session,
        runtime: _Runtime,
        segments: asyncio.Queue[str | object],
        utterance_id: str,
        generation: int,
    ) -> int | None:
        started = False
        audio_queue: asyncio.Queue[bytes | None] | None = None
        video_task: asyncio.Task[None] | None = None
        utterance_base_pts = 0
        utterance_start_samples = 0

        async def render_audio():
            assert audio_queue is not None
            while True:
                chunk = await audio_queue.get()
                if chunk is None:
                    return
                yield chunk

        async def forward_video() -> None:
            async for frame in self.render.stream(
                render_audio(),
                avatar_id=session.avatar_id,
                session_id=session.id,
                utterance_id=utterance_id,
                sample_rate=self.config.tts_sample_rate,
            ):
                if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                    return
                if frame.type is FrameType.VIDEO_CONFIG:
                    if runtime.video_config_generation != generation:
                        assert session.media is not None
                        await session.media.send_video_config(frame.payload)
                        runtime.video_config_generation = generation
                else:
                    assert session.media is not None
                    await session.media.send_video(
                        frame.payload,
                        utterance_base_pts + frame.pts_us,
                        key=frame.type is FrameType.VIDEO_KEY,
                    )

        async def cancel_video() -> None:
            if video_task is not None and not video_task.done():
                video_task.cancel()
                await asyncio.gather(video_task, return_exceptions=True)

        while True:
            try:
                item = await segments.get()
            except BaseException:
                await cancel_video()
                raise
            if item is _SEGMENT_END:
                if not started:
                    return None
                assert audio_queue is not None and video_task is not None
                await self._put_render_audio(audio_queue, None, video_task)
                await video_task
                if runtime.audio_samples == utterance_start_samples:
                    raise ServiceError("tts", "empty PCM stream", retryable=False)
                return samples_to_pts_us(runtime.audio_samples, self.config.tts_sample_rate)
            assert isinstance(item, str)
            if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                await cancel_video()
                return None
            if not started:
                if session.media is None or not session.media.is_open:
                    raise ServiceError("render", "media channel is not connected", retryable=False)
                if session.media is not None:
                    session.media.set_generation(generation)
                await self._set_state(session, State.SPEAKING, reason="tts.first-segment")
                await session.send(
                    SpeakStart(utteranceId=utterance_id, mediaGeneration=generation)
                )
                started = True
                utterance_base_pts = samples_to_pts_us(
                    runtime.audio_samples, self.config.tts_sample_rate
                )
                utterance_start_samples = runtime.audio_samples
                audio_queue = asyncio.Queue(maxsize=self.config.render_audio_queue_size)
                video_task = asyncio.create_task(
                    forward_video(), name=f"render:{utterance_id}"
                )
            assert audio_queue is not None and video_task is not None
            try:
                await self._synthesize_segment(
                    session,
                    runtime,
                    audio_queue,
                    video_task,
                    item,
                    utterance_id=utterance_id,
                    generation=generation,
                )
            except BaseException:
                await cancel_video()
                raise

    async def _synthesize_segment(
        self,
        session: Session,
        runtime: _Runtime,
        audio_queue: asyncio.Queue[bytes | None],
        video_task: asyncio.Task[None],
        text: str,
        *,
        utterance_id: str,
        generation: int,
    ) -> None:
        pending = bytearray()
        frame_bytes = (
            self.config.tts_sample_rate * self.config.audio_frame_ms // 1000 * 2
        )
        async for chunk in self.tts.stream(
            text,
            voice_id=session.voice_id,
            session_id=session.id,
            utterance_id=utterance_id,
            sample_rate=self.config.tts_sample_rate,
        ):
            if session.interrupt.is_stale(generation) or session.interrupt.interrupted:
                return
            pending.extend(chunk)
            while len(pending) >= frame_bytes:
                pcm = bytes(pending[:frame_bytes])
                del pending[:frame_bytes]
                await self._forward_pcm(session, runtime, audio_queue, video_task, pcm)
        if len(pending) % 2:
            raise ServiceError("tts", "odd-length s16le PCM stream", retryable=False)
        if pending:
            await self._forward_pcm(
                session, runtime, audio_queue, video_task, bytes(pending)
            )

    async def _forward_pcm(
        self,
        session: Session,
        runtime: _Runtime,
        audio_queue: asyncio.Queue[bytes | None],
        video_task: asyncio.Task[None],
        pcm: bytes,
    ) -> None:
        pts_us = samples_to_pts_us(runtime.audio_samples, self.config.tts_sample_rate)
        assert session.media is not None
        await session.media.send_audio(pcm, pts_us)
        await self._put_render_audio(audio_queue, pcm, video_task)
        runtime.audio_samples += pcm_bytes_to_samples(len(pcm))

    @staticmethod
    async def _put_render_audio(
        queue: asyncio.Queue[bytes | None],
        chunk: bytes | None,
        video_task: asyncio.Task[None],
    ) -> None:
        if video_task.done():
            await video_task
        put_task = asyncio.create_task(queue.put(chunk))
        done, _ = await asyncio.wait(
            {put_task, video_task}, return_when=asyncio.FIRST_COMPLETED
        )
        if video_task in done:
            put_task.cancel()
            await asyncio.gather(put_task, return_exceptions=True)
            await video_task
        await put_task

    async def _set_state(self, session: Session, target: State, *, reason: str) -> None:
        if session.fsm.state is target:
            return
        if session.fsm.can(target):
            session.fsm.to(target, reason=reason)
        else:
            session.fsm.force(target, reason=reason)
        pending = session.take_pending_state()
        if pending is not None:
            await session.send(StateChanged(value=pending))

    async def _abort_downstream(self, session_id: str, utterance_id: str) -> None:
        await asyncio.gather(
            self.llm.abort(session_id, utterance_id),
            self.tts.abort(session_id, utterance_id),
            self.render.abort(session_id, utterance_id),
            return_exceptions=True,
        )
