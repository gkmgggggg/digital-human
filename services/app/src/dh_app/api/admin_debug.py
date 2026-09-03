"""管理后台的服务自测通路。

对 ASR / LLM / TTS / render 各跑一次**真实**推理，把中间事件与延迟测点
以 SSE 流式推给管理页。既有的 ``GET /api/admin/services`` 只对下游打 /health，
回答不了「ASR 认得出这句话吗」「首帧要多久」这类问题。

传输选 SSE 而非新开一条 WebSocket：浏览器的 WebSocket 构造器无法设置请求头，
走 WS 就得为 admin 的 cookie+CSRF 控制面另造一套 ticket 鉴权。SSE 则原样复用
``require_csrf``，也复用 main.py 中 ``/api/admin`` 前缀的错误体映射。
二进制载荷（TTS 的 PCM、render 的 H.264 帧）走 base64 —— 内网运维工具，
一次探针几 MB 的膨胀可以接受。代价是流一旦开始 HTTP 状态就是 200，
中途失败只能靠 ``event: error`` 表达，调用方必须处理这两层错误。

下游客户端直接复用 api/ws.py 的 orchestrator 单例：自测跑的就是生产同一批
client 与同一份配置，这正是自测的意义。**绝不在此调用它们的 close()** ——
所有权属于 orchestrator。代价是 LLM 的 model / enable_thinking 是构造期参数，
调试面板改不了，只能在 meta 事件里回显。

协议见 docs/backend/api-reference.md「管理后台调试 API」。
"""

from __future__ import annotations

# FastAPI dependency markers are intentionally evaluated in parameter defaults.
# ruff: noqa: B008
import asyncio
import base64
import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing, suppress
from typing import Annotated, Any, Literal

from anyio import CancelScope
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..admin.auth import AdminPrincipal, require_csrf
from ..admin.database import get_db
from ..admin.models import AuditLog, Resource
from ..clients.asr import AudioChunk
from ..clients.common import ServiceError
from ..clients.render import RenderFrame, RenderSpeechEnded
from ..config import settings
from ..media.framing import FrameType
from ..media.pcm import decode_upload, iter_frames
from ..session import registry
from .ws import orchestrator

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin/debug", tags=["admin", "admin-debug"])

# 硬上限。做成常量而非 Settings 字段：这些只约束调试探针本身，
# 不影响任何生产链路行为，没必要多两个环境变量。
MAX_TTS_SECONDS = 60
MAX_RENDER_SECONDS = 30
HEARTBEAT_S = 10.0

# 渲染自测要真占 GPU，多个管理员同时点会互相拖慢并污染彼此的首帧指标。
_RENDER_GATE = asyncio.Semaphore(1)

_FRAME_KIND = {
    FrameType.AUDIO: "audio",
    FrameType.VIDEO_CONFIG: "config",
    FrameType.VIDEO_KEY: "key",
    FrameType.VIDEO_DELTA: "delta",
}


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _b64(payload: bytes) -> str:
    return base64.b64encode(payload).decode("ascii")


class _Stopwatch:
    """相对开跑时刻的毫秒计时，并记录只测一次的测点。"""

    def __init__(self) -> None:
        self._start = asyncio.get_running_loop().time()
        self.marks: dict[str, float] = {}

    def ms(self) -> float:
        return round((asyncio.get_running_loop().time() - self._start) * 1000, 1)

    def mark(self, name: str) -> str | None:
        """首次命中时返回 metric 事件，重复命中返回 None。"""
        if name in self.marks:
            return None
        value = self.ms()
        self.marks[name] = value
        return _sse("metric", {"name": name, "valueMs": value})


async def _heartbeat(source: AsyncIterator[str]) -> AsyncIterator[str]:
    """长时间无事件时补注释行，避免中间层把空闲连接判死。

    LLM 首 token 慢、render 建流慢时都可能静默十几秒。
    """
    async with aclosing(source) as events:
        iterator = events.__aiter__()
        while True:
            nxt = asyncio.ensure_future(iterator.__anext__())
            try:
                while True:
                    try:
                        yield await asyncio.wait_for(asyncio.shield(nxt), HEARTBEAT_S)
                        break
                    except TimeoutError:
                        yield ": ping\n\n"
            except StopAsyncIteration:
                return
            except asyncio.CancelledError:
                nxt.cancel()
                with suppress(BaseException):
                    await nxt
                raise


def _stream_response(source: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        _heartbeat(source),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            # nginx 默认会缓冲上游响应，那会让「流式」退化成跑完一次性到达。
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


async def _guarded(
    body: Callable[[_Stopwatch], AsyncIterator[str]],
    *,
    service: str,
    cleanup: Callable[[], Awaitable[None]],
) -> AsyncIterator[str]:
    """三条收尾路径（正常 / 下游失败 / 取消）统一在此收口。

    cleanup 里的 await 必须被 shield：ASGI 断开会在已取消的 anyio scope 内
    触发 finally，不 shield 的话第一个 await 立刻再次被取消，下游会话就泄漏了
    —— 渲染侧泄漏意味着 GPU 被占死。先例见 api/ws.py 的 control_channel。
    """
    watch = _Stopwatch()
    ok = False
    try:
        async with aclosing(body(watch)) as events:
            async for chunk in events:
                yield chunk
        ok = True
    except ServiceError as exc:
        log.warning("自测 %s 下游失败: %s", service, exc)
        yield _sse(
            "error",
            {
                "code": "DOWNSTREAM_FAILED",
                "message": str(exc),
                "service": exc.service,
                "retryable": exc.retryable,
            },
        )
    except asyncio.CancelledError:
        # 连接已断，再 yield 也没有接收方。
        log.debug("自测 %s 被取消", service)
        raise
    except Exception as exc:
        log.exception("自测 %s 异常", service)
        yield _sse(
            "error",
            {"code": "INTERNAL", "message": str(exc), "service": service, "retryable": False},
        )
    else:
        yield _sse("done", {"ok": True, "durationMs": watch.ms(), "metrics": watch.marks})
    finally:
        with CancelScope(shield=True):
            await cleanup()
        if not ok:
            log.debug("自测 %s 未正常完成", service)


async def _audit(
    db: AsyncSession,
    principal: AdminPrincipal,
    request: Request,
    action: str,
    object_id: str,
) -> None:
    """自测会真实消耗 GPU 并可用于探测配置，控制面必须留痕。

    调用点都在返回 StreamingResponse **之前**：get_db 这类 yield 依赖的清理
    时机与流式响应的生命周期交织，生成器内部一律不得再碰 db。
    """
    db.add(
        AuditLog(
            username=principal.username,
            action=action,
            object_type="debug",
            object_id=object_id,
            request_id=request.state.request_id,
        )
    )
    await db.commit()


def _ids() -> tuple[str, str]:
    """dbg_ / dbgu_ 前缀与真实会话的 s_ / u_ 天然隔离，abort 打不到线上会话。"""
    token = uuid.uuid4().hex[:12]
    return f"dbg_{token}", f"dbgu_{token}"


# --------------------------------------------------------------------------- ASR


@router.post("/asr")
async def debug_asr(
    request: Request,
    file: Annotated[UploadFile, File()],
    sample_rate: Annotated[int, Form(alias="sampleRate")] = 16000,
    frame_ms: Annotated[int, Form(alias="frameMs")] = 20,
    realtime: Annotated[bool, Form()] = True,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """上传音频跑一次识别。

    只认裸 s16le PCM 与 PCM WAV —— 管理页会先用 WebAudio 解码成裸 PCM 再上传，
    所以 mp3/m4a 对运维透明；限制只对直接用 curl 的调用者可见。
    """
    limit = settings.admin_voice_max_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"音频超过 {settings.admin_voice_max_mb} MB")
    if frame_ms < 10 or frame_ms > 100:
        raise HTTPException(422, "frameMs 需在 10~100 之间")

    target = settings.mic_sample_rate
    try:
        pcm, source_rate = decode_upload(data, declared_rate=sample_rate, target_rate=target)
    except ValueError as exc:
        raise HTTPException(422, f"{exc}。请上传 WAV 或裸 s16le PCM。") from exc

    session_id, _ = _ids()
    await _audit(db, principal, request, "debug.asr.run", session_id)

    async def cleanup() -> None:
        await orchestrator.asr.abort(session_id)

    return _stream_response(
        _guarded(
            lambda watch: _asr_events(
                watch,
                pcm=pcm,
                session_id=session_id,
                source_rate=source_rate,
                frame_ms=frame_ms,
                realtime=realtime,
            ),
            service="asr",
            cleanup=cleanup,
        )
    )


async def _asr_events(
    watch: _Stopwatch,
    *,
    pcm: bytes,
    session_id: str,
    source_rate: int,
    frame_ms: int,
    realtime: bool,
) -> AsyncIterator[str]:
    rate = settings.mic_sample_rate
    frames = list(iter_frames(pcm, sample_rate=rate, frame_ms=frame_ms))
    duration_ms = round(len(pcm) / 2 / rate * 1000, 1)
    yield _sse(
        "meta",
        {
            "sessionId": session_id,
            "service": "asr",
            "endpoint": settings.asr_endpoint,
            "params": {
                "sampleRate": rate,
                "sourceSampleRate": source_rate,
                "frameMs": frame_ms,
                "frames": len(frames),
                "audioDurationMs": duration_ms,
                "realtime": realtime,
            },
        },
    )

    async def chunks() -> AsyncIterator[AudioChunk]:
        for frame, pts in frames:
            yield AudioChunk(pcm=frame, pts_us=pts)
            if realtime:
                # 必须按真实节奏推送：一次性灌满会让 VAD 的端点判定与生产不一致，
                # 测出来的延迟没有参考价值。
                await asyncio.sleep(frame_ms / 1000)

    counters = {"partials": 0, "finals": 0, "vadStarts": 0}
    final_text = ""
    async with aclosing(
        orchestrator.asr.stream(chunks(), session_id=session_id, sample_rate=rate)
    ) as events:
        async for event in events:
            mark = watch.mark("asr.first_event")
            if mark:
                yield mark
            if event.type == "vad.start":
                counters["vadStarts"] += 1
                if m := watch.mark("asr.vad_start"):
                    yield m
            elif event.type == "partial":
                counters["partials"] += 1
                if m := watch.mark("asr.first_partial"):
                    yield m
            elif event.type == "final":
                counters["finals"] += 1
                final_text += event.text
                if m := watch.mark("asr.first_final"):
                    yield m
            yield _sse(
                "asr.event", {"type": event.type, "text": event.text, "atMs": watch.ms()}
            )

    total = watch.ms()
    watch.marks["asr.total"] = total
    yield _sse("metric", {"name": "asr.total", "valueMs": total})
    yield _sse(
        "counters",
        {
            **counters,
            "finalText": final_text,
            "audioDurationMs": duration_ms,
            "rtf": round(total / duration_ms, 3) if duration_ms else None,
        },
    )


# --------------------------------------------------------------------------- LLM


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class LLMDebugRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    systemPrompt: str | None = Field(default=None, max_length=12000)
    maxChars: int = Field(default=0, ge=0, le=2000)
    history: list[ChatTurn] = Field(default_factory=list, max_length=20)


@router.post("/llm")
async def debug_llm(
    request: Request,
    body: LLMDebugRequest,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    session_id, utterance_id = _ids()
    await _audit(db, principal, request, "debug.llm.run", session_id)

    async def cleanup() -> None:
        await orchestrator.llm.abort(session_id, utterance_id)

    return _stream_response(
        _guarded(
            lambda watch: _llm_events(
                watch, body=body, session_id=session_id, utterance_id=utterance_id
            ),
            service="llm",
            cleanup=cleanup,
        )
    )


async def _llm_events(
    watch: _Stopwatch,
    *,
    body: LLMDebugRequest,
    session_id: str,
    utterance_id: str,
) -> AsyncIterator[str]:
    llm = orchestrator.llm
    max_chars = body.maxChars or settings.max_reply_chars
    system = body.systemPrompt if body.systemPrompt is not None else settings.system_prompt
    messages: list[dict[str, str]] = [{"role": "system", "content": system}]
    messages += [{"role": turn.role, "content": turn.content} for turn in body.history]
    messages.append({"role": "user", "content": body.text})

    yield _sse(
        "meta",
        {
            "sessionId": session_id,
            "utteranceId": utterance_id,
            "service": "llm",
            "endpoint": llm.base_url,
            "params": {
                "model": llm.model,
                "enableThinking": llm.enable_thinking,
                "reasoningEffort": llm.reasoning_effort,
                "maxChars": max_chars,
                # LLMClient 会把口播约束追加进 system 消息，不说明的话
                # 运维会疑惑输出为何被截短、为何没有 Markdown。
                "speechConstraintsInjected": True,
            },
        },
    )

    text = ""
    async with aclosing(
        llm.stream(
            messages, session_id=session_id, utterance_id=utterance_id, max_chars=max_chars
        )
    ) as deltas:
        async for delta in deltas:
            if delta and (m := watch.mark("llm.first_token")):
                yield m
            text += delta
            yield _sse("llm.delta", {"text": delta, "atMs": watch.ms()})

    total = watch.ms()
    watch.marks["llm.total"] = total
    yield _sse("metric", {"name": "llm.total", "valueMs": total})
    yield _sse(
        "counters",
        {
            "text": text,
            "chars": len(text),
            "charsPerSec": round(len(text) / (total / 1000), 1) if total else None,
        },
    )


# --------------------------------------------------------------------------- TTS


class TTSDebugRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    voiceId: str = Field(min_length=1, max_length=120)
    sampleRate: int = Field(default=0, ge=0)


@router.post("/tts")
async def debug_tts(
    request: Request,
    body: TTSDebugRequest,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    session_id, utterance_id = _ids()
    await _audit(db, principal, request, "debug.tts.run", session_id)

    async def cleanup() -> None:
        await orchestrator.tts.abort(session_id, utterance_id)

    return _stream_response(
        _guarded(
            lambda watch: _tts_events(
                watch, body=body, session_id=session_id, utterance_id=utterance_id
            ),
            service="tts",
            cleanup=cleanup,
        )
    )


async def _tts_events(
    watch: _Stopwatch,
    *,
    body: TTSDebugRequest,
    session_id: str,
    utterance_id: str,
) -> AsyncIterator[str]:
    rate = body.sampleRate or settings.tts_sample_rate
    yield _sse(
        "meta",
        {
            "sessionId": session_id,
            "utteranceId": utterance_id,
            "service": "tts",
            "endpoint": settings.tts_endpoint,
            "params": {"voiceId": body.voiceId, "sampleRate": rate},
        },
    )

    max_bytes = MAX_TTS_SECONDS * rate * 2
    pending = bytearray()
    emitted_samples = 0
    total_bytes = 0
    truncated = False

    async with aclosing(
        orchestrator.tts.stream(
            body.text,
            voice_id=body.voiceId,
            session_id=session_id,
            utterance_id=utterance_id,
            sample_rate=rate,
        )
    ) as chunks:
        async for chunk in chunks:
            if m := watch.mark("tts.first_chunk"):
                yield m
            pending.extend(chunk)
            # 协议只保证**总**字节为偶数，单个 HTTP chunk 可能切在样本中间。
            # 直接下发奇数长度会让前端播放器吞掉半个字节，此后所有样本错位成噪声。
            usable = len(pending) - (len(pending) % 2)
            if not usable:
                continue
            payload = bytes(pending[:usable])
            del pending[:usable]
            pts_us = emitted_samples * 1_000_000 // rate
            emitted_samples += usable // 2
            total_bytes += usable
            yield _sse(
                "tts.audio",
                {"b64": _b64(payload), "bytes": usable, "ptsUs": pts_us, "atMs": watch.ms()},
            )
            if total_bytes >= max_bytes:
                truncated = True
                break

    if pending and not truncated:
        raise ServiceError("tts", "odd-length s16le PCM stream", retryable=False)

    total = watch.ms()
    watch.marks["tts.total"] = total
    audio_ms = round(total_bytes / 2 / rate * 1000, 1)
    yield _sse("metric", {"name": "tts.total", "valueMs": total})
    yield _sse(
        "counters",
        {
            "bytes": total_bytes,
            "audioMs": audio_ms,
            "truncated": truncated,
            "rtf": round(total / audio_ms, 3) if audio_ms else None,
        },
    )


# --------------------------------------------------------------------------- render


class RenderDebugRequest(BaseModel):
    avatarId: str = Field(min_length=1, max_length=120)
    source: Literal["tts", "silence"] = "tts"
    text: str = Field(default="", max_length=2000)
    voiceId: str = Field(default="", max_length=120)
    silenceSeconds: float = Field(default=3.0, gt=0, le=15)


@router.post("/render")
async def debug_render(
    request: Request,
    body: RenderDebugRequest,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """跑一次口型渲染。

    source=tts 测真实端到端首帧延迟；source=silence 按 20ms 实时节奏喂零 PCM，
    把渲染器从 TTS 依赖里隔离出来做纯 GPU 探针。
    """
    row = (
        await db.execute(
            select(Resource).where(
                Resource.kind == "avatar",
                Resource.id == body.avatarId,
                Resource.deleted_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "形象不存在")
    if row.processing_status != "ready":
        raise HTTPException(409, f"形象尚未就绪（当前状态 {row.processing_status}）")
    if body.source == "tts" and not (body.text.strip() and body.voiceId.strip()):
        raise HTTPException(422, "TTS 驱动模式需要同时提供 text 与 voiceId")
    if _RENDER_GATE.locked():
        raise HTTPException(409, "已有渲染自测在进行中，请稍后再试")

    backend = row.render_backend or "musetalk"
    session_id, utterance_id = _ids()
    await _audit(db, principal, request, "debug.render.run", session_id)

    state: dict[str, Any] = {"stream": None, "feeder": None}

    async def cleanup() -> None:
        feeder = state["feeder"]
        if feeder is not None:
            feeder.cancel()
            await asyncio.gather(feeder, return_exceptions=True)
        if body.source == "tts":
            await orchestrator.tts.abort(session_id, utterance_id)
        stream = state["stream"]
        if stream is not None:
            await stream.close()

    return _stream_response(
        _guarded(
            lambda watch: _render_events(
                watch,
                body=body,
                backend=backend,
                session_id=session_id,
                utterance_id=utterance_id,
                state=state,
            ),
            service="render",
            cleanup=cleanup,
        )
    )


async def _render_events(
    watch: _Stopwatch,
    *,
    body: RenderDebugRequest,
    backend: str,
    session_id: str,
    utterance_id: str,
    state: dict[str, Any],
) -> AsyncIterator[str]:
    rate = settings.tts_sample_rate
    # handler 里已经查过一次闸门，但那之后隔了一次响应往返。这里再查一次收口那段窄
    # 竞态：宁可给出明确错误，也不要让第二个请求静默排队几十秒。
    # 闸门不能在 handler 里获取 —— 响应若从未被迭代，生成器的 finally 不会执行，
    # 闸门就永久泄漏了。而 locked() 与 async with 之间没有 await，两者在事件循环里是原子的。
    if _RENDER_GATE.locked():
        yield _sse(
            "error",
            {
                "code": "CONFLICT",
                "message": "已有渲染自测在进行中，请稍后再试",
                "service": "render",
                "retryable": True,
            },
        )
        return
    async with _RENDER_GATE:
        yield _sse(
            "meta",
            {
                "sessionId": session_id,
                "utteranceId": utterance_id,
                "service": "render",
                "endpoint": settings.render_endpoint_for(backend),
                "params": {
                    "avatarId": body.avatarId,
                    "renderBackend": backend,
                    "sampleRate": rate,
                    "source": body.source,
                    # 有真实会话在跑时，自测的首帧延迟会被 GPU 争抢污染。
                    "liveSessions": len(registry),
                },
            },
        )

        stream = await orchestrator.render.for_backend(backend).open_session(
            avatar_id=body.avatarId, session_id=session_id, sample_rate=rate
        )
        state["stream"] = stream
        if m := watch.mark("render.session_ready"):
            yield m

        await stream.start_speech(utterance_id)

        # feeder 与 stream.events() 必须并发跑，但异步生成器只能有一个消费者，
        # 所以 feeder 的测点经队列回传，由主循环统一 yield。
        side: asyncio.Queue[str] = asyncio.Queue()
        feeder = asyncio.create_task(
            _feed_render(
                stream,
                watch=watch,
                side=side,
                body=body,
                session_id=session_id,
                utterance_id=utterance_id,
                rate=rate,
            ),
            name=f"debug-render-feed:{session_id}",
        )
        state["feeder"] = feeder

        counters = {
            "configFrames": 0,
            "keyFrames": 0,
            "deltaFrames": 0,
            "audioFrames": 0,
            "videoBytes": 0,
            "audioBytes": 0,
        }
        first_video_pts: int | None = None
        last_video_pts: int | None = None
        video_frames = 0
        truncated = False

        async with aclosing(stream.events()) as events:
            iterator = events.__aiter__()
            nxt = asyncio.ensure_future(iterator.__anext__())
            try:
                while True:
                    # feeder 的测点走侧队列回传，每轮先排空再处理 render 事件。
                    while not side.empty():
                        yield side.get_nowait()
                    # 只等 render 事件；短超时是为了让侧队列与超时上限也能被及时检查。
                    await asyncio.wait({nxt}, timeout=0.2)
                    if feeder.done() and (exc := feeder.exception()) is not None:
                        raise exc
                    if watch.ms() > MAX_RENDER_SECONDS * 1000:
                        truncated = True
                        break
                    if not nxt.done():
                        continue

                    try:
                        event = nxt.result()
                    except StopAsyncIteration:
                        break
                    nxt = asyncio.ensure_future(iterator.__anext__())

                    if isinstance(event, RenderSpeechEnded):
                        if m := watch.mark("render.speech_ended"):
                            yield m
                        yield _sse(
                            "render.speechEnded",
                            {
                                "utteranceId": event.utterance_id,
                                "finalPtsUs": event.final_pts_us,
                                "atMs": watch.ms(),
                            },
                        )
                        break

                    assert isinstance(event, RenderFrame)
                    kind = _FRAME_KIND.get(event.type)
                    if kind is None:
                        continue
                    if kind == "audio":
                        counters["audioFrames"] += 1
                        counters["audioBytes"] += len(event.payload)
                        if m := watch.mark("render.first_audio"):
                            yield m
                    else:
                        counters["videoBytes"] += len(event.payload)
                        if kind == "config":
                            counters["configFrames"] += 1
                            if m := watch.mark("render.first_config"):
                                yield m
                        else:
                            counters["keyFrames" if kind == "key" else "deltaFrames"] += 1
                            video_frames += 1
                            if first_video_pts is None:
                                first_video_pts = event.pts_us
                            last_video_pts = event.pts_us
                            if m := watch.mark("render.first_video"):
                                yield m
                    yield _sse(
                        "render.frame",
                        {
                            "kind": kind,
                            "ptsUs": event.pts_us,
                            "bytes": len(event.payload),
                            "b64": _b64(event.payload),
                            "atMs": watch.ms(),
                        },
                    )
            finally:
                nxt.cancel()
                with suppress(BaseException):
                    await nxt

        total = watch.ms()
        watch.marks["render.total"] = total
        fps = None
        if video_frames > 1 and first_video_pts is not None and last_video_pts is not None:
            span = last_video_pts - first_video_pts
            if span > 0:
                fps = round((video_frames - 1) * 1_000_000 / span, 2)
        yield _sse("metric", {"name": "render.total", "valueMs": total})
        yield _sse("counters", {**counters, "measuredFps": fps, "truncated": truncated})


async def _feed_render(
    stream: Any,
    *,
    watch: _Stopwatch,
    side: asyncio.Queue[str],
    body: RenderDebugRequest,
    session_id: str,
    utterance_id: str,
    rate: int,
) -> None:
    """把驱动音频按 20ms 实时节奏喂进 render，跑完发 speech.end。"""
    frame_bytes = rate * settings.audio_frame_ms // 1000 * 2
    if body.source == "silence":
        silence = b"\x00" * frame_bytes
        for _ in range(int(body.silenceSeconds * 1000 / settings.audio_frame_ms)):
            await stream.send_audio(silence)
            # 不 sleep 会一次性灌满 render 的输入缓冲，首帧延迟就测不准了。
            await asyncio.sleep(settings.audio_frame_ms / 1000)
    else:
        pending = bytearray()
        async with aclosing(
            orchestrator.tts.stream(
                body.text,
                voice_id=body.voiceId,
                session_id=session_id,
                utterance_id=utterance_id,
                sample_rate=rate,
            )
        ) as chunks:
            async for chunk in chunks:
                if m := watch.mark("tts.first_chunk"):
                    side.put_nowait(m)
                pending.extend(chunk)
                while len(pending) >= frame_bytes:
                    await stream.send_audio(bytes(pending[:frame_bytes]))
                    del pending[:frame_bytes]
        if len(pending) % 2:
            raise ServiceError("tts", "odd-length s16le PCM stream", retryable=False)
        if pending:
            await stream.send_audio(bytes(pending))
    await stream.end_speech(utterance_id)
