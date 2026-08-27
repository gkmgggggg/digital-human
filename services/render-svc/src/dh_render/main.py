from __future__ import annotations

import asyncio
import json
import logging
import queue
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from .backend import DONE, MuseTalkBackend, RendererBackend
from .config import Settings
from .framing import FrameType, encode_record

log = logging.getLogger(__name__)
BackendFactory = Callable[[Settings], RendererBackend]


class DuplexStreamingResponse(Response):
    """ASGI stream response that leaves the receive channel to the request-body feeder.

    Starlette's generic StreamingResponse may concurrently consume ``receive`` to watch
    for disconnects on older ASGI HTTP specs. That races with a full-duplex request body.
    """

    def __init__(
        self,
        content: AsyncIterator[bytes],
        *,
        media_type: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(content=b"", media_type=media_type, headers=headers)
        self.raw_headers = [
            (name, value) for name, value in self.raw_headers if name != b"content-length"
        ]
        self.body_iterator = content

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        del scope, receive
        await send(
            {
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers,
            }
        )
        async for chunk in self.body_iterator:
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b"", "more_body": False})


class AbortRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str = Field(alias="sessionId", min_length=1, max_length=128)
    utterance_id: str = Field(alias="utteranceId", min_length=1, max_length=128)


@dataclass(slots=True)
class ActiveStream:
    aborted: asyncio.Event = field(default_factory=asyncio.Event)


class StreamRegistry:
    def __init__(self) -> None:
        self._streams: dict[tuple[str, str], ActiveStream] = {}
        self._lock = asyncio.Lock()

    async def register(self, key: tuple[str, str], stream: ActiveStream) -> None:
        async with self._lock:
            if key in self._streams:
                raise RuntimeError("a render stream is already active for this utterance")
            self._streams[key] = stream

    async def unregister(self, key: tuple[str, str], stream: ActiveStream) -> None:
        async with self._lock:
            if self._streams.get(key) is stream:
                self._streams.pop(key, None)

    async def abort(self, key: tuple[str, str]) -> bool:
        async with self._lock:
            stream = self._streams.get(key)
        if stream is None:
            return False
        stream.aborted.set()
        return True

    @property
    def count(self) -> int:
        return len(self._streams)


def create_app(
    settings: Settings | None = None,
    *,
    backend_factory: BackendFactory = MuseTalkBackend,
) -> FastAPI:
    config = settings or Settings.from_env()
    registry = StreamRegistry()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.backend = await asyncio.to_thread(backend_factory, config)
        yield

    app = FastAPI(title="Digital Human Render Service", version="0.1.0", lifespan=lifespan)
    app.state.settings = config
    app.state.registry = registry
    app.state.capacity = asyncio.Semaphore(config.max_concurrency)

    @app.get("/health")
    async def health(request: Request) -> dict[str, object]:
        backend: RendererBackend = request.app.state.backend
        return {
            "status": "ok",
            "backend": "musetalk-nvenc",
            "fps": config.fps,
            "avatars": backend.avatar_ids,
            "activeStreams": registry.count,
        }

    @app.post("/v1/render/stream")
    async def render_stream(
        request: Request,
        avatar_id: str = Query(min_length=1, max_length=128),
        session_id: str = Query(min_length=1, max_length=128),
        utterance_id: str = Query(min_length=1, max_length=128),
        sample_rate: int = Query(),
        format: str = Query(),
    ) -> DuplexStreamingResponse:
        backend: RendererBackend = request.app.state.backend
        if format != "s16le":
            raise HTTPException(400, "format must be s16le")
        if sample_rate != config.sample_rate:
            raise HTTPException(400, f"sample_rate must be {config.sample_rate}")
        if avatar_id not in backend.avatar_ids:
            raise HTTPException(404, f"unknown avatar_id {avatar_id!r}")

        key = (session_id, utterance_id)
        active = ActiveStream()
        try:
            await registry.register(key, active)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return DuplexStreamingResponse(
            _stream_media(
                request,
                backend,
                avatar_id,
                session_id,
                active=active,
                key=key,
                registry=registry,
                capacity=request.app.state.capacity,
            ),
            media_type="application/x-dh-media-stream",
            headers={"cache-control": "no-store", "x-accel-buffering": "no"},
        )

    @app.websocket("/v1/render/stream")
    async def render_stream_ws(
        websocket: WebSocket,
        avatar_id: str = Query(min_length=1, max_length=128),
        session_id: str = Query(min_length=1, max_length=128),
        utterance_id: str = Query(min_length=1, max_length=128),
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

        key = (session_id, utterance_id)
        active = ActiveStream()
        try:
            await registry.register(key, active)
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
            key=key,
            registry=registry,
            capacity=websocket.app.state.capacity,
        )

    @app.post("/v1/abort")
    async def abort(payload: AbortRequest) -> dict[str, bool]:
        return {
            "aborted": await registry.abort((payload.session_id, payload.utterance_id))
        }

    return app


async def _stream_media(
    request: Request,
    backend: RendererBackend,
    avatar_id: str,
    session_id: str,
    *,
    active: ActiveStream,
    key: tuple[str, str],
    registry: StreamRegistry,
    capacity: asyncio.Semaphore,
) -> AsyncIterator[bytes]:
    session = None
    feeder: asyncio.Task | None = None
    try:
        await capacity.acquire()
        if active.aborted.is_set():
            capacity.release()
            return
        try:
            session = await asyncio.to_thread(backend.create_session, avatar_id, session_id)
        except Exception:
            capacity.release()
            raise

        async def feed() -> None:
            assert session is not None
            try:
                async for chunk in request.stream():
                    if active.aborted.is_set():
                        break
                    if chunk:
                        await asyncio.to_thread(session.push_pcm, chunk)
                await asyncio.to_thread(session.finish_input)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("render request input failed")
                session.abort()
                raise

        feeder = asyncio.create_task(feed(), name=f"render-feed-{key[1]}")
        # Empty config selects Annex-B mode in WebCodecs; every IDR repeats SPS/PPS.
        yield encode_record(FrameType.VIDEO_CONFIG, 0, b"")
        while not active.aborted.is_set():
            try:
                item = await asyncio.to_thread(session.next_frame, 0.1)
            except queue.Empty:
                if feeder.done():
                    error = feeder.exception()
                    if error is not None:
                        raise error
                continue
            if item is DONE:
                break
            if isinstance(item, BaseException):
                raise item
            frame_type = FrameType.VIDEO_KEY if item.key else FrameType.VIDEO_DELTA
            yield encode_record(frame_type, item.pts_us, item.payload)
    finally:
        active.aborted.set()
        if feeder is not None and not feeder.done():
            feeder.cancel()
            await asyncio.gather(feeder, return_exceptions=True)
        if session is not None:
            await asyncio.to_thread(session.close)
            capacity.release()
        await registry.unregister(key, active)


async def _stream_media_ws(
    websocket: WebSocket,
    backend: RendererBackend,
    avatar_id: str,
    session_id: str,
    *,
    active: ActiveStream,
    key: tuple[str, str],
    registry: StreamRegistry,
    capacity: asyncio.Semaphore,
) -> None:
    session = None
    receiver: asyncio.Task[None] | None = None
    acquired = False
    try:
        await capacity.acquire()
        acquired = True
        if active.aborted.is_set():
            return
        session = await asyncio.to_thread(backend.create_session, avatar_id, session_id)

        async def receive_audio() -> None:
            assert session is not None
            try:
                while not active.aborted.is_set():
                    message = await websocket.receive()
                    if message["type"] == "websocket.disconnect":
                        active.aborted.set()
                        session.abort()
                        return
                    pcm = message.get("bytes")
                    if pcm:
                        await asyncio.to_thread(session.push_pcm, pcm)
                        continue
                    raw = message.get("text")
                    if raw is None:
                        continue
                    try:
                        control = json.loads(raw)
                    except json.JSONDecodeError as exc:
                        raise ValueError("invalid render control message") from exc
                    if control == {"type": "input.end"}:
                        await asyncio.to_thread(session.finish_input)
                        return
                    raise ValueError("unsupported render control message")
            except WebSocketDisconnect:
                active.aborted.set()
                session.abort()

        receiver = asyncio.create_task(receive_audio(), name=f"render-receive-{key[1]}")
        await websocket.send_bytes(encode_record(FrameType.VIDEO_CONFIG, 0, b""))
        while not active.aborted.is_set():
            try:
                item = await asyncio.to_thread(session.next_frame, 0.1)
            except queue.Empty:
                if receiver.done():
                    error = receiver.exception()
                    if error is not None:
                        raise error
                continue
            if item is DONE:
                break
            if isinstance(item, BaseException):
                raise item
            frame_type = FrameType.VIDEO_KEY if item.key else FrameType.VIDEO_DELTA
            await websocket.send_bytes(encode_record(frame_type, item.pts_us, item.payload))
        if not active.aborted.is_set():
            await websocket.close(code=1000)
    except WebSocketDisconnect:
        active.aborted.set()
    finally:
        active.aborted.set()
        if receiver is not None and not receiver.done():
            receiver.cancel()
            await asyncio.gather(receiver, return_exceptions=True)
        if session is not None:
            await asyncio.to_thread(session.close)
        if acquired:
            capacity.release()
        await registry.unregister(key, active)
        with suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close(code=1000)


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
