import asyncio
import json

import httpx

from dh_app.clients.asr import ASRClient, AudioChunk
from dh_app.clients.llm import LLMClient
from dh_app.clients.render import RenderClient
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


async def test_llm_client_filters_inline_thinking_across_deltas():
    def handler(request: httpx.Request):
        return httpx.Response(
            200,
            content=(
                'data: {"choices":[{"delta":{"content":"<thi"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"nk>先分析。"}}]}\n\n'
                'data: {"choices":[{"delta":{"reasoning_content":"结构化思考"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"再判断</think>你"}}]}\n\n'
                'data: {"choices":[{"delta":{"content":"好"}}]}\n\n'
                "data: [DONE]\n\n"
            ).encode(),
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = LLMClient("http://llm/v1", "mock", client=http)
    out = [
        delta
        async for delta in client.stream(
            [{"role": "user", "content": "hi"}],
            session_id="s1",
            utterance_id="u1",
            max_chars=120,
        )
    ]
    assert "".join(out) == "你好"
    await http.aclose()


async def test_tts_and_render_clients_parse_binary_streams():
    media = (
        Frame(FrameType.VIDEO_CONFIG, 0, b"cfg").encode()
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

        def __aiter__(self):
            return self.results()

        async def results(self):
            await self.audio_ready.wait()
            yield media[:10]
            yield media[10:]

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

    async def audio():
        yield pcm

    frames = [
        frame
        async for frame in render.stream(
            audio(),
            avatar_id="a1",
            session_id="s1",
            utterance_id="u1",
            sample_rate=24000,
        )
    ]
    assert [(frame.type, frame.payload) for frame in frames] == [
        (FrameType.VIDEO_CONFIG, b"cfg"),
        (FrameType.VIDEO_KEY, b"idr"),
    ]
    assert connection.sent == [b"\x00\x01\x02\x03", '{"type": "input.end"}']
    assert seen["url"].startswith("ws://render/v1/render/stream?")
    assert connection.closed is True
    await http.aclose()
