import asyncio
import json

import httpx
import pytest
import websockets
from anyio import CancelScope
from websockets.frames import Close

from dh_app.clients.asr import ASRClient, AudioChunk
from dh_app.clients.common import ServiceError
from dh_app.clients.llm import LLMClient
from dh_app.clients.render import RenderClient, RenderFrame, RenderSpeechEnded
from dh_app.clients.tts import TTSClient
from dh_app.media.framing import Frame, FrameType


async def test_asr_client_streams_pcm_and_receives_events_full_duplex():
    class Connection:
        def __init__(self):
            self.sent = []
            self.audio_ready = asyncio.Event()
            self.closed = False

        async def send(self, message):
            self.sent.append(message)
            if isinstance(message, bytes):
                self.audio_ready.set()

        async def close(self):
            self.closed = True

        def __aiter__(self):
            return self.results()

        async def results(self):
            await self.audio_ready.wait()
            yield '{"type":"vad.start"}'
            yield '{"type":"asr.partial","text":"ni"}'
            yield '{"type":"asr.final","text":"你好"}'

    connection = Connection()
    seen = {}

    async def connector(url, **kwargs):
        seen["url"] = url
        seen["kwargs"] = kwargs
        return connection

    client = ASRClient("http://asr", connector=connector)

    async def audio():
        yield AudioChunk(b"\x01\x02", 20_000)
        await asyncio.Event().wait()

    events = [event async for event in client.stream(audio(), session_id="s1", sample_rate=16000)]
    assert [event.type for event in events] == ["vad.start", "partial", "final"]
    assert events[-1].text == "你好"
    assert connection.sent == [
        (20_000).to_bytes(8, "big") + (2).to_bytes(4, "big") + b"\x01\x02"
    ]
    assert seen["url"] == "ws://asr/v1/asr/stream?session_id=s1&sample_rate=16000&format=s16le"
    assert connection.closed is True
    await client.close()


async def test_llm_client_parses_openai_stream():
    def handler(request: httpx.Request):
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        assert payload["reasoning_effort"] == "none"
        assert payload["chat_template_kwargs"] == {"enable_thinking": False}
        assert payload["messages"][0]["role"] == "system"
        assert "不得超过 120 个字符" in payload["messages"][0]["content"]
        assert "不要输出 emoji" in payload["messages"][0]["content"]
        assert payload["messages"][1] == {"role": "user", "content": "hi"}
        return httpx.Response(
            200,
            content=(
                'data: {"choices":[{"delta":{"content":"你"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"好"}}]}\n\n'
                "data: [DONE]\n\n"
            ).encode(),
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = LLMClient("http://llm/v1", "mock", reasoning_effort="none", client=http)
    out = [
        delta
        async for delta in client.stream(
            [{"role": "user", "content": "hi"}],
            session_id="s1",
            utterance_id="u1",
            max_chars=120,
        )
    ]
    assert out == ["你", "好"]
    await http.aclose()


async def test_llm_client_appends_speech_constraints_to_existing_system_prompt():
    original_messages = [
        {"role": "system", "content": "你是产品顾问。"},
        {"role": "user", "content": "介绍一下产品"},
    ]

    def handler(request: httpx.Request):
        payload = json.loads(request.content)
        system_prompt = payload["messages"][0]["content"]
        assert system_prompt.startswith("你是产品顾问。")
        assert "不得超过 80 个字符" in system_prompt
        assert "TTS 难以合成" in system_prompt
        return httpx.Response(200, content=b"data: [DONE]\n\n")

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = LLMClient("http://llm/v1", "mock", client=http)
    out = [
        delta
        async for delta in client.stream(
            original_messages,
            session_id="s1",
            utterance_id="u1",
            max_chars=80,
        )
    ]
    assert out == []
    assert original_messages[0]["content"] == "你是产品顾问。"
    await http.aclose()


async def test_llm_client_sends_no_length_constraints_when_max_chars_is_none():
    """自测探针路径：不注入口播约束、不发 max_tokens。"""
    seen: dict = {}

    def handler(request: httpx.Request):
        payload = json.loads(request.content)
        seen["payload"] = payload
        return httpx.Response(200, content=b"data: [DONE]\n\n")

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = LLMClient("http://llm/v1", "mock", client=http)
    async for _ in client.stream(
        [{"role": "system", "content": "你是助手"}, {"role": "user", "content": "hi"}],
        session_id="s1",
        utterance_id="u1",
        max_chars=None,
    ):
        pass
    assert "max_tokens" not in seen["payload"]
    assert seen["payload"]["messages"][0]["content"] == "你是助手"
    await http.aclose()


async def test_llm_client_budgets_tokens_by_hard_limit():
    """token 预算跟随硬截断，否则模型刚超软目标就被 max_tokens 掐断。"""
    seen: dict = {}

    def handler(request: httpx.Request):
        payload = json.loads(request.content)
        seen["max_tokens"] = payload["max_tokens"]
        seen["system"] = payload["messages"][0]["content"]
        return httpx.Response(200, content=b"data: [DONE]\n\n")

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = LLMClient("http://llm/v1", "mock", client=http)
    async for _ in client.stream(
        [{"role": "user", "content": "hi"}],
        session_id="s1",
        utterance_id="u1",
        max_chars=120,
        hard_limit_chars=180,
    ):
        pass
    assert seen["max_tokens"] == 360
    # 提示词里的软目标不受硬上限影响
    assert "不得超过 120 个字符" in seen["system"]
    await http.aclose()


async def test_tts_and_render_clients_parse_binary_streams():
    media = (
        Frame(FrameType.VIDEO_CONFIG, 0, b"cfg").encode()
        + Frame(FrameType.AUDIO, 10_000, b"\x00\x01\x02\x03").encode()
        + Frame(FrameType.VIDEO_KEY, 10_000, b"idr").encode()
    )

    async def handler(request: httpx.Request):
        assert request.url.path == "/v1/tts/stream"
        return httpx.Response(200, content=b"\x00\x01\x02\x03")

    class Connection:
        def __init__(self):
            self.sent = []
            self.audio_ready = asyncio.Event()
            self.closed = False

        async def send(self, message):
            self.sent.append(message)
            if isinstance(message, bytes):
                self.audio_ready.set()

        async def close(self):
            self.closed = True

        async def recv(self):
            return '{"type":"session.ready"}'

        async def wait_closed(self):
            return None

        def __aiter__(self):
            return self.results()

        async def results(self):
            await self.audio_ready.wait()
            yield media[:10]
            yield media[10:]
            yield '{"type":"speech.ended","utteranceId":"u1","finalPtsUs":20000}'

    connection = Connection()
    seen = {}

    async def connector(url, **kwargs):
        seen["url"] = url
        return connection

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tts = TTSClient("http://speech", client=http)
    render = RenderClient("http://render", client=http, connector=connector)
    pcm = b"".join(
        [
            chunk
            async for chunk in tts.stream(
                "你好",
                voice_id="v1",
                session_id="s1",
                utterance_id="u1",
                sample_rate=24000,
            )
        ]
    )

    stream = await render.open_session(
        avatar_id="a1", session_id="s1", sample_rate=24000
    )
    await stream.start_speech("u1")
    await stream.send_audio(pcm)
    await stream.end_speech("u1")
    events = [event async for event in stream.events()]
    frames = [event for event in events if isinstance(event, RenderFrame)]
    assert [(frame.type, frame.payload) for frame in frames] == [
        (FrameType.VIDEO_CONFIG, b"cfg"),
        (FrameType.AUDIO, b"\x00\x01\x02\x03"),
        (FrameType.VIDEO_KEY, b"idr"),
    ]
    ended = next(event for event in events if isinstance(event, RenderSpeechEnded))
    assert (ended.utterance_id, ended.final_pts_us) == ("u1", 20_000)
    controls = [json.loads(item) for item in connection.sent if isinstance(item, str)]
    assert controls == [
        {"type": "speech.start", "utteranceId": "u1"},
        {"type": "speech.end", "utteranceId": "u1"},
    ]
    assert [item for item in connection.sent if isinstance(item, bytes)] == [pcm]
    assert seen["url"].startswith("ws://render/v1/render/stream?")
    await stream.close()
    assert connection.closed is True
    await http.aclose()


async def test_render_interrupt_waits_for_stream_ack():
    class Connection:
        def __init__(self):
            self.incoming = asyncio.Queue()
            self.closed = False

        async def recv(self):
            return '{"type":"session.ready"}'

        async def wait_closed(self):
            return None

        async def send(self, message):
            if isinstance(message, str):
                payload = json.loads(message)
                if payload["type"] == "speech.interrupt":
                    await self.incoming.put(
                        json.dumps(
                            {
                                "type": "speech.interrupted",
                                "utteranceId": payload["utteranceId"],
                                "interrupted": True,
                            }
                        )
                    )

        async def close(self):
            self.closed = True
            await self.incoming.put(None)

        def __aiter__(self):
            return self.results()

        async def results(self):
            while True:
                item = await self.incoming.get()
                if item is None:
                    return
                yield item

    connection = Connection()

    async def connector(_url, **_kwargs):
        return connection

    client = RenderClient("http://render", connector=connector)
    stream = await client.open_session(
        avatar_id="a1", session_id="s1", sample_rate=24000
    )
    reader = asyncio.create_task(anext(stream.events(), None))
    assert await stream.interrupt("u1") is True
    await stream.close()
    await reader
    await client.close()


async def test_render_close_waits_for_downstream_capacity_release():
    """主动 WS close 会提前完成握手，必须先等服务端清理后的关闭。"""
    from websockets.asyncio.server import serve

    cleanup_started = asyncio.Event()
    allow_cleanup = asyncio.Event()
    capacity = asyncio.Semaphore(1)

    async def handler(connection):
        assert not capacity.locked(), "上次自测仍占着 FlashHead 的唯一名额"
        async with capacity:
            await connection.send('{"type":"session.ready"}')
            assert json.loads(await connection.recv()) == {"type": "session.end"}
            cleanup_started.set()
            await allow_cleanup.wait()
        await connection.close()

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        waiting_for_close = asyncio.Event()

        class ObservedConnection:
            def __init__(self, connection):
                self.connection = connection

            async def recv(self):
                return await self.connection.recv()

            async def send(self, message):
                await self.connection.send(message)

            async def wait_closed(self):
                waiting_for_close.set()
                await self.connection.wait_closed()

            async def close(self):
                await self.connection.close()

        async def connector(url, **kwargs):
            return ObservedConnection(await websockets.connect(url, **kwargs))

        client = RenderClient(f"http://127.0.0.1:{port}", connector=connector)
        try:
            stream = await client.open_session(
                avatar_id="a1", session_id="s1", sample_rate=24000
            )
            closing = asyncio.create_task(stream.close())
            try:
                await asyncio.wait_for(cleanup_started.wait(), timeout=1)
                assert capacity.locked()
                # 使用事件控制清理进度，不依赖实际线程回收时间。
                observing = asyncio.create_task(waiting_for_close.wait())
                try:
                    await asyncio.wait({closing, observing}, return_when=asyncio.FIRST_COMPLETED)
                    assert observing.done()
                finally:
                    observing.cancel()
                    await asyncio.gather(observing, return_exceptions=True)
                assert not closing.done()
            finally:
                allow_cleanup.set()
                await closing
            assert not capacity.locked()
            rerun = await client.open_session(
                avatar_id="a1", session_id="s2", sample_rate=24000
            )
            await rerun.close()
        finally:
            allow_cleanup.set()
            await client.close()


async def test_render_close_timeout_forces_connection_shutdown():
    from dh_app.clients.render import RenderSessionStream

    class Connection:
        closed = False

        async def send(self, _message):
            return None

        async def wait_closed(self):
            raise TimeoutError("downstream cleanup stalled")

        async def close(self):
            self.closed = True

    connection = Connection()
    released = []
    stream = RenderSessionStream(connection, on_close=released.append)
    await stream.close()
    await stream.close()
    assert connection.closed
    assert released == [stream]


@pytest.mark.parametrize("cancel_scope", [False, True])
async def test_render_cancelled_readiness_closes_unowned_connection(cancel_scope):
    waiting = asyncio.Event()

    class Connection:
        closed = False
        session_ended = False
        resources_released = False

        async def recv(self):
            waiting.set()
            await asyncio.Event().wait()

        async def send(self, message):
            assert json.loads(message) == {"type": "session.end"}
            self.session_ended = True

        async def wait_closed(self):
            await asyncio.sleep(0)
            self.resources_released = True

        async def close(self):
            await asyncio.sleep(0)  # anyio 的取消作用域会在这里再次取消，清理需要 shield。
            self.closed = True

    connection = Connection()

    async def connector(_url, **_kwargs):
        return connection

    client = RenderClient("http://render", connector=connector)
    try:
        if cancel_scope:
            with CancelScope() as scope:
                async def cancel():
                    await waiting.wait()
                    scope.cancel()

                cancelling = asyncio.create_task(cancel())
                try:
                    await client.open_session(
                        avatar_id="a1", session_id="s1", sample_rate=24000
                    )
                finally:
                    await cancelling
        else:
            opening = asyncio.create_task(client.open_session(
                avatar_id="a1", session_id="s1", sample_rate=24000
            ))
            await waiting.wait()
            opening.cancel()
            with pytest.raises(asyncio.CancelledError):
                await opening
        assert connection.closed
        assert connection.session_ended
        assert connection.resources_released
        assert not client._sessions
    finally:
        await client.close()


@pytest.mark.parametrize(
    ("code", "reason", "capacity_error"),
    [(1013, "render capacity exhausted", True), (1011, "inference failed", False)],
)
async def test_render_readiness_failure_is_actionable_and_closes_connection(
    code, reason, capacity_error
):
    class Connection:
        closed = False

        async def recv(self):
            close = Close(code, reason)
            raise websockets.ConnectionClosedError(close, close, True)

        async def send(self, _message):
            close = Close(code, reason)
            raise websockets.ConnectionClosedError(close, close, True)

        async def close(self):
            self.closed = True

    connection = Connection()

    async def connector(_url, **_kwargs):
        return connection

    client = RenderClient("http://render", connector=connector)
    try:
        with pytest.raises(ServiceError) as exc:
            await client.open_session(avatar_id="a1", session_id="s1", sample_rate=24000)
        if capacity_error:
            assert "容量已满" in str(exc.value)
            assert "回收" in str(exc.value)
        else:
            assert reason in str(exc.value)
        assert exc.value.retryable is True
        assert connection.closed
        assert not client._sessions
    finally:
        await client.close()
