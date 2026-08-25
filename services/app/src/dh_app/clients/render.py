from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass

import httpx

from ..media.framing import HEADER_SIZE, MAX_PAYLOAD, FrameType, decode
from .common import ServiceError, check_response, endpoint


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
    ) -> None:
        self.base_url = base_url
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
        try:
            async with self._client.stream(
                "POST",
                endpoint(self.base_url, "/v1/render/stream"),
                params={
                    "avatar_id": avatar_id,
                    "session_id": session_id,
                    "utterance_id": utterance_id,
                    "sample_rate": sample_rate,
                    "format": "s16le",
                },
                headers={
                    "content-type": "application/octet-stream",
                    "accept": "application/x-dh-media-stream",
                },
                content=audio,
            ) as response:
                await check_response(response, "render")
                buf = bytearray()
                async for chunk in response.aiter_bytes():
                    buf.extend(chunk)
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
        except ServiceError:
            raise
        except (httpx.HTTPError, TimeoutError) as exc:
            raise ServiceError("render", str(exc)) from exc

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
