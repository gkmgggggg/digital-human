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
        max_chars: int | None,
        hard_limit_chars: int | None = None,
    ) -> AsyncIterator[str]:
        """max_chars 为 None 时不做任何长度约束，供自测探针观察模型原始输出。"""
        payload: dict = {
            "model": self.model,
            "messages": list(messages),
            "stream": True,
            "chat_template_kwargs": {"enable_thinking": self.enable_thinking},
            "metadata": {"sessionId": session_id, "utteranceId": utterance_id},
        }
        if max_chars:
            payload["messages"] = _with_speech_output_constraints(messages, max_chars)
            # max_chars 是写进提示词的软目标，hard_limit_chars 是调用方实际会截断的位置。
            # token 预算按后者给，否则模型刚超出软目标就被 max_tokens 掐断，冗余形同虚设。
            budget_chars = max(max_chars, hard_limit_chars or max_chars)
            payload["max_tokens"] = max(64, budget_chars * 2)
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


def _with_speech_output_constraints(
    messages: Sequence[dict[str, str]], max_chars: int
) -> list[dict[str, str]]:
    """Add generation guidance for short, directly speakable replies."""
    constraint = (
        "语音回复必须遵守以下要求："
        f"总长度不得超过 {max_chars} 个字符（含标点）；"
        "只输出适合直接朗读的自然语言；"
        "不要输出 emoji、颜文字、Markdown、列表符号、代码、网址或其他 TTS 难以合成的内容。"
    )
    constrained = [message.copy() for message in messages]
    for index, message in enumerate(constrained):
        if message.get("role") == "system":
            content = message.get("content", "").rstrip()
            constrained[index]["content"] = f"{content}\n\n{constraint}" if content else constraint
            break
    else:
        constrained.insert(0, {"role": "system", "content": constraint})
    return constrained
