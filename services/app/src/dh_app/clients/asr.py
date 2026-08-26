from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlencode

import httpx
import websockets

from .common import ServiceError, endpoint


@dataclass(slots=True, frozen=True)
class AudioChunk:
    pcm: bytes
    pts_us: int


@dataclass(slots=True, frozen=True)
class ASREvent:
    type: Literal["vad.start", "vad.end", "partial", "final"]
    text: str = ""


class ASRClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float = 30.0,
        client: httpx.AsyncClient | None = None,
        connector: Any = websockets.connect,
    ) -> None:
        self.base_url = base_url
        self._timeout_s = timeout_s
        self._connector = connector
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=None, write=timeout_s, pool=5.0),
            trust_env=False,
        )

    async def stream(
        self,
        chunks: AsyncIterable[AudioChunk],
        *,
        session_id: str,
        sample_rate: int,
    ) -> AsyncIterator[ASREvent]:
        connection = None
        uploader: asyncio.Task[None] | None = None

        async def upload() -> None:
            assert connection is not None
            async for chunk in chunks:
                # Each WebSocket binary message contains one self-delimiting PCM record.
                record = (
                    chunk.pts_us.to_bytes(8, "big")
                    + len(chunk.pcm).to_bytes(4, "big")
                    + chunk.pcm
                )
                await connection.send(record)
            await connection.send(json.dumps({"type": "input.end"}))

        try:
            query = urlencode(
                {"session_id": session_id, "sample_rate": sample_rate, "format": "s16le"}
            )
            connection = await self._connector(
                f"{_websocket_endpoint(self.base_url, '/v1/asr/stream')}?{query}",
                ping_interval=None,
                open_timeout=min(5.0, self._timeout_s),
                close_timeout=5.0,
                max_size=1024 * 1024,
            )
            uploader = asyncio.create_task(upload(), name=f"asr-upload:{session_id}")
            async for message in connection:
                if isinstance(message, bytes):
                    message = message.decode("utf-8")
                try:
                    data = json.loads(message)
                except json.JSONDecodeError as exc:
                    raise ServiceError(
                        "asr", f"invalid WebSocket JSON: {exc}", retryable=False
                    ) from exc
                if not isinstance(data, dict):
                    raise ServiceError("asr", "WebSocket data must be an object", retryable=False)
                raw_type = str(data.get("type", ""))
                kind = {
                    "asr.partial": "partial",
                    "asr.final": "final",
                    "vad.start": "vad.start",
                    "vad.end": "vad.end",
                }.get(raw_type, raw_type)
                if kind not in {"partial", "final", "vad.start", "vad.end"}:
                    continue
                yield ASREvent(type=kind, text=str(data.get("text", "")))  # type: ignore[arg-type]
        except ServiceError:
            raise
        except (OSError, TimeoutError, UnicodeDecodeError, websockets.WebSocketException) as exc:
            raise ServiceError("asr", str(exc)) from exc
        finally:
            if uploader is not None:
                uploader.cancel()
                await asyncio.gather(uploader, return_exceptions=True)
            if connection is not None:
                await connection.close()

    async def abort(self, session_id: str) -> None:
        try:
            await self._client.post(
                endpoint(self.base_url, "/v1/abort"), json={"sessionId": session_id}
            )
        except httpx.HTTPError:
            pass

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()


def _websocket_endpoint(base: str, path: str) -> str:
    url = endpoint(base, path)
    if url.startswith("https://"):
        return f"wss://{url.removeprefix('https://')}"
    if url.startswith("http://"):
        return f"ws://{url.removeprefix('http://')}"
    if url.startswith(("ws://", "wss://")):
        return url
    raise ValueError(f"unsupported ASR endpoint scheme: {base}")
