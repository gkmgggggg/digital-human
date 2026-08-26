import asyncio
import json
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from dh_asr.config import Settings
from dh_asr.main import StreamRegistry, _bridge_stream, _load_hotwords, create_app


def settings() -> Settings:
    return Settings(
        backend_ws_url="ws://backend:10095",
        hotwords_path="",
        max_record_bytes=1024,
        backend_open_timeout_s=1,
        backend_close_timeout_s=1,
        vad_frame_ms=20,
        vad_start_frames=2,
        vad_end_frames=2,
        vad_rms_threshold=500,
        vad_peak_threshold=1000,
    )


def test_health_and_request_validation():
    client = TestClient(create_app(settings()))
    assert client.get("/health").json()["status"] == "ok"
    response = client.post(
        "/v1/asr/stream?session_id=s1&sample_rate=8000&format=s16le",
        headers={"content-type": "application/x-dh-pcm-stream"},
    )
    assert response.status_code == 400
    response = client.post(
        "/v1/asr/stream?session_id=s1&sample_rate=16000&format=wav",
        headers={"content-type": "application/x-dh-pcm-stream"},
    )
    assert response.status_code == 400


def test_duplex_endpoint_does_not_steal_request_body_chunks():
    class Connection:
        def __init__(self):
            self.sent = []
            self.ready = asyncio.Event()

        async def send(self, message):
            self.sent.append(message)
            if isinstance(message, str) and json.loads(message).get("is_end"):
                self.ready.set()

        async def close(self, **_kwargs):
            pass

        def __aiter__(self):
            return self.results()

        async def results(self):
            await self.ready.wait()
            yield json.dumps({"mode": "2pass-offline", "text": "你好"})
            yield json.dumps({"is_end": True})

    connection = Connection()

    async def connector(*_args, **_kwargs):
        return connection

    client = TestClient(create_app(settings(), connector=connector))
    pcm = (0).to_bytes(8, "big") + (4).to_bytes(4, "big") + b"\x01\x00\x02\x00"
    response = client.post(
        "/v1/asr/stream?session_id=s1&sample_rate=16000&format=s16le",
        headers={"content-type": "application/x-dh-pcm-stream"},
        content=pcm,
    )
    assert response.status_code == 200
    assert '"type":"asr.final"' in response.text
    assert connection.sent[1] == b"\x01\x00\x02\x00"


def test_hotwords_file_is_loaded_per_stream(tmp_path):
    path = tmp_path / "hotwords.txt"
    path.write_text("# comment\n数字人 20\ninvalid\n产品 A 15\n", encoding="utf-8")
    assert json.loads(_load_hotwords(str(path))) == {"数字人": 20, "产品 A": 15}


async def test_abort_closes_active_backend_connection():
    registry = StreamRegistry()
    connection = AsyncMock()
    from dh_asr.main import ActiveStream

    stream = ActiveStream(connection=connection, aborted=__import__("asyncio").Event())
    await registry.register("s1", stream)
    assert await registry.abort("s1") is True
    assert stream.aborted.is_set()
    connection.close.assert_awaited_once()
    await registry.unregister("s1", stream)
    assert await registry.abort("s1") is False


async def test_bridge_stream_maps_backend_results_and_closes_connection():
    pcm = (20_000).to_bytes(8, "big") + (4).to_bytes(4, "big") + b"\x00\x00\x00\x00"

    class Request:
        async def stream(self):
            yield pcm[:7]
            yield pcm[7:]

    class Connection:
        def __init__(self):
            self.sent = []
            self.closed = False
            self.ready = asyncio.Event()

        async def send(self, message):
            self.sent.append(message)
            if isinstance(message, str) and json.loads(message).get("is_end"):
                self.ready.set()

        async def close(self, **_kwargs):
            self.closed = True

        def __aiter__(self):
            return self.results()

        async def results(self):
            await self.ready.wait()
            yield json.dumps({"mode": "2pass-online", "text": "你"})
            yield json.dumps({"mode": "2pass-offline", "text": "你好"})
            yield json.dumps({"is_end": True, "is_final": True})

    connection = Connection()

    async def connector(*_args, **_kwargs):
        return connection

    registry = StreamRegistry()
    output = b"".join(
        [
            chunk
            async for chunk in _bridge_stream(
                Request(),
                session_id="s1",
                sample_rate=16000,
                settings=settings(),
                registry=registry,
                connector=connector,
            )
        ]
    )
    assert b'"type":"asr.partial"' in output
    assert '"text":"你好"'.encode() in output
    assert connection.sent[1] == b"\x00\x00\x00\x00"
    assert connection.closed is True
    assert registry.count == 0
