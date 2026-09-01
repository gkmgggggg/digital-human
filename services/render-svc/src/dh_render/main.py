from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import queue
import re
import shutil
import uuid
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import FileResponse

from .avatar_processing import prepare_avatar
from .backend import MuseTalkBackend, RendererBackend, RenderSession
from .config import Settings
from .framing import FrameType, encode_record

log = logging.getLogger(__name__)
BackendFactory = Callable[[Settings], RendererBackend]
AvatarPreparer = Callable[[Settings, str, Path], Awaitable[None]]
AVATAR_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,80}$")
AVATAR_EXTENSIONS = {".mp4", ".webm", ".mov", ".png", ".jpg", ".jpeg"}


class AbortRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str = Field(alias="sessionId", min_length=1, max_length=128)
    utterance_id: str | None = Field(
        default=None, alias="utteranceId", min_length=1, max_length=128
    )


@dataclass(slots=True)
class ActiveStream:
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    session: RenderSession | None = None


class StreamRegistry:
    def __init__(self) -> None:
        self._streams: dict[str, ActiveStream] = {}
        self._lock = asyncio.Lock()

    async def register(self, session_id: str, stream: ActiveStream) -> None:
        async with self._lock:
            if session_id in self._streams:
                raise RuntimeError("a render stream is already active for this session")
            self._streams[session_id] = stream

    async def unregister(self, session_id: str, stream: ActiveStream) -> None:
        async with self._lock:
            if self._streams.get(session_id) is stream:
                self._streams.pop(session_id, None)

    async def interrupt(self, session_id: str, utterance_id: str | None) -> bool:
        async with self._lock:
            stream = self._streams.get(session_id)
        if stream is None or stream.session is None:
            return False
        return await asyncio.to_thread(stream.session.interrupt_speech, utterance_id)

    @property
    def count(self) -> int:
        return len(self._streams)


def create_app(
    settings: Settings | None = None,
    *,
    backend_factory: BackendFactory | None = None,
    avatar_preparer: AvatarPreparer | None = None,
) -> FastAPI:
    config = settings or Settings.from_env()
    if backend_factory is None:
        backend_factory = _backend_factory(config.backend)
    if avatar_preparer is None:
        avatar_preparer = prepare_avatar
    registry = StreamRegistry()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.backend = await asyncio.to_thread(backend_factory, config)
        yield

    app = FastAPI(title="Digital Human Render Service", version="0.2.1", lifespan=lifespan)
    app.state.settings = config
    app.state.registry = registry
    app.state.capacity = asyncio.Semaphore(config.max_concurrency)

    @app.get("/health")
    async def health(request: Request) -> dict[str, object]:
        backend: RendererBackend = request.app.state.backend
        return {
            "status": "ok",
            "backend": f"{config.backend}-nvenc",
            "fps": config.fps,
            "avatars": backend.avatar_ids,
            "activeStreams": registry.count,
        }

    @app.websocket("/v1/render/stream")
    async def render_stream_ws(
        websocket: WebSocket,
        avatar_id: str = Query(min_length=1, max_length=128),
        session_id: str = Query(min_length=1, max_length=128),
        sample_rate: int = Query(),
        format: str = Query(),
    ) -> None:
        backend: RendererBackend = websocket.app.state.backend
        if format != "s16le" or sample_rate != config.sample_rate:
            await websocket.close(code=1008, reason="invalid audio format or sample rate")
            return
        if avatar_id not in backend.avatar_ids:
            await websocket.close(code=1008, reason="unknown avatar_id")
            return

        active = ActiveStream()
        try:
            await registry.register(session_id, active)
        except RuntimeError:
            await websocket.close(code=1008, reason="render stream already active")
            return

        await websocket.accept()
        await _stream_media_ws(
            websocket,
            backend,
            avatar_id,
            session_id,
            active=active,
            registry=registry,
            capacity=websocket.app.state.capacity,
        )

    @app.post("/v1/abort")
    async def abort(payload: AbortRequest) -> dict[str, bool]:
        return {
            "aborted": await registry.interrupt(
                payload.session_id, payload.utterance_id
            )
        }

    @app.get("/v1/avatars/{avatar_id}/preview")
    async def avatar_preview(avatar_id: str, request: Request) -> FileResponse:
        """回放形象的静态参考图，供上游预览本服务自带的内置形象。"""
        if not AVATAR_ID_PATTERN.fullmatch(avatar_id):
            raise HTTPException(status_code=422, detail="invalid avatar_id")
        backend: RendererBackend = request.app.state.backend
        path = await asyncio.to_thread(backend.preview_path, avatar_id)
        if path is None or not await asyncio.to_thread(path.is_file):
            raise HTTPException(status_code=404, detail=f"avatar {avatar_id!r} has no preview")
        return FileResponse(
            path,
            media_type=_preview_media_type(path),
            headers={"cache-control": "no-store"},
        )

    @app.post("/v1/avatars/{avatar_id}/prepare")
    async def prepare_avatar_asset(
        avatar_id: str,
        request: Request,
        extension: str = Query(),
    ) -> dict[str, str]:
        if not AVATAR_ID_PATTERN.fullmatch(avatar_id):
            raise HTTPException(status_code=422, detail="invalid avatar_id")
        suffix = extension.lower()
        if not suffix.startswith("."):
            suffix = f".{suffix}"
        if suffix not in AVATAR_EXTENSIONS:
            raise HTTPException(status_code=422, detail="unsupported avatar source type")

        temp_root = Path(config.runtime_root).resolve() / "data" / "tmp"
        temp_dir = temp_root / f"avatar-{uuid.uuid4().hex}"
        temp_dir.mkdir(parents=True, exist_ok=False)
        source_file = temp_dir / f"source{suffix}"
        size = 0
        limit = config.avatar_max_mb * 1024 * 1024
        try:
            destination = await asyncio.to_thread(source_file.open, "wb")
            try:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(
                            status_code=413,
                            detail=f"avatar source exceeds {config.avatar_max_mb} MB",
                        )
                    await asyncio.to_thread(destination.write, chunk)
            finally:
                await asyncio.to_thread(destination.close)
            if size == 0:
                raise HTTPException(status_code=422, detail="avatar source is empty")
            try:
                await avatar_preparer(config, avatar_id, source_file)
            except RuntimeError as exc:
                raise HTTPException(status_code=422, detail=str(exc)[-2000:]) from exc
        finally:
            await asyncio.to_thread(shutil.rmtree, temp_dir, True)
        # 待机循环只能在这里或启动时生成：建流路径等不起一次完整推理。生成会重置有状态的
        # 推理管线，所以必须占住渲染额度；有会话在跑就跳过，留给下次启动，绝不打断它。
        backend: RendererBackend = request.app.state.backend
        capacity: asyncio.Semaphore = request.app.state.capacity
        if capacity.locked():
            log.info(
                "skipping idle loop for %s: a render stream is active", avatar_id
            )
        else:
            await capacity.acquire()
            try:
                await asyncio.to_thread(backend.prepare_idle_loop, avatar_id)
            finally:
                capacity.release()
        return {"avatarId": avatar_id, "status": "ready"}

    return app


def _preview_media_type(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed if guessed and guessed.startswith("image/") else "application/octet-stream"


def _backend_factory(backend: str) -> BackendFactory:
    if backend == "musetalk":
        return MuseTalkBackend
    if backend == "flashhead":
        from .flashhead_backend import FlashHeadBackend

        return FlashHeadBackend
    raise ValueError(f"unsupported render backend: {backend}")


async def _stream_media_ws(
    websocket: WebSocket,
    backend: RendererBackend,
    avatar_id: str,
    session_id: str,
    *,
    active: ActiveStream,
    registry: StreamRegistry,
    capacity: asyncio.Semaphore,
) -> None:
    receiver: asyncio.Task[None] | None = None
    acquired = False
    failure: BaseException | None = None
    send_lock = asyncio.Lock()

    async def send_json(payload: dict[str, object]) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    async def send_bytes(payload: bytes) -> None:
        async with send_lock:
            await websocket.send_bytes(payload)

    try:
        if capacity.locked():
            await websocket.close(code=1013, reason="render capacity exhausted")
            return
        await capacity.acquire()
        acquired = True
        if active.closed.is_set():
            return
        active.session = await asyncio.to_thread(
            backend.create_session, avatar_id, session_id
        )
        await send_json({"type": "session.ready"})

        async def receive_audio() -> None:
            assert active.session is not None
            try:
                while not active.closed.is_set():
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        active.closed.set()
                        return
                    pcm = message.get("bytes")
                    if pcm:
                        await asyncio.to_thread(active.session.push_pcm, pcm)
                        continue
                    raw = message.get("text")
                    if raw is None:
                        continue
                    try:
                        control = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise ValueError("invalid render control message") from exc
                    kind = control.get("type")
                    utterance_id = control.get("utteranceId")
                    if kind == "speech.start" and isinstance(utterance_id, str):
                        await asyncio.to_thread(
                            active.session.start_speech, utterance_id
                        )
                    elif kind == "speech.end" and isinstance(utterance_id, str):
                        await asyncio.to_thread(
                            active.session.finish_speech, utterance_id
                        )
                    elif kind == "speech.interrupt":
                        interrupted = await asyncio.to_thread(
                            active.session.interrupt_speech,
                            utterance_id if isinstance(utterance_id, str) else None,
                        )
                        await send_json(
                            {
                                "type": "speech.interrupted",
                                "utteranceId": utterance_id,
                                "interrupted": interrupted,
                            }
                        )
                    elif kind == "session.end":
                        active.closed.set()
                        return
                    else:
                        raise ValueError("unsupported render control message")
            except WebSocketDisconnect:
                active.closed.set()

        receiver = asyncio.create_task(
            receive_audio(), name=f"render-receive:{session_id}"
        )
        # Empty config selects Annex-B mode in WebCodecs; every IDR repeats SPS/PPS.
        await send_bytes(encode_record(FrameType.VIDEO_CONFIG, 0, b""))
        while not active.closed.is_set():
            try:
                assert active.session is not None
                item = await asyncio.to_thread(active.session.next_media, 0.1)
            except queue.Empty:
                if receiver.done():
                    error = receiver.exception()
                    if error is not None:
                        raise error
                continue
            if isinstance(item, BaseException):
                raise item
            if item.audio is not None:
                await send_bytes(
                    encode_record(FrameType.AUDIO, item.pts_us, item.audio)
                )
            for packet in item.video:
                frame_type = (
                    FrameType.VIDEO_KEY if packet.key else FrameType.VIDEO_DELTA
                )
                await send_bytes(
                    encode_record(frame_type, packet.pts_us, packet.payload)
                )
            if item.speech_ended:
                await send_json(
                    {
                        "type": "speech.ended",
                        "utteranceId": item.utterance_id,
                        "finalPtsUs": item.final_pts_us,
                    }
                )
    except WebSocketDisconnect:
        active.closed.set()
    except Exception as exc:
        # 用 1000 关闭会让上游把渲染故障当成正常结束，导致浏览器黑屏且没有任何提示。
        failure = exc
        log.exception("render stream failed for session %s (avatar %s)", session_id, avatar_id)
    finally:
        active.closed.set()
        await registry.unregister(session_id, active)
        if receiver is not None and not receiver.done():
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)
        if active.session is not None:
            await asyncio.to_thread(active.session.close)
            active.session = None
        if acquired:
            capacity.release()
        with suppress(RuntimeError, WebSocketDisconnect):
            if failure is None:
                await websocket.close(code=1000)
            else:
                await websocket.close(code=1011, reason=str(failure)[:120])


app = create_app()


def run() -> None:
    import uvicorn

    settings = Settings.from_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-5s %(name)s: %(message)s",
    )
    uvicorn.run("dh_render.main:app", host="0.0.0.0", port=settings.port)


if __name__ == "__main__":
    run()
