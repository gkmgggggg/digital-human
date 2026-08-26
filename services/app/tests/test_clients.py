import json

import httpx

from dh_app.clients.asr import ASRClient, AudioChunk
from dh_app.clients.llm import LLMClient
from dh_app.clients.render import RenderClient
from dh_app.clients.tts import TTSClient
from dh_app.media.framing import Frame, FrameType


async def test_asr_client_uploads_framed_pcm_and_parses_sse():
    seen = {}

    async def handler(request: httpx.Request):
        seen["body"] = await request.aread()
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=(
                'event: vad.start\ndata: {"type":"vad.start"}\n\n'
                'data: {"type":"asr.partial","text":"ni"}\n\n'
                'data: {"type":"asr.final","text":"你好"}\n\n'
            ).encode(),
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ASRClient("http://asr", client=http)

    async def audio():
        yield AudioChunk(b"\x01\x02", 20_000)

    events = [event async for event in client.stream(audio(), session_id="s1", sample_rate=16000)]
    assert [event.type for event in events] == ["vad.start", "partial", "final"]
    assert events[-1].text == "你好"
    assert seen["body"] == (20_000).to_bytes(8, "big") + (2).to_bytes(4, "big") + b"\x01\x02"
    await http.aclose()


async def test_llm_client_parses_openai_stream():
    def handler(request: httpx.Request):
        assert request.url.path == "/v1/chat/completions"
        assert json.loads(request.content)["reasoning_effort"] == "none"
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


async def test_tts_and_render_clients_parse_binary_streams():
    media = (
        Frame(FrameType.VIDEO_CONFIG, 0, b"cfg").encode()
        + Frame(FrameType.VIDEO_KEY, 10_000, b"idr").encode()
    )

    async def handler(request: httpx.Request):
        if request.url.path == "/v1/tts/stream":
            return httpx.Response(200, content=b"\x00\x01\x02\x03")
        assert request.url.path == "/v1/render/stream"
        assert await request.aread() == b"\x00\x01\x02\x03"
        return httpx.Response(200, content=media)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tts = TTSClient("http://speech", client=http)
    render = RenderClient("http://render", client=http)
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
    await http.aclose()
