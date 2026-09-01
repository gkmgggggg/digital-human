from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import websockets
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from websockets.asyncio.client import ClientConnection

from .config import Settings
from .protocol import (
    ASREvent,
    FastEnergyVAD,
    FunASRResultMapper,
    PCMRecordParser,
    sanitize_pcm_for_funasr,
)

log = logging.getLogger("dh_asr")
BackendConnector = Callable[..., Any]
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

    @app.websocket("/v1/asr/stream")
    async def asr_stream(
        websocket: WebSocket,
        session_id: str = Query(min_length=1, max_length=128),
        sample_rate: int = Query(),
        format: str = Query(),
    ) -> None:
        if sample_rate != 16000:
            await websocket.close(code=1008, reason="sample_rate must be 16000")
            return
        if format != "s16le":
            await websocket.close(code=1008, reason="format must be s16le")
            return

        await websocket.accept()
        try:
            await _bridge_websocket(
                websocket,
                session_id=session_id,
                sample_rate=sample_rate,
                settings=config,
                registry=registry,
                connector=connector,
            )
            with suppress(RuntimeError, WebSocketDisconnect):
                await websocket.close(code=1000)
        except WebSocketDisconnect:
            pass
        except Exception:
            log.exception("ASR WebSocket stream failed for session %s", session_id)
            with suppress(RuntimeError, WebSocketDisconnect):
                await websocket.close(code=1011, reason="ASR stream failed")

    @app.post("/v1/abort")
    async def abort(payload: dict[str, object]) -> dict[str, bool]:
        session_id = payload.get("sessionId")
        if not isinstance(session_id, str) or not session_id:
            raise HTTPException(422, "sessionId must be a non-empty string")
        return {"aborted": await registry.abort(session_id)}

    return app


async def _bridge_websocket(
    websocket: WebSocket,
    *,
    session_id: str,
    sample_rate: int,
    settings: Settings,
    registry: StreamRegistry,
    connector: BackendConnector,
) -> None:
    connection = await connector(
        settings.backend_ws_url,
        subprotocols=["binary"],
        ping_interval=None,
        open_timeout=settings.backend_open_timeout_s,
        close_timeout=settings.backend_close_timeout_s,
        max_size=1024 * 1024,
    )
    active = ActiveStream(connection=connection, aborted=asyncio.Event())
    try:
        await registry.register(session_id, active)
    except Exception:
        await connection.close()
        raise
    send_lock = asyncio.Lock()

    async def send_event(event: ASREvent) -> None:
        async with send_lock:
            await websocket.send_json(event.as_dict())

    async def upload() -> bool:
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
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return False
            if active.aborted.is_set():
                return False
            data = message.get("bytes")
            text = message.get("text")
            if data is None:
                try:
                    control = json.loads(text or "")
                except json.JSONDecodeError as exc:
                    raise ValueError("invalid ASR WebSocket control JSON") from exc
                if control != {"type": "input.end"}:
                    raise ValueError("unknown ASR WebSocket control message")
                parser.finish()
                for event in vad.finish():
                    await send_event(event)
                await connection.send(json.dumps({"is_speaking": False, "is_end": True}))
                return True
            for record in parser.feed(data):
                for event in vad.feed(record.payload):
                    await send_event(event)
                if record.payload:
                    await connection.send(sanitize_pcm_for_funasr(record.payload))

    async def receive() -> None:
        mapper = FunASRResultMapper()
        async for message in connection:
            if active.aborted.is_set():
                return
            data = json.loads(message)
            for event in mapper.map(message):
                await send_event(event)
            if isinstance(data, dict) and data.get("is_end"):
                return

    uploader = asyncio.create_task(upload(), name=f"asr-upload-{session_id}")
    receiver = asyncio.create_task(receive(), name=f"asr-receive-{session_id}")
    try:
        done, _ = await asyncio.wait({uploader, receiver}, return_when=asyncio.FIRST_COMPLETED)
        if receiver in done:
            receiver.result()
            uploader.cancel()
        else:
            input_ended = uploader.result()
            if input_ended:
                await receiver
            else:
                receiver.cancel()
    finally:
        for task in (uploader, receiver):
            if not task.done():
                task.cancel()
        await asyncio.gather(uploader, receiver, return_exceptions=True)
        await connection.close()
        await registry.unregister(session_id, active)


app = create_app()


def _load_hotwords(path: str) -> str:
    if not path:
        return ""
    entries: dict[str, int] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except IsADirectoryError:
        # Docker creates an empty directory when a bind-mount source file does not
        # exist, which disables hotwords for the whole life of the container.
        log.warning(
            "hotword path is a directory, so its bind-mount source is missing: %s", path
        )
        return ""
    except OSError as exc:
        log.warning("hotword file is unavailable: %s (%s)", path, exc)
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
    log.debug("loaded %d hotwords from %s", len(entries), path)
    return json.dumps(entries, ensure_ascii=False) if entries else ""
