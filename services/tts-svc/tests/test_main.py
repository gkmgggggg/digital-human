from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from pathlib import Path

from fastapi.testclient import TestClient

from dh_tts.config import Settings
from dh_tts.main import ActiveStream, StreamRegistry, _stream_pcm, create_app


class FakeBackend:
    sample_rate = 24000
    voices = ("voice_default",)
    preview: Path | None = None

    def synthesize(self, text: str, voice_id: str) -> Iterator[bytes]:
        assert text
        assert voice_id == "voice_default"
        yield b"\x01\x00\x02\x00"
        yield b"\x03\x00"

    def preview_path(self, voice_id: str) -> Path | None:
        assert voice_id in self.voices
        return self.preview


class OddPCMBackend(FakeBackend):
    def synthesize(self, text: str, voice_id: str) -> Iterator[bytes]:
        yield b"\x00"


def settings(voices_path: str = "unused/voices.json") -> Settings:
    return Settings(
        model_dir="unused",
        voices_path="unused",
        sample_rate=24000,
        max_text_chars=20,
        max_concurrency=1,
        queue_size=2,
        voice_max_bytes=1024,
        fp16=False,
    )


def payload(**overrides):
    value = {
        "text": "你好。",
        "voiceId": "voice_default",
        "sessionId": "s1",
        "utteranceId": "u1",
        "sampleRate": 24000,
        "format": "s16le",
    }
    value.update(overrides)
    return value


def test_health_and_stream_pcm():
    with TestClient(create_app(settings(), backend_factory=lambda _: FakeBackend())) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["voices"] == ["voice_default"]

        response = client.post("/v1/tts/stream", json=payload())
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/octet-stream"
        assert response.content == b"\x01\x00\x02\x00\x03\x00"
        assert client.get("/health").json()["activeStreams"] == 0


def test_request_validation():
    with TestClient(create_app(settings(), backend_factory=lambda _: FakeBackend())) as client:
        assert client.post("/v1/tts/stream", json=payload(format="wav")).status_code == 400
        assert client.post("/v1/tts/stream", json=payload(sampleRate=16000)).status_code == 400
        assert client.post("/v1/tts/stream", json=payload(voiceId="missing")).status_code == 404
        assert client.post("/v1/tts/stream", json=payload(text="字" * 21)).status_code == 400


def test_odd_pcm_terminates_the_stream():
    app = create_app(settings(), backend_factory=lambda _: OddPCMBackend())
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.post("/v1/tts/stream", json=payload())
        assert response.content == b""


async def test_abort_marks_registered_stream():
    registry = StreamRegistry()
    active = ActiveStream()
    await registry.register(("s1", "u1"), active)
    assert await registry.abort(("s1", "u1")) is True
    assert active.aborted.is_set()
    await registry.unregister(("s1", "u1"), active)
    assert await registry.abort(("s1", "u1")) is False


async def test_duplicate_stream_is_rejected():
    registry = StreamRegistry()
    first = ActiveStream()
    await registry.register(("s1", "u1"), first)
    try:
        await registry.register(("s1", "u1"), ActiveStream())
    except RuntimeError:
        pass
    else:
        raise AssertionError("duplicate stream was accepted")
    await registry.unregister(("s1", "u1"), first)


async def test_abort_wakes_response_while_model_finishes_in_background():
    started = threading.Event()
    release_model = threading.Event()

    class SlowBackend(FakeBackend):
        def synthesize(self, text: str, voice_id: str) -> Iterator[bytes]:
            started.set()
            release_model.wait(timeout=2)
            yield b"\x01\x00"

    registry = StreamRegistry()
    active = ActiveStream()
    key = ("s1", "u1")
    capacity = asyncio.Semaphore(1)
    await registry.register(key, active)

    async def consume():
        return b"".join(
            [
                chunk
                async for chunk in _stream_pcm(
                    SlowBackend(),
                    "你好。",
                    "voice_default",
                    active=active,
                    key=key,
                    registry=registry,
                    capacity=capacity,
                    queue_size=1,
                )
            ]
        )

    task = asyncio.create_task(consume())
    assert await asyncio.to_thread(started.wait, 1)
    assert await registry.abort(key) is True
    assert await asyncio.wait_for(task, timeout=0.5) == b""
    assert registry.count == 0
    assert capacity.locked() is True

    release_model.set()
    for _ in range(20):
        if not capacity.locked():
            break
        await asyncio.sleep(0.01)
    assert capacity.locked() is False


def test_voice_preview_returns_prompt_wav(tmp_path):
    wav = tmp_path / "default.wav"
    wav.write_bytes(b"RIFF....WAVE")

    class PreviewBackend(FakeBackend):
        preview = wav

    with TestClient(create_app(settings(), backend_factory=lambda _: PreviewBackend())) as client:
        response = client.get("/v1/voices/voice_default/preview")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("audio/")
        assert response.content == b"RIFF....WAVE"


def test_voice_preview_rejects_unknown_and_missing_assets(tmp_path):
    class MissingBackend(FakeBackend):
        preview = tmp_path / "absent.wav"

    with TestClient(create_app(settings(), backend_factory=lambda _: MissingBackend())) as client:
        assert client.get("/v1/voices/nope/preview").status_code == 404
        # 注册过但素材不在磁盘上（SFT 音色或配置漂移）同样是 404，不能回 500。
        assert client.get("/v1/voices/voice_default/preview").status_code == 404

    with TestClient(create_app(settings(), backend_factory=lambda _: FakeBackend())) as client:
        assert client.get("/v1/voices/voice_default/preview").status_code == 404


def test_register_voice_accepts_optional_prompt_text(tmp_path):
    class RegisterBackend(FakeBackend):
        def __init__(self):
            self.registered = []

        def register_voice(self, voice_id, prompt_wav, prompt_text, extension):
            self.registered.append((voice_id, prompt_wav.read_bytes(), prompt_text, extension))

    backend = RegisterBackend()
    config_path = tmp_path / "voices" / "voices.json"
    with TestClient(
        create_app(settings(str(config_path)), backend_factory=lambda _: backend)
    ) as client:
        response = client.post(
            "/v1/voices/vo_new/register?extension=.wav",
            data={"promptText": ""},
            files={"file": ("voice.wav", b"RIFF-test", "audio/wav")},
        )

    assert response.status_code == 200
    assert response.json() == {
        "voiceId": "vo_new",
        "status": "ready",
        "mode": "cross_lingual",
    }
    assert backend.registered[0][0] == "vo_new"
    assert backend.registered[0][1:] == (b"RIFF-test", "", ".wav")
