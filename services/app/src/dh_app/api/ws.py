"""WebSocket control channel and WebRTC HTTP signaling endpoint."""

from __future__ import annotations

import asyncio
import logging

from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
from anyio import CancelScope
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, TypeAdapter, ValidationError

from ..admin.service import recorder, resolve_session_profile
from ..clients.common import ServiceError
from ..config import settings
from ..media.rtc_transport import WebRTCTransport
from ..models.messages import (
    ClientMessage,
    ErrorCode,
    ErrorMessage,
    Interrupt,
    PlaybackFinished,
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
            iceServers=settings.webrtc_ice_servers,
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
            recorder.emit("session.ended", session_id=session.id, reason="control.closed")
            await registry.drop(session.id)


async def _dispatch(session: Session, msg: ClientMessage) -> None:
    match msg:
        case SessionStart():
            profile = await resolve_session_profile(msg.avatarId, msg.voiceId, msg.kbId)
            session.avatar_id = profile.avatar_id
            session.render_backend = profile.render_backend
            session.voice_id = profile.voice_id
            session.kb_id = profile.kb_id
            session.persona_version = profile.persona_version
            session.system_prompt = profile.system_prompt
            session.welcome_message = profile.welcome_message
            recorder.emit(
                "session.profile",
                session_id=session.id,
                avatar_id=session.avatar_id,
                render_backend=session.render_backend,
                voice_id=session.voice_id,
                kb_id=session.kb_id,
                persona_version=session.persona_version,
            )
            _to_state(session, State.LISTENING, reason="session.start")
            await _push_state(session)
            if session.media is not None:
                try:
                    await orchestrator.start_session(session)
                except ServiceError as exc:
                    log.warning("会话 %s 持续 render 启动失败: %s", session.id, exc)
                    await session.send(
                        ErrorMessage(code=ErrorCode.RENDER_BUSY, msg="数字人渲染服务不可用")
                    )
                else:
                    if session.welcome_message.strip():
                        await orchestrator.welcome(session, session.welcome_message)

        case Interrupt():
            await orchestrator.interrupt(session, reason="manual")

        case PlaybackProgress():
            cur = session.interrupt.current
            # 只接受当前发言的进度回报，避免旧发言的迟到消息污染截断点
            if cur and cur.id == msg.utteranceId:
                cur.spoken_chars = msg.spokenChars

        case PlaybackFinished():
            await orchestrator.playback_finished(session, msg.utteranceId)

        case TextInput():
            await orchestrator.submit_text(session, msg.text)

        case SessionEnd():
            await orchestrator.close_session(session)
            recorder.emit("session.ended", session_id=session.id, reason="client.end")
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


class WebRTCOffer(BaseModel):
    sdp: str
    type: str


class WebRTCAnswer(BaseModel):
    sdp: str
    type: str


@router.post("/api/webrtc/offer/{session_id}", response_model=WebRTCAnswer)
async def webrtc_offer(session_id: str, offer: WebRTCOffer) -> WebRTCAnswer:
    """Exchange non-trickle SDP and bind the peer connection to a session."""
    session = registry.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session not found")
    if offer.type != "offer":
        raise HTTPException(status_code=422, detail="type must be offer")

    if session.media is not None:
        await session.media.close()
        session.media = None

    ice_servers = [
        RTCIceServer(
            urls=server.urls,
            username=server.username,
            credential=server.credential,
        )
        for server in settings.webrtc_ice_servers
    ]
    pc = RTCPeerConnection(RTCConfiguration(iceServers=ice_servers))
    transport = WebRTCTransport(
        pc,
        audio_queue_size=settings.webrtc_audio_queue_size,
        video_queue_size=settings.webrtc_video_queue_size,
        audio_buffer_bytes=settings.webrtc_audio_buffer_bytes,
        video_buffer_bytes=settings.webrtc_video_buffer_bytes,
    )
    session.media = transport
    transport.on_inbound_audio(_make_inbound_handler(session))
    await transport.start()
    try:
        await pc.setRemoteDescription(RTCSessionDescription(sdp=offer.sdp, type=offer.type))
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
    except Exception as exc:
        await transport.close()
        if session.media is transport:
            session.media = None
        log.warning("会话 %s WebRTC 协商失败: %s", session.id, exc)
        raise HTTPException(status_code=400, detail="invalid WebRTC offer") from exc

    assert pc.localDescription is not None
    session.spawn(_await_rtc_ready(session, transport), name="rtc-ready")
    log.info("会话 %s WebRTC SDP 协商完成", session.id)
    return WebRTCAnswer(sdp=pc.localDescription.sdp, type=pc.localDescription.type)


async def _await_rtc_ready(session: Session, transport: WebRTCTransport) -> None:
    try:
        await transport.wait_ready(settings.webrtc_connect_timeout_s)
        log.info("会话 %s WebRTC 媒体通道就绪", session.id)
    except TimeoutError:
        log.warning("会话 %s WebRTC 媒体通道连接超时", session.id)
        await transport.close()
        if session.media is transport:
            session.media = None


def _make_inbound_handler(session: Session):
    async def handler(pcm: bytes, pts_us: int) -> None:
        await orchestrator.push_audio(session, pcm, pts_us)

    return handler
