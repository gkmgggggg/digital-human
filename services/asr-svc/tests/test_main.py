import asyncio
import json
import struct
from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dh_asr.config import Settings
from dh_asr.main import StreamRegistry, _load_hotwords, create_app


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
    with pytest.raises(WebSocketDisconnect) as invalid_rate, client.websocket_connect(
        "/v1/asr/stream?session_id=s1&sample_rate=8000&format=s16le"
    ):
        pass
    assert invalid_rate.value.code == 1008
    with pytest.raises(WebSocketDisconnect) as invalid_format, client.websocket_connect(
        "/v1/asr/stream?session_id=s1&sample_rate=16000&format=wav"
    ):
        pass
    assert invalid_format.value.code == 1008


def test_websocket_stream_returns_results_before_input_ends():
    class Connection:
        def __init__(self):
            self.sent = []
            self.audio_ready = asyncio.Event()
            self.input_ended = asyncio.Event()
            self.closed = False

        async def send(self, message):
            self.sent.append(message)
            if isinstance(message, bytes):
                self.audio_ready.set()
            elif json.loads(message).get("is_end"):
                self.input_ended.set()

        async def close(self, **_kwargs):
            self.closed = True

        def __aiter__(self):
            return self.results()

        async def results(self):
            await self.audio_ready.wait()
            yield json.dumps({"mode": "2pass-online", "text": "你"})
            await self.input_ended.wait()
            yield json.dumps({"mode": "2pass-offline", "text": "你好"})
            yield json.dumps({"is_end": True})

    connection = Connection()

    async def connector(*_args, **_kwargs):
        return connection

    client = TestClient(create_app(settings(), connector=connector))
    pcm = (0).to_bytes(8, "big") + (4).to_bytes(4, "big") + b"\x01\x00\x02\x00"
    with client.websocket_connect(
        "/v1/asr/stream?session_id=s1&sample_rate=16000&format=s16le"
    ) as websocket:
        websocket.send_bytes(pcm)
        assert websocket.receive_json() == {"type": "asr.partial", "text": "你"}
        websocket.send_json({"type": "input.end"})
        assert websocket.receive_json() == {"type": "asr.final", "text": "你好"}
    assert connection.sent[1] == b"\x01\x00\x02\x00"
    assert connection.closed is True


def test_forwarded_audio_avoids_funasr_mpeg_sniff():
    class Connection:
        def __init__(self):
            self.sent = []
            self.audio_ready = asyncio.Event()

        async def send(self, message):
            self.sent.append(message)
            if isinstance(message, bytes):
                self.audio_ready.set()

        async def close(self, **_kwargs):
            pass

        def __aiter__(self):
            return self.results()

        async def results(self):
            await self.audio_ready.wait()
            yield json.dumps({"mode": "2pass-online", "text": "喂"})
            yield json.dumps({"is_end": True})

    connection = Connection()

    async def connector(*_args, **_kwargs):
        return connection

    client = TestClient(create_app(settings(), connector=connector))
    # Digital silence: FunASR 1.4.3 reads the leading FF FF as an MPEG sync word.
    silence = struct.pack("<hh", -1, -1)
    frame = (0).to_bytes(8, "big") + len(silence).to_bytes(4, "big") + silence
    with client.websocket_connect(
        "/v1/asr/stream?session_id=s1&sample_rate=16000&format=s16le"
    ) as websocket:
        websocket.send_bytes(frame)
        assert websocket.receive_json() == {"type": "asr.partial", "text": "喂"}

    forwarded = connection.sent[1]
    assert forwarded == b"\xfe\xff\xff\xff"
    assert not (forwarded[0] == 0xFF and forwarded[1] & 0xE0 == 0xE0)


def test_hotwords_file_is_loaded_per_stream(tmp_path):
    path = tmp_path / "hotwords.txt"
    path.write_text("# comment\n数字人 20\ninvalid\n产品 A 15\n", encoding="utf-8")
    assert json.loads(_load_hotwords(str(path))) == {"数字人": 20, "产品 A": 15}


def test_hotwords_degrade_when_path_is_missing_or_a_directory(tmp_path, caplog):
    # Docker turns a missing bind-mount source into an empty directory.
    directory = tmp_path / "hotwords.txt"
    directory.mkdir()
    with caplog.at_level("WARNING"):
        assert _load_hotwords(str(directory)) == ""
    assert "directory" in caplog.text

    caplog.clear()
    with caplog.at_level("WARNING"):
        assert _load_hotwords(str(tmp_path / "absent.txt")) == ""
    assert "unavailable" in caplog.text

    assert _load_hotwords("") == ""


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
