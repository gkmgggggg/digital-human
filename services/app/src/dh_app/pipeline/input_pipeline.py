"""Streaming microphone ingestion and ASR event handling."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable

from ..clients import ASRClient, AudioChunk
from ..clients.common import ServiceError
from ..models.messages import AsrFinal, AsrPartial, ErrorCode, ErrorMessage
from ..session import Session
from .fsm import State
from .runtime import SessionRuntime

log = logging.getLogger(__name__)


class InputPipeline:
    def __init__(self, asr: ASRClient, *, sample_rate: int) -> None:
        self.asr = asr
        self.sample_rate = sample_rate

    async def run(
        self,
        session: Session,
        runtime: SessionRuntime,
        *,
        on_final: Callable[[Session, str], Awaitable[None]],
        on_barge_in: Callable[[Session], Awaitable[None]],
    ) -> None:
        try:
            async for event in self.asr.stream(
                self._audio_source(runtime),
                session_id=session.id,
                sample_rate=self.sample_rate,
            ):
                if event.type == "vad.start":
                    if session.fsm.state in {State.THINKING, State.SPEAKING}:
                        await on_barge_in(session)
                elif event.type == "partial":
                    await session.send(AsrPartial(text=event.text))
                elif event.type == "final" and event.text.strip():
                    text = event.text.strip()
                    await session.send(AsrFinal(text=text))
                    await on_final(session, text)
        except asyncio.CancelledError:
            raise
        except ServiceError as exc:
            log.warning("会话 %s ASR 失败: %s", session.id, exc)
            await session.send(ErrorMessage(code=ErrorCode.ASR_TIMEOUT, msg="语音识别服务不可用"))
        except Exception:
            log.exception("会话 %s ASR 流异常", session.id)
            await session.send(ErrorMessage(code=ErrorCode.ASR_TIMEOUT, msg="语音识别流异常"))

    @staticmethod
    async def _audio_source(runtime: SessionRuntime) -> AsyncIterator[AudioChunk]:
        while True:
            yield await runtime.audio_queue.get()
