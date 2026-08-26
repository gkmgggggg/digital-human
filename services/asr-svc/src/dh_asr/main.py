from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import websockets
from fastapi import FastAPI, HTTPException, Query, Request
from starlette.responses import Response
from starlette.types import Receive, Scope, Send
from websockets.asyncio.client import ClientConnection

from .config import Settings
from .protocol import ASREvent, FastEnergyVAD, FunASRResultMapper, PCMRecordParser

log = logging.getLogger("dh_asr")
BackendConnector = Callable[..., Any]
_DONE = object()


class DuplexStreamingResponse(Response):
    """Stream a response without racing Starlette's disconnect reader.

    The normal StreamingResponse listens for ``http.disconnect`` while the body
    iterator is running.  This endpoint must read the request body at the same
    time, so that second reader can consume PCM chunks before ``request.stream``
    sees them.  The request upload is the sole ASGI receive consumer here.
    """

    body_iterator: AsyncIterator[bytes]

    def __init__(
        self,
        body_iterator: AsyncIterator[bytes],
        *,
        media_type: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.body_iterator = body_iterator
        self.status_code = 200
        self.media_type = media_type
        self.background = None
        self.init_headers(headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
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
        if self.background is not None:
            await self.background()


@dataclass(slots=True)
class ActiveStream:
    connection: ClientConnection
    aborted: asyncio.Event


class StreamRegistry:
    def __init__(self) -> None:
        self._streams: dict[str, ActiveStream] = {}
        self._lock = asyncio.Lock()

    async def register(self, session_id: str, stream: ActiveStream) -> None:
        async with self._lock:
            if session_id in self._streams:
                raise RuntimeError(f"session {session_id!r} already has an ASR stream")
            self._streams[session_id] = stream

    async def unregister(self, session_id: str, stream: ActiveStream) -> None:
        async with self._lock:
            if self._streams.get(session_id) is stream:
                self._streams.pop(session_id, None)

    async def abort(self, session_id: str) -> bool:
        async with self._lock:
            stream = self._streams.get(session_id)
        if stream is None:
            return False
        stream.aborted.set()
        await stream.connection.close(code=1000, reason="aborted")
        return True

    @property
    def count(self) -> int:
        return len(self._streams)


def create_app(
    settings: Settings | None = None,
    *,
    connector: BackendConnector = websockets.connect,
) -> FastAPI:
    config = settings or Settings.from_env()
    registry = StreamRegistry()
    app = FastAPI(title="Digital Human ASR Service", version="0.1.0")
    app.state.settings = config
    app.state.registry = registry

    @app.get("/health")
    async def health() -> dict[str, object]:
        return {
            "status": "ok",
            "backend": config.backend_ws_url,
            "activeStreams": registry.count,
        }

    @app.post("/v1/asr/stream")
    async def asr_stream(
        request: Request,
        session_id: str = Query(min_length=1, max_length=128),
        sample_rate: int = Query(),
        format: str = Query(),
    ) -> DuplexStreamingResponse:
        if sample_rate != 16000:
            raise HTTPException(400, "sample_rate must be 16000")
        if format != "s16le":
            raise HTTPException(400, "format must be s16le")
        content_type = request.headers.get("content-type", "").split(";", 1)[0].strip()
        if content_type != "application/x-dh-pcm-stream":
            raise HTTPException(415, "content-type must be application/x-dh-pcm-stream")

        return DuplexStreamingResponse(
            _bridge_stream(
                request,
                session_id=session_id,
                sample_rate=sample_rate,
                settings=config,
                registry=registry,
                connector=connector,
            ),
            media_type="text/event-stream",
            headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
        )

    @app.post("/v1/abort")
    async def abort(payload: dict[str, object]) -> dict[str, bool]:
        session_id = payload.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise HTTPException(422, "sessionId must be a non-empty string")
        return {"aborted": await registry.abort(session_id)}

    return app


async def _bridge_stream(
    request: Request,
    *,
    session_id: str,
    sample_rate: int,
    settings: Settings,
    registry: StreamRegistry,
    connector: BackendConnector,
) -> AsyncIterator[bytes]:
    queue: asyncio.Queue[ASREvent | object | BaseException] = asyncio.Queue()
    connection = await connector(
        settings.backend_ws_url,
        subprotocols=["binary"],
        ping_interval=None,
        open_timeout=settings.backend_open_timeout_s,
        close_timeout=settings.backend_close_timeout_s,
        max_size=1024 * 1024,
    )
    active = ActiveStream(connection=connection, aborted=asyncio.Event())
    await registry.register(session_id, active)

    async def upload() -> None:
        parser = PCMRecordParser(settings.max_record_bytes)
        vad = FastEnergyVAD(
            sample_rate=sample_rate,
            frame_ms=settings.vad_frame_ms,
            start_frames=settings.vad_start_frames,
            end_frames=settings.vad_end_frames,
            rms_threshold=settings.vad_rms_threshold,
            peak_threshold=settings.vad_peak_threshold,
        )
        start = {
            "mode": "2pass",
            "chunk_size": [5, 10, 5],
            "chunk_interval": 10,
            "encoder_chunk_look_back": 4,
            "decoder_chunk_look_back": 0,
            "audio_fs": sample_rate,
            "wav_name": session_id,
            "wav_format": "pcm",
            "is_speaking": True,
            "itn": True,
            "hotwords": _load_hotwords(settings.hotwords_path),
        }
        await connection.send(json.dumps(start, ensure_ascii=False))
        async for data in request.stream():
            if active.aborted.is_set():
                return
            for record in parser.feed(data):
                for event in vad.feed(record.payload):
                    await queue.put(event)
                if record.payload:
                    await connection.send(record.payload)
        parser.finish()
        for event in vad.finish():
            await queue.put(event)
        await connection.send(json.dumps({"is_speaking": False, "is_end": True}))

    async def receive() -> None:
        mapper = FunASRResultMapper()
        async for message in connection:
            if active.aborted.is_set():
                return
            data = json.loads(message)
            for event in mapper.map(message):
                await queue.put(event)
            if isinstance(data, dict) and data.get("is_end"):
                return

    async def supervise() -> None:
        try:
            async with asyncio.TaskGroup() as group:
                group.create_task(upload())
                group.create_task(receive())
        except ExceptionGroup as exc:
            errors = list(exc.exceptions)
            if errors and not active.aborted.is_set():
                await queue.put(errors[0])
        finally:
            await queue.put(_DONE)

    supervisor = asyncio.create_task(supervise(), name=f"asr-bridge-{session_id}")
    try:
        while True:
            item = await queue.get()
            if item is _DONE:
                break
            if isinstance(item, BaseException):
                raise item
            yield item.encode_sse()
    finally:
        supervisor.cancel()
        with suppress(asyncio.CancelledError):
            await supervisor
        await connection.close()
        await registry.unregister(session_id, active)


app = create_app()


def _load_hotwords(path: str) -> str:
    if not path:
        return ""
    entries: dict[str, int] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        log.warning("hotword file is unavailable: %s", path)
        return ""
    for line in lines:
        value = line.split("#", 1)[0].strip()
        if not value:
            continue
        word, separator, raw_weight = value.rpartition(" ")
        if not separator:
            log.warning("ignoring malformed hotword line: %s", line)
            continue
        try:
            entries[word] = int(raw_weight)
        except ValueError:
            log.warning("ignoring malformed hotword weight: %s", line)
    return json.dumps(entries, ensure_ascii=False) if entries else ""
