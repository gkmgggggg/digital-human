from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
import websockets
from anyio import CancelScope

from ..media.framing import HEADER_SIZE, MAX_PAYLOAD, FrameType, decode
from .common import ServiceError, endpoint


@dataclass(slots=True, frozen=True)
class RenderFrame:
    type: FrameType
    pts_us: int
    payload: bytes


@dataclass(slots=True, frozen=True)
class RenderSpeechEnded:
    utterance_id: str
    final_pts_us: int


RenderEvent = RenderFrame | RenderSpeechEnded


class RenderCapacityError(ServiceError):
    def __init__(self) -> None:
        super().__init__(
            "render",
            "渲染服务并发容量已满，请等待上次自测资源回收后重试；"
            "如有该后端的对话会话，请先结束会话（待机也占用渲染名额）",
        )


class RenderSessionStream:
    def __init__(
        self,
        connection: Any,
        *,
        timeout_s: float = 30.0,
        on_close: Callable[[RenderSessionStream], None] | None = None,
    ) -> None:
        self._connection = connection
        self._on_close = on_close
        self._timeout_s = timeout_s
        self._send_lock = asyncio.Lock()
        self._interrupt_waiters: dict[str, asyncio.Future[bool]] = {}
        self._closed = False

    async def start_speech(self, utterance_id: str) -> None:
        await self._send_control("speech.start", utterance_id)

    async def send_audio(self, pcm: bytes) -> None:
        if not pcm:
            return
        async with self._send_lock:
            await self._connection.send(pcm)

    async def end_speech(self, utterance_id: str) -> None:
        await self._send_control("speech.end", utterance_id)

    async def interrupt(self, utterance_id: str) -> bool:
        loop = asyncio.get_running_loop()
        waiter = loop.create_future()
        self._interrupt_waiters[utterance_id] = waiter
        await self._send_control("speech.interrupt", utterance_id)
        try:
            return await waiter
        finally:
            self._interrupt_waiters.pop(utterance_id, None)

    async def events(self) -> AsyncIterator[RenderEvent]:
        buf = bytearray()
        try:
            async for message in self._connection:
                if isinstance(message, str):
                    if self._resolve_interrupt(message):
                        continue
                    event = self._parse_control(message)
                    if event is not None:
                        yield event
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
                    if frame.type in {
                        FrameType.AUDIO,
                        FrameType.VIDEO_CONFIG,
                        FrameType.VIDEO_KEY,
                        FrameType.VIDEO_DELTA,
                    }:
                        yield RenderFrame(frame.type, frame.pts_us, frame.payload)
            if buf:
                raise ServiceError("render", "truncated media frame", retryable=False)
        except ServiceError:
            raise
        except (OSError, TimeoutError, websockets.WebSocketException) as exc:
            raise ServiceError("render", str(exc)) from exc

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            try:
                # 服务端在释放模型线程与容量之后才关闭连接。主动先发 WS close
                # 只会完成握手，不能保证 FlashHead 的唯一名额已可供下一次使用。
                async with asyncio.timeout(self._timeout_s):
                    await self._send_control("session.end")
                    await self._connection.wait_closed()
            except (OSError, TimeoutError, websockets.WebSocketException):
                pass
        finally:
            with CancelScope(shield=True):
                try:
                    await self._connection.close()
                finally:
                    if self._on_close is not None:
                        self._on_close(self)

    def _resolve_interrupt(self, raw: str) -> bool:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return False
        if payload.get("type") != "speech.interrupted":
            return False
        utterance_id = payload.get("utteranceId")
        interrupted = payload.get("interrupted")
        if not isinstance(utterance_id, str) or not isinstance(interrupted, bool):
            raise ServiceError("render", "invalid speech.interrupted event", retryable=False)
        waiter = self._interrupt_waiters.get(utterance_id)
        if waiter is not None and not waiter.done():
            waiter.set_result(interrupted)
        return True

    async def _send_control(self, kind: str, utterance_id: str | None = None) -> None:
        payload: dict[str, str] = {"type": kind}
        if utterance_id is not None:
            payload["utteranceId"] = utterance_id
        async with self._send_lock:
            await self._connection.send(json.dumps(payload))

    @staticmethod
    def _parse_control(raw: str) -> RenderSpeechEnded | None:
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ServiceError("render", "invalid control event", retryable=False) from exc
        if payload.get("type") != "speech.ended":
            return None
        utterance_id = payload.get("utteranceId")
        final_pts_us = payload.get("finalPtsUs")
        if not isinstance(utterance_id, str) or not isinstance(final_pts_us, int):
            raise ServiceError("render", "invalid speech.ended event", retryable=False)
        return RenderSpeechEnded(utterance_id, final_pts_us)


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
        self._sessions: set[RenderSessionStream] = set()

    async def open_session(
        self,
        *,
        avatar_id: str,
        session_id: str,
        sample_rate: int,
    ) -> RenderSessionStream:
        query = urlencode(
            {
                "avatar_id": avatar_id,
                "session_id": session_id,
                "sample_rate": sample_rate,
                "format": "s16le",
            }
        )
        connection = None
        session_ready = False
        try:
            connection = await self._connector(
                f"{_websocket_endpoint(self.base_url, '/v1/render/stream')}?{query}",
                ping_interval=None,
                open_timeout=min(5.0, self._timeout_s),
                close_timeout=5.0,
                max_size=MAX_PAYLOAD + HEADER_SIZE,
            )
            ready = await asyncio.wait_for(connection.recv(), timeout=min(5.0, self._timeout_s))
            if not isinstance(ready, str) or json.loads(ready).get("type") != "session.ready":
                raise ServiceError("render", "render session did not become ready")
            session_ready = True
        except ServiceError:
            raise
        except (OSError, TimeoutError, websockets.WebSocketException) as exc:
            if (
                isinstance(exc, websockets.ConnectionClosed)
                and exc.rcvd is not None
                and exc.rcvd.code == 1013
                and exc.rcvd.reason == "render capacity exhausted"
            ):
                raise RenderCapacityError() from exc
            raise ServiceError("render", str(exc)) from exc
        except (json.JSONDecodeError, AttributeError) as exc:
            raise ServiceError("render", "invalid render session readiness event") from exc
        finally:
            # 取消可能发生在 WS 已连接但尚未 session.ready 的阶段，调用方还没有
            # stream 可供清理。失败、超时和取消都由这里关闭，避免持续占住渲染额度。
            if connection is not None and not session_ready:
                with CancelScope(shield=True):
                    with suppress(OSError, TimeoutError, websockets.WebSocketException):
                        await RenderSessionStream(connection, timeout_s=self._timeout_s).close()
        stream = RenderSessionStream(
            connection, timeout_s=self._timeout_s, on_close=self._sessions.discard
        )
        self._sessions.add(stream)
        return stream

    async def abort(self, session_id: str, utterance_id: str) -> None:
        try:
            await self._client.post(
                endpoint(self.base_url, "/v1/abort"),
                json={"sessionId": session_id, "utteranceId": utterance_id},
            )
        except httpx.HTTPError:
            pass

    async def close(self) -> None:
        sessions, self._sessions = self._sessions, set()
        await asyncio.gather(*(stream.close() for stream in sessions), return_exceptions=True)
        if self._owns_client:
            await self._client.aclose()


class RenderClientRouter:
    """Select one isolated render service for the session's avatar backend."""

    def __init__(self, clients: Mapping[str, Any]) -> None:
        if "musetalk" not in clients:
            raise ValueError("musetalk render client is required")
        self._clients = dict(clients)

    def for_backend(self, backend: str) -> Any:
        try:
            return self._clients[backend]
        except KeyError as exc:
            raise ServiceError(
                "render", f"render backend is not configured: {backend}", retryable=False
            ) from exc

    async def close(self) -> None:
        unique_clients = {id(client): client for client in self._clients.values()}
        await asyncio.gather(
            *(client.close() for client in unique_clients.values()),
            return_exceptions=True,
        )


def _websocket_endpoint(base: str, path: str) -> str:
    url = endpoint(base, path)
    if url.startswith("https://"):
        return f"wss://{url.removeprefix('https://')}"
    if url.startswith("http://"):
        return f"ws://{url.removeprefix('http://')}"
    if url.startswith(("ws://", "wss://")):
        return url
    raise ValueError(f"unsupported render endpoint scheme: {base}")
