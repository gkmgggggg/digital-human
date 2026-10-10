"""Session-level coordination for the fully streaming conversation pipeline."""

from __future__ import annotations

import asyncio
import uuid

from ..clients import ASRClient, AudioChunk, LLMClient, RenderClient, RenderClientRouter, TTSClient
from ..config import Settings, settings
from ..models.messages import SpeakStop
from ..session import Session
from .fsm import State
from .input_pipeline import InputPipeline
from .render_relay import RenderRelay
from .reply_pipeline import ReplyPipeline
from .runtime import SessionRuntime
from .state import set_session_state
from .telemetry import EventMark, InputTiming, record_event


class PipelineOrchestrator:
    """Public app pipeline facade and owner of session component lifecycles."""

    def __init__(
        self,
        asr: ASRClient,
        llm: LLMClient,
        tts: TTSClient,
        render: RenderClient | RenderClientRouter,
        *,
        config: Settings = settings,
    ) -> None:
        self.asr = asr
        self.llm = llm
        self.tts = tts
        self.render = (
            render
            if isinstance(render, RenderClientRouter)
            else RenderClientRouter({"musetalk": render})
        )
        self.config = config
        self.input_pipeline = InputPipeline(asr, sample_rate=config.mic_sample_rate)
        self.render_relay = RenderRelay(self.render, config=config)
        self.reply_pipeline = ReplyPipeline(llm, tts, self.render_relay, config=config)
        self._runtime: dict[str, SessionRuntime] = {}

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
            RenderClientRouter(
                {
                    "musetalk": RenderClient(config.render_endpoint, timeout_s=timeout),
                    "flashhead": RenderClient(config.flashhead_render_endpoint, timeout_s=timeout),
                }
            ),
            config=config,
        )

    def _get_runtime(self, session: Session) -> SessionRuntime:
        return self._runtime.setdefault(session.id, SessionRuntime())

    async def start_audio(self, session: Session) -> None:
        runtime = self._get_runtime(session)
        if runtime.asr_task is None or runtime.asr_task.done():
            runtime.asr_task = session.spawn(
                self.input_pipeline.run(
                    session,
                    runtime,
                    on_final=self.submit_text,
                    on_barge_in=self._barge_in,
                ),
                name="asr",
            )

    async def start_session(self, session: Session) -> None:
        """Start microphone ingestion and the session-scoped continuous renderer."""
        runtime = self._get_runtime(session)
        await self.render_relay.start(session, runtime.render)
        await self.start_audio(session)

    async def push_audio(self, session: Session, pcm: bytes, pts_us: int) -> None:
        if not pcm:
            return
        runtime = self._get_runtime(session)
        await runtime.audio_queue.put(AudioChunk(pcm=pcm, pts_us=pts_us))

    async def submit_text(
        self, session: Session, text: str, input_timing: InputTiming | None = None
    ) -> None:
        received = EventMark.capture(session)
        text = text.strip()
        if not text:
            return
        runtime = self._get_runtime(session)
        if session.fsm.state in {State.THINKING, State.SPEAKING}:
            await self.interrupt(session, reason="new-input")

        utterance_id = f"u_{uuid.uuid4().hex[:12]}"
        session.append_history("user", text, utterance_id=utterance_id)
        if input_timing is not None:
            if input_timing.vad_end is not None:
                record_event(session, utterance_id, "vad_end", mark=input_timing.vad_end)
            record_event(session, utterance_id, "asr_final", mark=input_timing.final)
        else:
            record_event(session, utterance_id, "input_received", mark=received)
        record_event(
            session,
            utterance_id,
            "input_final",
            value="voice" if input_timing is not None else "text",
        )
        await set_session_state(session, State.THINKING, reason="input.final")
        runtime.reply_task = session.spawn(
            self.reply_pipeline.run(
                session,
                runtime,
                utterance_id=utterance_id,
                on_interrupt=self._interrupt_for_pipeline,
            ),
            name="reply",
        )

    async def welcome(self, session: Session, text: str) -> None:
        started = EventMark.capture(session)
        text = text.strip()
        if not text:
            return
        runtime = self._get_runtime(session)
        utterance_id = f"u_{uuid.uuid4().hex[:12]}"
        record_event(session, utterance_id, "welcome_started", mark=started)
        record_event(session, utterance_id, "input_final", value="welcome")
        await set_session_state(session, State.THINKING, reason="welcome")
        runtime.reply_task = session.spawn(
            self.reply_pipeline.run_precomposed(
                session,
                runtime,
                text,
                utterance_id=utterance_id,
                on_interrupt=self._interrupt_for_pipeline,
            ),
            name="welcome",
        )

    async def interrupt(self, session: Session, *, reason: str) -> None:
        runtime = self._get_runtime(session)
        was_speaking = session.fsm.state is State.SPEAKING
        victim = session.interrupt.interrupt(reason=reason)
        resume_generation = (victim.generation + 1) if victim else session.interrupt.generation

        await self.render_relay.pause_forwarding(session, runtime.render)
        render_interrupt_acknowledged = False
        if victim:
            render_interrupt_acknowledged = await self.render_relay.interrupt_speech(
                runtime.render, victim.id
            )

        runtime.clear_playback_wait()
        runtime.telemetry_events.clear()
        current_task = asyncio.current_task()
        if (
            runtime.reply_task
            and runtime.reply_task is not current_task
            and not runtime.reply_task.done()
        ):
            runtime.reply_task.cancel()

        if victim and runtime.history_committed_generation != victim.generation:
            session.append_history(
                "assistant",
                victim.history_text(),
                utterance_id=victim.id,
                interrupted=True,
            )
            runtime.history_committed_generation = victim.generation
            record_event(session, victim.id, "interrupted", value=reason)
        if victim and was_speaking:
            await session.send(SpeakStop(utteranceId=victim.id, reason="interrupted"))

        await self.render_relay.resume_forwarding(
            session,
            runtime.render,
            generation=resume_generation,
            announce=victim is not None,
        )
        if session.fsm.state in {State.SPEAKING, State.THINKING}:
            await set_session_state(session, State.LISTENING, reason=f"interrupt:{reason}")

        if victim:
            session.spawn(
                self._abort_downstream(
                    session.id,
                    victim.id,
                    abort_render=not render_interrupt_acknowledged,
                    render_backend=session.render_backend,
                ),
                name="abort-downstream",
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
            session.append_history("assistant", current.full_text, utterance_id=current.id)
            runtime.history_committed_generation = generation
        record_event(session, utterance_id, "playback_finished")
        runtime.telemetry_events.clear()
        runtime.render.clear_speech_timing()
        runtime.clear_playback_wait()
        session.interrupt.complete(generation)
        if session.fsm.state is State.SPEAKING:
            await set_session_state(session, State.LISTENING, reason="playback.finished")

    async def close_session(self, session: Session) -> None:
        runtime = self._runtime.pop(session.id, None)
        if runtime is None:
            return
        await self.render_relay.close(runtime.render)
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

    async def _barge_in(self, session: Session) -> None:
        await self.interrupt(session, reason="barge-in")

    async def _interrupt_for_pipeline(self, session: Session, reason: str) -> None:
        await self.interrupt(session, reason=reason)

    async def _abort_downstream(
        self,
        session_id: str,
        utterance_id: str,
        *,
        abort_render: bool,
        render_backend: str,
    ) -> None:
        requests = [
            self.llm.abort(session_id, utterance_id),
            self.tts.abort(session_id, utterance_id),
        ]
        if abort_render:
            requests.append(self.render.for_backend(render_backend).abort(session_id, utterance_id))
        await asyncio.gather(*requests, return_exceptions=True)
