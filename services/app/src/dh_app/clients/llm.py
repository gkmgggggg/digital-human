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
        enable_thinking: bool = False,
        reasoning_effort: str = "",
        timeout_s: float = 30.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = base_url
        self.model = model
        self.enable_thinking = enable_thinking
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
            "chat_template_kwargs": {"enable_thinking": self.enable_thinking},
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
                thinking_filter = _ThinkingContentFilter()
                async for _, data in iter_sse_json(response, "llm"):
                    if not isinstance(data, dict):
                        continue
                    choices = data.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta", {}).get("content")
                    if delta:
                        visible = thinking_filter.feed(str(delta))
                        if visible:
                            yield visible
                tail = thinking_filter.flush()
                if tail:
                    yield tail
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


class _ThinkingContentFilter:
    """Remove raw ``<think>...</think>`` blocks across streaming delta boundaries.

    Structured ``reasoning_content`` is already ignored by :class:`LLMClient`. This
    filter is a defensive fallback for servers that return Qwen reasoning inline in
    ``content`` instead of exposing a separate reasoning field.
    """

    _OPEN = "<think>"
    _CLOSE = "</think>"

    def __init__(self) -> None:
        self._buffer = ""
        self._in_thinking = False

    def feed(self, delta: str) -> str:
        self._buffer += delta
        visible: list[str] = []

        while self._buffer:
            marker = self._CLOSE if self._in_thinking else self._OPEN
            marker_at = self._buffer.find(marker)
            if marker_at >= 0:
                if not self._in_thinking:
                    visible.append(self._buffer[:marker_at])
                self._buffer = self._buffer[marker_at + len(marker) :]
                self._in_thinking = not self._in_thinking
                continue

            retained = self._partial_marker_length(marker)
            safe_end = len(self._buffer) - retained
            if safe_end:
                if not self._in_thinking:
                    visible.append(self._buffer[:safe_end])
                self._buffer = self._buffer[safe_end:]
            break

        return "".join(visible)

    def flush(self) -> str:
        visible = "" if self._in_thinking else self._buffer
        self._buffer = ""
        return visible

    def _partial_marker_length(self, marker: str) -> int:
        max_length = min(len(self._buffer), len(marker) - 1)
        for length in range(max_length, 0, -1):
            if self._buffer.endswith(marker[:length]):
                return length
        return 0
