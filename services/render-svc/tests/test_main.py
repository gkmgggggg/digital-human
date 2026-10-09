from __future__ import annotations

import asyncio
import queue
import time
from pathlib import Path
from typing import ClassVar

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from dh_render.backend import RenderedMedia
from dh_render.config import Settings
from dh_render.framing import HEADER, EncodedFrame, FrameType
from dh_render.main import ActiveStream, StreamRegistry, _stream_media_ws, create_app


class FakeSession:
    def __init__(self) -> None:
        self.pcm = bytearray()
        self.out: queue.Queue = queue.Queue()
        self.current_utterance: str | None = None
        self.interrupted: list[str | None] = []
        self.closed = False
        self.out.put(
            RenderedMedia(
                pts_us=0,
                video=(EncodedFrame(b"\x00\x00\x00\x01idle", 0, True),),
            )
        )

    def start_speech(self, utterance_id: str) -> None:
        self.current_utterance = utterance_id

    def push_pcm(self, chunk: bytes) -> None:
        self.pcm.extend(chunk)

    def finish_speech(self, utterance_id: str) -> None:
        assert utterance_id == self.current_utterance
        self.out.put(
            RenderedMedia(
                pts_us=40_000,
                video=(EncodedFrame(b"\x00\x00\x00\x01speech", 40_000, False),),
                audio=bytes(self.pcm),
                utterance_id=utterance_id,
                speech_ended=True,
                final_pts_us=80_000,
            )
        )
        self.current_utterance = None

    def interrupt_speech(self, utterance_id: str | None = None) -> bool:
        self.interrupted.append(utterance_id)
        matched = self.current_utterance is not None and (
            utterance_id is None or utterance_id == self.current_utterance
        )
        if matched:
            self.current_utterance = None
        return matched

    def next_media(self, timeout: float):
        return self.out.get(timeout=timeout)

    def abort(self) -> None:
        self.interrupt_speech()

    def close(self) -> None:
        self.closed = True


class FakeBackend:
    avatar_ids: ClassVar[list[str]] = ["default"]
    preview: ClassVar[Path | None] = None

    def __init__(self, _settings: Settings) -> None:
        self.session = FakeSession()
        self.prepared_idle_loops: list[str] = []

    def preview_path(self, avatar_id: str) -> Path | None:
        return self.preview if avatar_id in self.avatar_ids else None

    def create_session(self, avatar_id: str, session_id: str) -> FakeSession:
        assert avatar_id == "default"
        assert session_id == "s1"
        return self.session

    def prepare_idle_loop(self, avatar_id: str) -> None:
        self.prepared_idle_loops.append(avatar_id)


def settings(runtime_root: str = "/unused") -> Settings:
    return Settings(
        runtime_root=runtime_root,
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


def test_flashhead_instance_advertises_its_backend() -> None:
    config = settings()
    object.__setattr__(config, "backend", "flashhead")
    app = create_app(config, backend_factory=FakeBackend)
    with TestClient(app) as client:
        assert client.get("/health").json()["backend"] == "flashhead-nvenc"


def test_websocket_stream_persists_across_idle_and_speech() -> None:
    app = create_app(settings(), backend_factory=FakeBackend)
    with TestClient(app) as client:
        with client.websocket_connect(
            "/v1/render/stream"
            "?avatar_id=default&session_id=s1&sample_rate=24000&format=s16le"
        ) as websocket:
            assert websocket.receive_json() == {"type": "session.ready"}
            config = websocket.receive_bytes()
            assert HEADER.unpack_from(config) == (FrameType.VIDEO_CONFIG, 0, 0)

            idle = websocket.receive_bytes()
            assert HEADER.unpack_from(idle)[:2] == (FrameType.VIDEO_KEY, 0)

            websocket.send_json({"type": "speech.start", "utteranceId": "u1"})
            websocket.send_bytes(b"\x01\x00" * 960)
            websocket.send_json({"type": "speech.end", "utteranceId": "u1"})

            audio = websocket.receive_bytes()
            assert HEADER.unpack_from(audio)[:2] == (FrameType.AUDIO, 40_000)
            video = websocket.receive_bytes()
            assert HEADER.unpack_from(video)[:2] == (FrameType.VIDEO_DELTA, 40_000)
            assert websocket.receive_json() == {
                "type": "speech.ended",
                "utteranceId": "u1",
                "finalPtsUs": 80_000,
            }
            websocket.send_json({"type": "speech.start", "utteranceId": "u2"})
            websocket.send_json({"type": "speech.interrupt", "utteranceId": "u2"})
            assert websocket.receive_json() == {
                "type": "speech.interrupted",
                "utteranceId": "u2",
                "interrupted": True,
            }
            websocket.send_json({"type": "session.end"})

        assert app.state.backend.session.pcm == b"\x01\x00" * 960
        assert app.state.backend.session.closed is True
        deadline = time.monotonic() + 1
        while app.state.registry.count and time.monotonic() < deadline:
            time.sleep(0.01)
        assert app.state.registry.count == 0


@pytest.mark.asyncio
async def test_session_end_releases_capacity_before_server_closes_websocket() -> None:
    """app 等待服务端关闭才能放行重跑：正常关闭必须代表资源已回收。"""
    capacity = asyncio.Semaphore(1)
    registry = StreamRegistry()
    active = ActiveStream()
    await registry.register("s1", active)

    class ClosingSession(FakeSession):
        def close(self) -> None:
            assert capacity.locked()
            super().close()

    backend = FakeBackend(settings())
    backend.session = ClosingSession()

    class WebSocket:
        closed = False

        async def send_json(self, _payload) -> None:
            return None

        async def send_bytes(self, _payload) -> None:
            return None

        async def receive(self):
            return {"type": "websocket.receive", "text": '{"type":"session.end"}'}

        async def close(self, *, code: int) -> None:
            assert code == 1000
            assert backend.session.closed
            assert not capacity.locked()
            assert registry.count == 0
            self.closed = True

    websocket = WebSocket()
    await _stream_media_ws(
        websocket, backend, "default", "s1", active=active, registry=registry, capacity=capacity
    )
    assert websocket.closed


def test_abort_interrupts_speech_without_closing_session() -> None:
    app = create_app(settings(), backend_factory=FakeBackend)
    with TestClient(app) as client, client.websocket_connect(
        "/v1/render/stream"
        "?avatar_id=default&session_id=s1&sample_rate=24000&format=s16le"
    ) as websocket:
        assert websocket.receive_json() == {"type": "session.ready"}
        websocket.receive_bytes()
        websocket.receive_bytes()
        websocket.send_json({"type": "speech.start", "utteranceId": "u1"})
        response = client.post(
            "/v1/abort", json={"sessionId": "s1", "utteranceId": "u1"}
        )
        assert response.json() == {"aborted": True}
        assert app.state.backend.session.closed is False
        websocket.send_json({"type": "session.end"})


def test_rejects_wrong_sample_rate() -> None:
    app = create_app(settings(), backend_factory=FakeBackend)
    with (
        TestClient(app) as client,
        pytest.raises(WebSocketDisconnect) as exc,
        client.websocket_connect(
            "/v1/render/stream"
            "?avatar_id=default&session_id=s1&sample_rate=16000&format=s16le"
        ),
    ):
        pass
    assert exc.value.code == 1008


def test_avatar_source_is_streamed_to_preprocessor(tmp_path) -> None:
    received: dict[str, object] = {}

    async def prepare(config: Settings, avatar_id: str, source) -> None:
        received["runtime"] = config.runtime_root
        received["avatar_id"] = avatar_id
        received["payload"] = source.read_bytes()

    app = create_app(
        settings(str(tmp_path)),
        backend_factory=FakeBackend,
        avatar_preparer=prepare,
    )
    with TestClient(app) as client:
        response = client.post(
            "/v1/avatars/av_new/prepare?extension=.mp4",
            content=b"avatar-video",
            headers={"Content-Type": "application/octet-stream"},
        )

    assert response.status_code == 200
    assert response.json() == {"avatarId": "av_new", "status": "ready"}
    assert received == {
        "runtime": str(tmp_path),
        "avatar_id": "av_new",
        "payload": b"avatar-video",
    }


def test_settings_require_audio_video_frame_alignment() -> None:
    with pytest.raises(ValueError, match="must divide"):
        Settings(
            runtime_root="/unused",
            default_avatar_id="default",
            sample_rate=24000,
            render_sample_rate=16000,
            fps=24,
            batch_size=8,
            max_concurrency=1,
            queue_size=4,
            bitrate=2_000_000,
            port=19004,
        )


def test_prepared_avatar_gets_an_idle_loop(tmp_path) -> None:
    async def prepare(_config: Settings, _avatar_id: str, _source) -> None:
        return None

    app = create_app(
        settings(str(tmp_path)),
        backend_factory=FakeBackend,
        avatar_preparer=prepare,
    )
    with TestClient(app) as client:
        client.post(
            "/v1/avatars/av_new/prepare?extension=.mp4",
            content=b"avatar-video",
            headers={"Content-Type": "application/octet-stream"},
        )
        assert app.state.backend.prepared_idle_loops == ["av_new"]


def test_idle_loop_generation_yields_to_an_active_stream(tmp_path) -> None:
    async def prepare(_config: Settings, _avatar_id: str, _source) -> None:
        return None

    app = create_app(
        settings(str(tmp_path)),
        backend_factory=FakeBackend,
        avatar_preparer=prepare,
    )
    with TestClient(app) as client:
        # 生成会重置有状态的推理管线，正在说话的会话画面会被换掉，所以必须让路。
        app.state.capacity = asyncio.Semaphore(0)
        client.post(
            "/v1/avatars/av_new/prepare?extension=.mp4",
            content=b"avatar-video",
            headers={"Content-Type": "application/octet-stream"},
        )
        assert app.state.backend.prepared_idle_loops == []


def test_avatar_preview_returns_reference_frame(tmp_path):
    frame = tmp_path / "00000000.png"
    frame.write_bytes(b"\x89PNG\r\n\x1a\n")

    class PreviewBackend(FakeBackend):
        preview: ClassVar[Path | None] = frame

    with TestClient(create_app(settings(), backend_factory=PreviewBackend)) as client:
        response = client.get("/v1/avatars/default/preview")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("image/")
        assert response.content == b"\x89PNG\r\n\x1a\n"


def test_avatar_preview_rejects_unknown_and_missing_assets(tmp_path):
    class MissingBackend(FakeBackend):
        preview: ClassVar[Path | None] = tmp_path / "absent.png"

    with TestClient(create_app(settings(), backend_factory=MissingBackend)) as client:
        assert client.get("/v1/avatars/bad.id/preview").status_code == 422
        # 形象存在但预处理产物缺帧时必须是 404，不能把磁盘状态暴露成 500。
        assert client.get("/v1/avatars/default/preview").status_code == 404

    with TestClient(create_app(settings(), backend_factory=FakeBackend)) as client:
        assert client.get("/v1/avatars/unknown/preview").status_code == 404
