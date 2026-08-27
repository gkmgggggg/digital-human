from __future__ import annotations

import asyncio
import queue
import threading
from typing import ClassVar

from fastapi.testclient import TestClient

from dh_render.backend import DONE, NativeMuseTalkSession
from dh_render.config import Settings
from dh_render.framing import HEADER, EncodedFrame, FrameType
from dh_render.main import ActiveStream, StreamRegistry, _stream_media, create_app


class FakeSession:
    def __init__(self) -> None:
        self.pcm = bytearray()
        self.out: queue.Queue = queue.Queue()
        self.aborted = False

    def push_pcm(self, chunk: bytes) -> None:
        self.pcm.extend(chunk)

    def finish_input(self) -> None:
        self.out.put(EncodedFrame(b"\x00\x00\x00\x01idr", 0, True))
        self.out.put(DONE)

    def next_frame(self, timeout: float):
        return self.out.get(timeout=timeout)

    def abort(self) -> None:
        self.aborted = True

    def close(self) -> None:
        self.aborted = True


class FakeBackend:
    avatar_ids: ClassVar[list[str]] = ["default"]

    def __init__(self, _settings: Settings) -> None:
        self.session = FakeSession()

    def create_session(self, avatar_id: str, session_id: str) -> FakeSession:
        assert avatar_id == "default"
        assert session_id == "s1"
        return self.session


def settings() -> Settings:
    return Settings(
        runtime_root="/unused",
        default_avatar_id="default",
        sample_rate=24000,
        render_sample_rate=16000,
        fps=25,
        batch_size=8,
        max_concurrency=1,
        queue_size=4,
        bitrate=2_000_000,
        port=19004,
    )


def test_health() -> None:
    app = create_app(settings(), backend_factory=FakeBackend)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["backend"] == "musetalk-nvenc"


class FakeRequest:
    async def stream(self):
        yield b"\x00\x00" * 480


async def test_stream_protocol() -> None:
    backend = FakeBackend(settings())
    registry = StreamRegistry()
    active = ActiveStream()
    key = ("s1", "u1")
    await registry.register(key, active)
    chunks = [
        chunk
        async for chunk in _stream_media(
            FakeRequest(),  # type: ignore[arg-type]
            backend,
            "default",
            "s1",
            active=active,
            key=key,
            registry=registry,
            capacity=asyncio.Semaphore(1),
        )
    ]
    data = b"".join(chunks)
    kind, pts, length = HEADER.unpack_from(data)
    assert (kind, pts, length) == (FrameType.VIDEO_CONFIG, 0, 0)
    offset = HEADER.size
    kind, pts, length = HEADER.unpack_from(data, offset)
    assert kind == FrameType.VIDEO_KEY
    assert pts == 0
    assert data[offset + HEADER.size : offset + HEADER.size + length].endswith(b"idr")


def test_rejects_wrong_sample_rate() -> None:
    app = create_app(settings(), backend_factory=FakeBackend)
    with TestClient(app) as client:
        response = client.post(
            "/v1/render/stream",
            params={
                "avatar_id": "default",
                "session_id": "s1",
                "utterance_id": "u1",
                "sample_rate": 16000,
                "format": "s16le",
            },
            content=b"",
        )
    assert response.status_code == 400


def test_websocket_stream_is_full_duplex_and_releases_session() -> None:
    app = create_app(settings(), backend_factory=FakeBackend)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/v1/render/stream"
            "?avatar_id=default&session_id=s1&utterance_id=u1"
            "&sample_rate=24000&format=s16le"
        ) as websocket:
            config = websocket.receive_bytes()
            assert HEADER.unpack_from(config) == (FrameType.VIDEO_CONFIG, 0, 0)
            websocket.send_bytes(b"\x00\x00" * 480)
            websocket.send_json({"type": "input.end"})
            frame = websocket.receive_bytes()
            kind, pts, length = HEADER.unpack_from(frame)
            assert (kind, pts) == (FrameType.VIDEO_KEY, 0)
            assert frame[HEADER.size : HEADER.size + length].endswith(b"idr")

        assert app.state.backend.session.pcm == b"\x00\x00" * 480
        assert app.state.registry.count == 0


def test_finish_input_completes_when_renderer_already_caught_up() -> None:
    session = object.__new__(NativeMuseTalkSession)
    session._input_finished = threading.Event()
    session._stop = threading.Event()
    session._done = threading.Event()
    session._finish_lock = threading.Lock()
    session._frames_emitted = 3
    session._expected_frames = 3
    session._out = queue.Queue(maxsize=2)

    session._input_finished.set()

    assert session._finish_if_complete() is True
    assert session._out.get_nowait() is DONE
    assert session._stop.is_set()
