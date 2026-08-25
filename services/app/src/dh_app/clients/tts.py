from __future__ import annotations

from collections.abc import AsyncIterator

import httpx

from .common import ServiceError, check_response, endpoint


class TTSClient:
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
        text: str,
        *,
        voice_id: str,
        session_id: str,
        utterance_id: str,
        sample_rate: int,
    ) -> AsyncIterator[bytes]:
        try:
            async with self._client.stream(
                "POST",
                endpoint(self.base_url, "/v1/tts/stream"),
                json={
                    "text": text,
                    "voiceId": voice_id,
                    "sessionId": session_id,
                    "utteranceId": utterance_id,
                    "sampleRate": sample_rate,
                    "format": "s16le",
                },
                headers={"accept": "application/octet-stream"},
            ) as response:
                await check_response(response, "tts")
                async for chunk in response.aiter_bytes():
                    if chunk:
                        yield chunk
        except ServiceError:
            raise
        except (httpx.HTTPError, TimeoutError) as exc:
            raise ServiceError("tts", str(exc)) from exc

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
