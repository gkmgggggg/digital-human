from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx


class ServiceError(RuntimeError):
    """A downstream inference service failed or returned an invalid stream."""

    def __init__(self, service: str, message: str, *, retryable: bool = True) -> None:
        super().__init__(f"{service}: {message}")
        self.service = service
        self.retryable = retryable


def endpoint(base: str, path: str) -> str:
    return f"{base.rstrip('/')}/{path.lstrip('/')}"


async def iter_sse_json(response: httpx.Response, service: str) -> AsyncIterator[tuple[str, Any]]:
    """Parse an SSE response without relying on HTTP chunk boundaries."""
    event = "message"
    data_lines: list[str] = []

    async for line in response.aiter_lines():
        if line == "":
            if data_lines:
                raw = "\n".join(data_lines)
                data_lines.clear()
                if raw == "[DONE]":
                    return
                try:
                    yield event, json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise ServiceError(service, f"invalid SSE JSON: {exc}", retryable=False) from exc
            event = "message"
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if field == "event":
            event = value
        elif field == "data":
            data_lines.append(value)

    if data_lines:
        raw = "\n".join(data_lines)
        if raw != "[DONE]":
            try:
                yield event, json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ServiceError(service, f"invalid SSE JSON: {exc}", retryable=False) from exc


async def check_response(response: httpx.Response, service: str) -> None:
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        body = (await response.aread()).decode(errors="replace")[:300]
        retryable = response.status_code >= 500 or response.status_code == 429
        raise ServiceError(
            service,
            f"HTTP {response.status_code}: {body}",
            retryable=retryable,
        ) from exc
