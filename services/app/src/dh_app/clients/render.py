from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import websockets

from ..media.framing import HEADER_SIZE, MAX_PAYLOAD, FrameType, decode
from .common import ServiceError, endpoint


@dataclass(slots=True, frozen=True)
class RenderFrame:
    type: FrameType
    pts_us: int
    payload: bytes


class RenderClient:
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
        self._client = client or httpx.AsyncClient(timeout=timeout_s, trust_env=False)

    async def stream(
        self,
        audio: AsyncIterable[bytes],
        *,
        avatar_id: str,
        session_id: str,
        utterance_id: str,
        sample_rate: int,
    ) -> AsyncIterator[RenderFrame]:
        connection = None
        uploader: asyncio.Task[None] | None = None

        async def upload() -> None:
            assert connection is not None
            async for chunk in audio:
                if chunk:
                    await connection.send(chunk)
            await connection.send(json.dumps({"type": "input.end"}))

        try:
            query = urlencode(
                {
                    "avatar_id": avatar_id,
                    "session_id": session_id,
                    "utterance_id": utterance_id,
                    "sample_rate": sample_rate,
                    "format": "s16le",
                }
            )
            connection = await self._connector(
                f"{_websocket_endpoint(self.base_url, '/v1/render/stream')}?{query}",
                ping_interval=None,
                open_timeout=min(5.0, self._timeout_s),
                close_timeout=5.0,
                max_size=MAX_PAYLOAD + HEADER_SIZE,
            )
            uploader = asyncio.create_task(upload(), name=f"render-upload:{utterance_id}")
            buf = bytearray()
            async for message in connection:
                if isinstance(message, str):
                    continue
                buf.extend(message)
                while len(buf) >= HEADER_SIZE:
                    length = int.from_bytes(buf[9:13], "big")
                    if length > MAX_PAYLOAD:
                        raise ServiceError(
                            "render", f"frame payload too large: {length}", retryable=False
                        )
                    total = HEADER_SIZE + length
                    if len(buf) < total:
                        break
                    frame = decode(bytes(buf[:total]))
                    del buf[:total]
                    if frame.type not in {
                        FrameType.VIDEO_CONFIG,
                        FrameType.VIDEO_KEY,
                        FrameType.VIDEO_DELTA,
                    }:
                        continue
                    yield RenderFrame(frame.type, frame.pts_us, frame.payload)
            if buf:
                raise ServiceError("render", "truncated media frame", retryable=False)
            if uploader is not None:
                if not uploader.done():
                    raise ServiceError("render", "stream closed before input ended")
                await uploader
        except ServiceError:
            raise
        except (OSError, TimeoutError, websockets.WebSocketException) as exc:
            raise ServiceError("render", str(exc)) from exc
        finally:
            if uploader is not None:
                uploader.cancel()
                await asyncio.gather(uploader, return_exceptions=True)
            if connection is not None:
                await connection.close()

    async def abort(self, session_id: str, utterance_id: str) -> None:
        try:
            await self._client.post(
                endpoint(self.base_url, "/v1/abort"),
                json={"sessionId": session_id, "utteranceId": utterance_id},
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
    raise ValueError(f"unsupported render endpoint scheme: {base}")
