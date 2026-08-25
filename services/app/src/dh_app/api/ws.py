"""WebSocket 双通道端点。

/ws/control  文本 JSON —— 会话、字幕、状态、打断
/ws/media/{session_id}  二进制 —— 上行 PCM，下行 H.264 + PCM

分两条连接的原因：媒体通道持续高频传输，若与控制通道复用，
一个大视频帧会阻塞其后的 interrupt 信号，打断延迟会被媒体流拖垮。
"""
from __future__ import annotations

import asyncio
import logging

from anyio import CancelScope
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import TypeAdapter, ValidationError

from ..config import settings
from ..media.ws_transport import WebSocketTransport
from ..models.messages import (
    ClientMessage,
    ErrorCode,
    ErrorMessage,
    Interrupt,
    PlaybackProgress,
    SessionEnd,
    SessionReady,
    SessionStart,
    StateChanged,
    TextInput,
)
from ..pipeline.fsm import State
from ..pipeline.orchestrator import PipelineOrchestrator
from ..session import Session, registry

log = logging.getLogger(__name__)
router = APIRouter()

_client_msg = TypeAdapter(ClientMessage)
orchestrator = PipelineOrchestrator.from_settings()


@router.websocket("/ws/control")
async def control_channel(ws: WebSocket) -> None:
    await ws.accept()
    session = registry.create(ws)
    await session.send(
        SessionReady(
            sessionId=session.id,
            audioSampleRate=settings.tts_sample_rate,
            micSampleRate=settings.mic_sample_rate,
        )
    )
    try:
        while True:
            raw = await ws.receive_text()
            try:
                msg = _client_msg.validate_json(raw)
            except ValidationError as exc:
                log.warning("会话 %s 非法消息: %s", session.id, exc.errors()[:1])
                await session.send(
                    ErrorMessage(code=ErrorCode.BAD_MESSAGE, msg="消息格式不符合协议")
                )
                continue
            await _dispatch(session, msg)
    except WebSocketDisconnect:
        log.info("会话 %s 控制通道断开", session.id)
    except asyncio.CancelledError:
        log.debug("会话 %s 控制通道被取消", session.id)
    finally:
        # ASGI disconnect runs inside a cancelled AnyIO scope. Shield cleanup so
        # child inference tasks and media resources cannot leak on abrupt closes.
        with CancelScope(shield=True):
            await orchestrator.close_session(session)
            await registry.drop(session.id)


async def _dispatch(session: Session, msg: ClientMessage) -> None:
    match msg:
        case SessionStart():
            session.avatar_id = msg.avatarId
            session.voice_id = msg.voiceId
            session.kb_id = msg.kbId
            _to_state(session, State.LISTENING, reason="session.start")
            await _push_state(session)
            if session.media is not None:
                await orchestrator.start_audio(session)

        case Interrupt():
            await orchestrator.interrupt(session, reason="manual")

        case PlaybackProgress():
            cur = session.interrupt.current
            # 只接受当前发言的进度回报，避免旧发言的迟到消息污染截断点
            if cur and cur.id == msg.utteranceId:
                cur.spoken_chars = msg.spokenChars

        case TextInput():
            await orchestrator.submit_text(session, msg.text)

        case SessionEnd():
            await orchestrator.close_session(session)
            await registry.drop(session.id)


async def _do_interrupt(session: Session, *, reason: str) -> None:
    """Compatibility wrapper retained for callers outside this module."""
    await orchestrator.interrupt(session, reason=reason)


def _to_state(session: Session, target: State, *, reason: str) -> None:
    if session.fsm.can(target):
        session.fsm.to(target, reason=reason)
    else:
        log.debug("忽略非法转换 %s -> %s (%s)", session.fsm.state, target, reason)


async def _push_state(session: Session) -> None:
    pending = session.take_pending_state()
    if pending is not None:
        await session.send(StateChanged(value=pending))


@router.websocket("/ws/media/{session_id}")
async def media_channel(ws: WebSocket, session_id: str) -> None:
    session = registry.get(session_id)
    if session is None:
        await ws.close(code=4404, reason="session not found")
        return

    await ws.accept()
    transport = WebSocketTransport(ws)
    session.media = transport
    transport.on_inbound_audio(_make_inbound_handler(session))
    await transport.start()
    if session.fsm.state is State.LISTENING:
        await orchestrator.start_audio(session)
    log.info("会话 %s 媒体通道就绪", session.id)

    try:
        while True:
            data = await ws.receive_bytes()
            await transport.handle_inbound(data)
    except WebSocketDisconnect:
        log.info("会话 %s 媒体通道断开", session.id)
    finally:
        await transport.close()
        session.media = None


def _make_inbound_handler(session: Session):
    async def handler(pcm: bytes, pts_us: int) -> None:
        await orchestrator.push_audio(session, pcm, pts_us)

    return handler
