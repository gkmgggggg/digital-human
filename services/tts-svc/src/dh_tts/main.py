from __future__ import annotations

import asyncio
import concurrent.futures
import mimetypes
import re
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, ConfigDict, Field
from starlette.responses import FileResponse, StreamingResponse

from .backend import CosyVoiceBackend, TTSBackend
from .config import Settings

BackendFactory = Callable[[Settings], TTSBackend]
_DONE = object()


class TTSRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)
    voice_id: str = Field(alias="voiceId", min_length=1, max_length=128)
    session_id: str = Field(alias="sessionId", min_length=1, max_length=128)
    utterance_id: str = Field(alias="utteranceId", min_length=1, max_length=128)
    sample_rate: int = Field(alias="sampleRate")
    format: str


class AbortRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    session_id: str = Field(alias="sessionId", min_length=1, max_length=128)
    utterance_id: str = Field(alias="utteranceId", min_length=1, max_length=128)


@dataclass(slots=True)
class ActiveStream:
    aborted: threading.Event = field(default_factory=threading.Event)


class StreamRegistry:
    def __init__(self) -> None:
        self._streams: dict[tuple[str, str], ActiveStream] = {}
        self._lock = asyncio.Lock()

    async def register(self, key: tuple[str, str], stream: ActiveStream) -> None:
        async with self._lock:
            if key in self._streams:
                raise RuntimeError("a TTS stream is already active for this utterance")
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


def _default_backend_factory(settings: Settings) -> TTSBackend:
    return CosyVoiceBackend(
        settings.model_dir,
        settings.voices_path,
        fp16=settings.fp16,
    )


def create_app(
    settings: Settings | None = None,
    *,
    backend_factory: BackendFactory = _default_backend_factory,
) -> FastAPI:
    config = settings or Settings.from_env()
    registry = StreamRegistry()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        backend = await asyncio.to_thread(backend_factory, config)
        if backend.sample_rate != config.sample_rate:
            raise RuntimeError(
                f"model sample rate {backend.sample_rate} does not match configured "
                f"sample rate {config.sample_rate}"
            )
        app.state.backend = backend
        yield

    app = FastAPI(title="Digital Human TTS Service", version="0.1.0", lifespan=lifespan)
    app.state.settings = config
    app.state.registry = registry
    app.state.capacity = asyncio.Semaphore(config.max_concurrency)

    @app.get("/health")
    async def health(request: Request) -> dict[str, object]:
        backend: TTSBackend = request.app.state.backend
        return {
            "status": "ok",
            "sampleRate": backend.sample_rate,
            "voices": backend.voices,
            "activeStreams": registry.count,
        }

    @app.post("/v1/tts/stream")
    async def tts_stream(payload: TTSRequest, request: Request) -> StreamingResponse:
        config: Settings = request.app.state.settings
        backend: TTSBackend = request.app.state.backend
        if payload.format != "s16le":
            raise HTTPException(400, "format must be s16le")
        if payload.sample_rate != config.sample_rate:
            raise HTTPException(400, f"sampleRate must be {config.sample_rate}")
        if len(payload.text) > config.max_text_chars:
            raise HTTPException(400, f"text must not exceed {config.max_text_chars} characters")
        if payload.voice_id not in backend.voices:
            raise HTTPException(404, f"unknown voiceId {payload.voice_id!r}")

        key = (payload.session_id, payload.utterance_id)
        active = ActiveStream()
        try:
            await registry.register(key, active)
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        return StreamingResponse(
            _stream_pcm(
                backend,
                payload.text,
                payload.voice_id,
                active=active,
                key=key,
                registry=registry,
                capacity=request.app.state.capacity,
                queue_size=config.queue_size,
            ),
            media_type="application/octet-stream",
            headers={"cache-control": "no-store", "x-accel-buffering": "no"},
        )

    @app.get("/v1/voices/{voice_id}/preview")
    async def voice_preview(voice_id: str, request: Request) -> FileResponse:
        """回放音色的参考音频，供上游试听本服务自带的内置音色。"""
        backend: TTSBackend = request.app.state.backend
        if voice_id not in backend.voices:
            raise HTTPException(404, f"unknown voiceId {voice_id!r}")
        path = backend.preview_path(voice_id)
        if path is None or not await asyncio.to_thread(path.is_file):
            raise HTTPException(404, f"voice {voice_id!r} has no preview asset")
        return FileResponse(
            path,
            media_type=_preview_media_type(path),
            headers={"cache-control": "no-store"},
        )

    @app.post("/v1/voices/{voice_id}/register")
    async def register_voice(
        voice_id: str,
        request: Request,
        extension: str,
        file: Annotated[UploadFile, File()],
        prompt_text: Annotated[str, Form(alias="promptText", max_length=2000)] = "",
    ) -> dict[str, str]:
        """Register and persist an uploaded zero-shot or cross-lingual voice."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", voice_id):
            raise HTTPException(422, "voice_id contains unsupported characters")
        extension = extension.lower()
        if extension not in {".wav", ".flac", ".mp3", ".m4a"}:
            raise HTTPException(422, f"unsupported voice extension {extension!r}")
        backend: TTSBackend = request.app.state.backend
        if voice_id in backend.voices:
            raise HTTPException(409, f"voice {voice_id!r} already exists")
        config: Settings = request.app.state.settings
        voices_dir = Path(config.voices_path).parent
        await asyncio.to_thread(voices_dir.mkdir, parents=True, exist_ok=True)
        temporary = voices_dir / f".{voice_id}.{uuid.uuid4().hex}.upload"
        size = 0
        try:
            with temporary.open("xb") as output:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > config.voice_max_bytes:
                        raise HTTPException(413, "voice reference audio is too large")
                    await asyncio.to_thread(output.write, chunk)
            if size == 0:
                raise HTTPException(422, "voice reference audio is empty")
            async with request.app.state.capacity:
                try:
                    await asyncio.to_thread(
                        backend.register_voice,
                        voice_id,
                        temporary,
                        prompt_text,
                        extension,
                    )
                except FileExistsError as exc:
                    raise HTTPException(409, str(exc)) from exc
                except (OSError, RuntimeError, ValueError) as exc:
                    raise HTTPException(422, str(exc)) from exc
        finally:
            await file.close()
            await asyncio.to_thread(temporary.unlink, missing_ok=True)
        return {
            "voiceId": voice_id,
            "status": "ready",
            "mode": "zero_shot" if prompt_text.strip() else "cross_lingual",
        }

    @app.post("/v1/abort")
    async def abort(payload: AbortRequest) -> dict[str, bool]:
        return {
            "aborted": await registry.abort((payload.session_id, payload.utterance_id))
        }

    return app


def _preview_media_type(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(path.name)
    return guessed if guessed and guessed.startswith("audio/") else "application/octet-stream"


async def _stream_pcm(
    backend: TTSBackend,
    text: str,
    voice_id: str,
    *,
    active: ActiveStream,
    key: tuple[str, str],
    registry: StreamRegistry,
    capacity: asyncio.Semaphore,
    queue_size: int,
) -> AsyncIterator[bytes]:
    queue: asyncio.Queue[bytes | BaseException | object] = asyncio.Queue(maxsize=queue_size)
    loop = asyncio.get_running_loop()

    def put(item: bytes | BaseException | object) -> bool:
        future = asyncio.run_coroutine_threadsafe(queue.put(item), loop)
        while not active.aborted.is_set():
            try:
                future.result(timeout=0.1)
                return True
            except concurrent.futures.TimeoutError:
                continue
        future.cancel()
        return False

    def produce() -> None:
        generator = None
        try:
            generator = backend.synthesize(text, voice_id)
            for chunk in generator:
                if active.aborted.is_set():
                    break
                if not chunk:
                    continue
                if len(chunk) % 2:
                    raise RuntimeError("backend produced odd-length s16le PCM")
                if not put(chunk):
                    break
        # This is the thread boundary: backend/model failures of any concrete type
        # must be transported to the ASGI task and terminate only this response.
        except Exception as exc:  # noqa: BLE001
            if not active.aborted.is_set():
                with suppress(Exception):
                    put(exc)
        finally:
            if generator is not None:
                with suppress(Exception):
                    generator.close()
            with suppress(Exception):
                put(_DONE)
            # Keep the admission slot until the model generator has really stopped.
            # Abort may end the HTTP response before the current CUDA operation yields.
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(capacity.release)

    worker: threading.Thread | None = None
    try:
        await capacity.acquire()
        if active.aborted.is_set():
            capacity.release()
            return
        try:
            worker = threading.Thread(target=produce, name=f"tts-{key[1]}", daemon=True)
            worker.start()
        except Exception:
            capacity.release()
            raise
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=0.1)
            except TimeoutError:
                if active.aborted.is_set():
                    break
                continue
            if item is _DONE:
                break
            if isinstance(item, BaseException):
                raise item
            if active.aborted.is_set():
                break
            yield item
    finally:
        active.aborted.set()
        await registry.unregister(key, active)


app = create_app()
