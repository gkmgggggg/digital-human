from __future__ import annotations

from collections.abc import AsyncIterator, Sequence

import httpx

from .common import ServiceError, check_response, endpoint, iter_sse_json


class LLMClient:
    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        reasoning_effort: str = "",
        timeout_s: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url
        self.model = model
        self.reasoning_effort = reasoning_effort.strip()
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=timeout_s, trust_env=False)

    async def stream(
        self,
        messages: Sequence[dict[str, str]],
        *,
        session_id: str,
        utterance_id: str,
        max_chars: int,
    ) -> AsyncIterator[str]:
        payload = {
            "model": self.model,
            "messages": list(messages),
            "stream": True,
            "max_tokens": max(64, max_chars * 2),
            "metadata": {"sessionId": session_id, "utteranceId": utterance_id},
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        try:
            async with self._client.stream(
                "POST",
                endpoint(self.base_url, "/chat/completions"),
                json=payload,
                headers={"accept": "text/event-stream"},
            ) as response:
                await check_response(response, "llm")
                async for _, data in iter_sse_json(response, "llm"):
                    if not isinstance(data, dict):
                        continue
                    choices = data.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta", {}).get("content")
                    if delta:
                        yield str(delta)
        except ServiceError:
            raise
        except (httpx.HTTPError, TimeoutError) as exc:
            raise ServiceError("llm", str(exc)) from exc

    async def abort(self, session_id: str, utterance_id: str) -> None:
        try:
            await self._client.post(
                endpoint(self.base_url, "/abort"),
                json={"sessionId": session_id, "utteranceId": utterance_id},
            )
        except httpx.HTTPError:
            pass

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()
