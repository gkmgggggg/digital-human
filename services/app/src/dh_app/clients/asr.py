from __future__ import annotations

from collections.abc import AsyncIterable, AsyncIterator
from dataclasses import dataclass
from typing import Literal

import httpx

from .common import ServiceError, check_response, endpoint, iter_sse_json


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
    ) -> None:
        self.base_url = base_url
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
        async def body() -> AsyncIterator[bytes]:
            async for chunk in chunks:
                # Each HTTP body record is self-delimiting: pts_us + payload length + PCM.
                yield chunk.pts_us.to_bytes(8, "big") + len(chunk.pcm).to_bytes(4, "big") + chunk.pcm

        try:
            async with self._client.stream(
                "POST",
                endpoint(self.base_url, "/v1/asr/stream"),
                params={"session_id": session_id, "sample_rate": sample_rate, "format": "s16le"},
                headers={"content-type": "application/x-dh-pcm-stream", "accept": "text/event-stream"},
                content=body(),
            ) as response:
                await check_response(response, "asr")
                async for event_name, data in iter_sse_json(response, "asr"):
                    if not isinstance(data, dict):
                        raise ServiceError("asr", "SSE data must be an object", retryable=False)
                    raw_type = str(data.get("type") or event_name)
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
        except (httpx.HTTPError, TimeoutError) as exc:
            raise ServiceError("asr", str(exc)) from exc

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
