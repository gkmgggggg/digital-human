"""管理后台服务自测通路（api/admin_debug.py）。

下游一律用 fake 注入到 api.ws 的 orchestrator 单例上 —— 那是自测端点实际
取用客户端的地方，也是生产的装配点。
"""
from __future__ import annotations

import asyncio
import base64
import json
import struct

import numpy as np
import pytest
from anyio import CancelScope
from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from dh_app.api import admin_debug, ws
from dh_app.clients.common import ServiceError
from dh_app.clients.render import RenderCapacityError, RenderFrame, RenderSpeechEnded
from dh_app.config import settings
from dh_app.main import app
from dh_app.media.framing import FrameType


def _configured_client(monkeypatch, tmp_path):
    async def prepared(_resource_id, _source, _render_backend):
        return None

    monkeypatch.setattr("dh_app.admin.avatar_processor.submit_avatar_to_renderer", prepared)
    monkeypatch.setattr(settings, "admin_username", "operator")
    monkeypatch.setattr(settings, "admin_password_hash", PasswordHasher().hash("safe-password"))
    monkeypatch.setattr(settings, "admin_session_secret", "test-session-secret")
    monkeypatch.setattr(settings, "admin_asset_dir", str(tmp_path / "assets"))
    return TestClient(app)


def _login(client: TestClient) -> str:
    response = client.post(
        "/api/admin/auth/login",
        json={"username": "operator", "password": "safe-password"},
    )
    assert response.status_code == 200
    return response.json()["csrfToken"]


def _parse_sse(body: str) -> list[tuple[str, dict]]:
    """按空行切块，忽略心跳注释行。"""
    events: list[tuple[str, dict]] = []
    for block in body.split("\n\n"):
        name = ""
        payload: list[str] = []
        for line in block.splitlines():
            if line.startswith(":") or not line.strip():
                continue
            if line.startswith("event:"):
                name = line[6:].strip()
            elif line.startswith("data:"):
                payload.append(line[5:].strip())
        if name and payload:
            events.append((name, json.loads("\n".join(payload))))
    return events


def _stream(client: TestClient, path: str, csrf: str, **kwargs) -> list[tuple[str, dict]]:
    with client.stream("POST", path, headers={"X-CSRF-Token": csrf}, **kwargs) as response:
        assert response.status_code == 200, response.read()
        assert response.headers["content-type"].startswith("text/event-stream")
        return _parse_sse(response.read().decode())


def _pick(events, name: str) -> list[dict]:
    return [data for event, data in events if event == name]


def _metrics(events) -> dict[str, float]:
    return {data["name"]: data["valueMs"] for data in _pick(events, "metric")}


def _tone(samples: int, rate: int) -> bytes:
    t = np.arange(samples) / rate
    return (np.sin(2 * np.pi * 440 * t) * 16000).astype("<i2").tobytes()


def _wav(pcm: bytes, rate: int) -> bytes:
    fmt = struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(pcm)) + pcm
    return b"RIFF" + struct.pack("<I", len(body)) + body


class FakeASREvent:
    def __init__(self, type_: str, text: str = "") -> None:
        self.type = type_
        self.text = text


class FakeASR:
    def __init__(self, events=None, error: Exception | None = None) -> None:
        self._events = events or [
            FakeASREvent("vad.start"),
            FakeASREvent("partial", "你"),
            FakeASREvent("final", "你好"),
        ]
        self._error = error
        self.chunks: list = []
        self.sample_rate: int | None = None
        self.aborted: list[str] = []

    async def stream(self, chunks, *, session_id, sample_rate):
        self.sample_rate = sample_rate
        async for chunk in chunks:
            self.chunks.append(chunk)
        if self._error is not None:
            raise self._error
        for event in self._events:
            yield event

    async def abort(self, session_id: str) -> None:
        self.aborted.append(session_id)

    async def close(self) -> None:
        self.closed = True


class FakeLLM:
    base_url = "http://llm.test/v1"
    model = "Qwen3-14B-AWQ"
    enable_thinking = False
    reasoning_effort = ""

    def __init__(self, deltas=None, error: Exception | None = None) -> None:
        self._deltas = deltas if deltas is not None else ["你", "好", "呀"]
        self._error = error
        self.messages = None
        self.max_chars: int | None = None
        self.hard_limit_chars: int | None = None
        self.aborted: list[tuple[str, str]] = []

    async def stream(
        self, messages, *, session_id, utterance_id, max_chars, hard_limit_chars=None
    ):
        self.messages = list(messages)
        self.max_chars = max_chars
        self.hard_limit_chars = hard_limit_chars
        if self._error is not None:
            raise self._error
        for delta in self._deltas:
            yield delta

    async def abort(self, session_id: str, utterance_id: str) -> None:
        self.aborted.append((session_id, utterance_id))

    async def close(self) -> None:
        self.closed = True


class FakeTTS:
    def __init__(self, chunks=None, error: Exception | None = None) -> None:
        self._chunks = chunks if chunks is not None else [b"\x01\x02", b"\x03\x04"]
        self._error = error
        self.voice_id: str | None = None
        self.aborted: list[tuple[str, str]] = []

    async def stream(self, text, *, voice_id, session_id, utterance_id, sample_rate):
        self.voice_id = voice_id
        if self._error is not None:
            raise self._error
        for chunk in self._chunks:
            yield chunk

    async def abort(self, session_id: str, utterance_id: str) -> None:
        self.aborted.append((session_id, utterance_id))

    async def close(self) -> None:
        self.closed = True


class FakeRenderStream:
    def __init__(self, events) -> None:
        self._events = events
        self.audio: list[bytes] = []
        self.started: list[str] = []
        self.ended: list[str] = []
        self.closed = 0

    async def start_speech(self, utterance_id: str) -> None:
        self.started.append(utterance_id)

    async def send_audio(self, pcm: bytes) -> None:
        self.audio.append(pcm)

    async def end_speech(self, utterance_id: str) -> None:
        self.ended.append(utterance_id)

    async def events(self):
        for event in self._events:
            await asyncio.sleep(0)
            yield event

    async def close(self) -> None:
        self.closed += 1


class FakeRenderRouter:
    def __init__(self, stream) -> None:
        self._stream = stream
        self.backend: str | None = None

    def for_backend(self, backend: str):
        self.backend = backend
        return self

    async def open_session(self, *, avatar_id, session_id, sample_rate):
        self.avatar_id = avatar_id
        self.sample_rate = sample_rate
        return self._stream

    async def close(self) -> None:
        self.closed = True


def _install(monkeypatch, **clients) -> None:
    for name, client in clients.items():
        monkeypatch.setattr(ws.orchestrator, name, client)


def _make_avatar(client: TestClient, csrf: str, backend: str = "musetalk") -> str:
    # FlashHead 只收静态参考图，MuseTalk 收待机视频。
    upload = (
        ("a.png", b"\x89PNG\r\n\x1a\n", "image/png")
        if backend == "flashhead"
        else ("a.mp4", b"avatar-video", "video/mp4")
    )
    created = client.post(
        "/api/admin/avatars",
        headers={"X-CSRF-Token": csrf},
        data={"name": "自测形象", "renderBackend": backend},
        files={"file": upload},
    )
    assert created.status_code == 200, created.text
    avatar_id = created.json()["id"]
    for _ in range(200):
        items = client.get(f"/api/admin/avatars?search={avatar_id}").json()["items"]
        if items and items[0]["processingStatus"] == "ready":
            return avatar_id
        import time

        time.sleep(0.01)
    raise AssertionError("形象未就绪")


# --------------------------------------------------------------------------- 鉴权


def test_debug_requires_session(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        assert client.post("/api/admin/debug/llm", json={"text": "你好"}).status_code == 401


def test_debug_requires_csrf_token(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        _login(client)
        assert client.post("/api/admin/debug/llm", json={"text": "你好"}).status_code == 403


# --------------------------------------------------------------------------- ASR


def test_asr_streams_events_and_metrics(monkeypatch, tmp_path):
    asr = FakeASR()
    _install(monkeypatch, asr=asr)
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        events = _stream(
            client,
            "/api/admin/debug/asr",
            csrf,
            files={"file": ("a.pcm", _tone(1600, 16000), "application/octet-stream")},
            data={"sampleRate": "16000", "frameMs": "20", "realtime": "false"},
        )

    names = [name for name, _ in events]
    assert names[0] == "meta"
    assert names[-1] == "done"
    assert [e["type"] for e in _pick(events, "asr.event")] == ["vad.start", "partial", "final"]

    metrics = _metrics(events)
    assert {"asr.first_event", "asr.vad_start", "asr.first_partial", "asr.first_final",
            "asr.total"} <= metrics.keys()

    counters = _pick(events, "counters")[0]
    assert counters["finalText"] == "你好"
    assert counters["partials"] == 1 and counters["finals"] == 1

    # 20ms @16k 单声道 = 640 字节
    assert asr.sample_rate == 16000
    assert len(asr.chunks) == 5
    assert all(len(chunk.pcm) == 640 for chunk in asr.chunks)
    assert [chunk.pts_us for chunk in asr.chunks] == [0, 20000, 40000, 60000, 80000]
    assert asr.aborted  # finally 里做了收尾


def test_asr_resamples_48k_wav_to_16k(monkeypatch, tmp_path):
    asr = FakeASR()
    _install(monkeypatch, asr=asr)
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        events = _stream(
            client,
            "/api/admin/debug/asr",
            csrf,
            files={"file": ("a.wav", _wav(_tone(4800, 48000), 48000), "audio/wav")},
            data={"realtime": "false"},
        )

    meta = _pick(events, "meta")[0]
    assert meta["params"]["sourceSampleRate"] == 48000
    assert meta["params"]["sampleRate"] == 16000
    assert asr.sample_rate == 16000
    # 100ms 音频 → 5 帧 640 字节
    assert sum(len(chunk.pcm) for chunk in asr.chunks) == 3200


def test_asr_rejects_undecodable_upload(monkeypatch, tmp_path):
    _install(monkeypatch, asr=FakeASR())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        response = client.post(
            "/api/admin/debug/asr",
            headers={"X-CSRF-Token": csrf},
            files={"file": ("a.mp3", b"\xff\xfb\x90\x00\x00", "audio/mpeg")},
        )
    assert response.status_code == 422


# --------------------------------------------------------------------------- LLM


def test_llm_streams_deltas_and_first_token_metric(monkeypatch, tmp_path):
    llm = FakeLLM()
    _install(monkeypatch, llm=llm)
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        events = _stream(
            client,
            "/api/admin/debug/llm",
            csrf,
            json={"text": "你好", "systemPrompt": "你是助手"},
        )

    assert [d["text"] for d in _pick(events, "llm.delta")] == ["你", "好", "呀"]
    assert "llm.first_token" in _metrics(events)
    counters = _pick(events, "counters")[0]
    assert counters["text"] == "你好呀"
    assert counters["chars"] == 3

    meta = _pick(events, "meta")[0]
    assert meta["params"]["model"] == "Qwen3-14B-AWQ"
    # 自测面板是探针：不注入口播约束、不发 token 预算
    assert meta["params"]["speechConstraintsInjected"] is False

    assert llm.max_chars is None
    assert llm.hard_limit_chars is None
    assert llm.messages[0] == {"role": "system", "content": "你是助手"}
    assert llm.messages[-1] == {"role": "user", "content": "你好"}
    assert llm.aborted


def test_llm_history_is_forwarded(monkeypatch, tmp_path):
    llm = FakeLLM()
    _install(monkeypatch, llm=llm)
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        _stream(
            client,
            "/api/admin/debug/llm",
            csrf,
            json={
                "text": "然后呢",
                "history": [
                    {"role": "user", "content": "你好"},
                    {"role": "assistant", "content": "在的"},
                ],
            },
        )
    assert [m["role"] for m in llm.messages] == ["system", "user", "assistant", "user"]


def test_downstream_failure_surfaces_as_error_event_not_http_status(monkeypatch, tmp_path):
    """流一旦开始 HTTP 就是 200，失败只能靠 event: error 表达。"""
    _install(monkeypatch, llm=FakeLLM(error=ServiceError("llm", "boom", retryable=True)))
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        with client.stream(
            "POST",
            "/api/admin/debug/llm",
            headers={"X-CSRF-Token": csrf},
            json={"text": "你好"},
        ) as response:
            assert response.status_code == 200
            events = _parse_sse(response.read().decode())

    errors = _pick(events, "error")
    assert len(errors) == 1
    assert errors[0]["service"] == "llm"
    assert errors[0]["retryable"] is True
    assert errors[0]["code"] == "DOWNSTREAM_FAILED"
    assert not _pick(events, "done")


# --------------------------------------------------------------------------- TTS


def test_tts_never_emits_odd_length_payload(monkeypatch, tmp_path):
    """协议只保证总字节为偶数，单个 chunk 可能切在样本中间。

    下发奇数长度会让前端播放器吞掉半字节，此后所有样本错位成噪声。
    """
    tts = FakeTTS(chunks=[b"\x01\x02\x03", b"\x04\x05", b"\x06"])
    _install(monkeypatch, tts=tts)
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        events = _stream(
            client, "/api/admin/debug/tts", csrf, json={"text": "你好", "voiceId": "v1"}
        )

    audio = _pick(events, "tts.audio")
    payloads = [base64.b64decode(a["b64"]) for a in audio]
    assert all(len(p) % 2 == 0 for p in payloads)
    assert b"".join(payloads) == b"\x01\x02\x03\x04\x05\x06"
    assert [a["ptsUs"] for a in audio] == sorted(a["ptsUs"] for a in audio)
    assert audio[0]["ptsUs"] == 0
    assert "tts.first_chunk" in _metrics(events)
    assert _pick(events, "counters")[0]["bytes"] == 6
    assert tts.voice_id == "v1"
    assert tts.aborted


def test_tts_rejects_trailing_odd_byte(monkeypatch, tmp_path):
    _install(monkeypatch, tts=FakeTTS(chunks=[b"\x01\x02\x03"]))
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        events = _stream(
            client, "/api/admin/debug/tts", csrf, json={"text": "你好", "voiceId": "v1"}
        )
    errors = _pick(events, "error")
    assert errors and errors[0]["service"] == "tts"
    assert errors[0]["retryable"] is False


# --------------------------------------------------------------------------- render


def _render_events():
    return [
        RenderFrame(type=FrameType.VIDEO_CONFIG, pts_us=0, payload=b"sps-pps"),
        RenderFrame(type=FrameType.VIDEO_KEY, pts_us=0, payload=b"idr"),
        RenderFrame(type=FrameType.AUDIO, pts_us=0, payload=b"\x00\x00"),
        RenderFrame(type=FrameType.VIDEO_DELTA, pts_us=40000, payload=b"p"),
        RenderSpeechEnded(utterance_id="u", final_pts_us=40000),
    ]


def test_render_streams_frames_and_closes_session(monkeypatch, tmp_path):
    stream = FakeRenderStream(_render_events())
    router = FakeRenderRouter(stream)
    _install(monkeypatch, render=router, tts=FakeTTS())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        avatar_id = _make_avatar(client, csrf)
        events = _stream(
            client,
            "/api/admin/debug/render",
            csrf,
            json={"avatarId": avatar_id, "source": "tts", "text": "你好", "voiceId": "v1"},
        )

    frames = _pick(events, "render.frame")
    assert [f["kind"] for f in frames] == ["config", "key", "audio", "delta"]
    assert base64.b64decode(frames[0]["b64"]) == b"sps-pps"

    metrics = _metrics(events)
    assert {"render.session_ready", "render.first_config", "render.first_video",
            "render.first_audio", "render.speech_ended", "render.total"} <= metrics.keys()

    counters = _pick(events, "counters")[0]
    assert counters["configFrames"] == 1
    assert counters["keyFrames"] == 1
    assert counters["deltaFrames"] == 1
    assert counters["audioFrames"] == 1
    assert counters["measuredFps"] == 25.0

    assert router.backend == "musetalk"
    assert stream.started == [_pick(events, "meta")[0]["utteranceId"]]
    assert stream.closed == 1


def test_render_silence_source_feeds_zero_pcm(monkeypatch, tmp_path):
    stream = FakeRenderStream(_render_events())
    _install(monkeypatch, render=FakeRenderRouter(stream), tts=FakeTTS())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        avatar_id = _make_avatar(client, csrf)
        events = _stream(
            client,
            "/api/admin/debug/render",
            csrf,
            json={"avatarId": avatar_id, "source": "silence", "silenceSeconds": 0.1},
        )
    assert _pick(events, "meta")[0]["params"]["source"] == "silence"
    assert stream.audio and all(chunk == b"\x00" * 960 for chunk in stream.audio)
    assert stream.closed == 1


def test_render_routes_to_declared_backend(monkeypatch, tmp_path):
    stream = FakeRenderStream(_render_events())
    router = FakeRenderRouter(stream)
    _install(monkeypatch, render=router, tts=FakeTTS())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        avatar_id = _make_avatar(client, csrf, backend="flashhead")
        _stream(
            client,
            "/api/admin/debug/render",
            csrf,
            json={"avatarId": avatar_id, "source": "silence", "silenceSeconds": 0.05},
        )
    assert router.backend == "flashhead"


def test_render_capacity_exhaustion_reports_busy_without_success(monkeypatch, tmp_path):
    class BusyRouter(FakeRenderRouter):
        async def open_session(self, **_kwargs):
            raise RenderCapacityError()

    router = BusyRouter(None)
    _install(monkeypatch, render=router, tts=FakeTTS())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        avatar_id = _make_avatar(client, csrf, backend="flashhead")
        events = _stream(
            client,
            "/api/admin/debug/render",
            csrf,
            json={"avatarId": avatar_id, "source": "silence"},
        )
    error = _pick(events, "error")[0]
    assert error["code"] == "RENDER_BUSY"
    assert error["retryable"] is True
    assert "回收" in error["message"]
    assert router.backend == "flashhead"
    assert not _pick(events, "done")
    assert not admin_debug._RENDER_GATE.locked()


def test_render_rejects_unknown_avatar(monkeypatch, tmp_path):
    _install(monkeypatch, render=FakeRenderRouter(FakeRenderStream([])), tts=FakeTTS())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        response = client.post(
            "/api/admin/debug/render",
            headers={"X-CSRF-Token": csrf},
            json={"avatarId": "nope", "source": "silence"},
        )
    assert response.status_code == 404


def test_render_requires_text_and_voice_for_tts_source(monkeypatch, tmp_path):
    _install(monkeypatch, render=FakeRenderRouter(FakeRenderStream([])), tts=FakeTTS())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        avatar_id = _make_avatar(client, csrf)
        response = client.post(
            "/api/admin/debug/render",
            headers={"X-CSRF-Token": csrf},
            json={"avatarId": avatar_id, "source": "tts", "text": "  "},
        )
    assert response.status_code == 422


def test_render_gate_rejects_concurrent_run(monkeypatch, tmp_path):
    _install(monkeypatch, render=FakeRenderRouter(FakeRenderStream([])), tts=FakeTTS())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        avatar_id = _make_avatar(client, csrf)
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(admin_debug._RENDER_GATE.acquire())
            response = client.post(
                "/api/admin/debug/render",
                headers={"X-CSRF-Token": csrf},
                json={"avatarId": avatar_id, "source": "silence"},
            )
            assert response.status_code == 409
        finally:
            admin_debug._RENDER_GATE.release()
            loop.close()


# ------------------------------------------------------------------- 取消路径


@pytest.mark.asyncio
async def test_render_cancellation_releases_downstream(monkeypatch, tmp_path):
    """客户端断开走的是取消路径，TestClient 的断开语义不可靠，直接测生成器。

    finally 里的 await 若不 shield，会在已取消的 scope 内立刻再次被取消，
    render 会话就泄漏了 —— 那意味着 GPU 被占死。
    """
    never_ending = [
        RenderFrame(type=FrameType.VIDEO_CONFIG, pts_us=0, payload=b"sps"),
        RenderFrame(type=FrameType.VIDEO_KEY, pts_us=0, payload=b"idr"),
    ]

    class SlowStream(FakeRenderStream):
        async def events(self):
            for event in never_ending:
                yield event
            await asyncio.Event().wait()  # 永不结束

    stream = SlowStream([])
    router = FakeRenderRouter(stream)
    tts = FakeTTS()
    monkeypatch.setattr(ws.orchestrator, "render", router)
    monkeypatch.setattr(ws.orchestrator, "tts", tts)

    body = admin_debug.RenderDebugRequest(
        avatarId="a1", source="silence", silenceSeconds=5
    )
    state: dict = {"stream": None, "feeder": None}

    async def cleanup() -> None:
        assert admin_debug._RENDER_GATE.locked(), "下游回收前不得放行下一次自测"
        feeder = state["feeder"]
        if feeder is not None:
            feeder.cancel()
            await asyncio.gather(feeder, return_exceptions=True)
        if state["stream"] is not None:
            await state["stream"].close()

    gen = admin_debug._guarded(
        lambda watch: admin_debug._render_events(
            watch,
            body=body,
            backend="musetalk",
            session_id="dbg_test",
            utterance_id="dbgu_test",
            state=state,
        ),
        service="render",
        cleanup=cleanup,
        gate=admin_debug._RENDER_GATE,
    )

    seen = 0
    async for _ in gen:
        seen += 1
        if seen >= 3:  # meta + 若干测点/帧
            break
    await gen.aclose()

    assert stream.closed == 1
    assert state["feeder"].cancelled() or state["feeder"].done()
    assert not admin_debug._RENDER_GATE.locked()


# --------------------------------------------------------------------------- 审计


def test_debug_runs_are_audited(monkeypatch, tmp_path):
    _install(monkeypatch, llm=FakeLLM())
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        _stream(client, "/api/admin/debug/llm", csrf, json={"text": "你好"})
        logs = client.get("/api/admin/audit-logs").json()["items"]

    entry = next(item for item in logs if item["action"] == "debug.llm.run")
    assert entry["objectType"] == "debug"
    assert entry["objectId"].startswith("dbg_")


@pytest.mark.asyncio
async def test_render_generator_fails_fast_when_gate_is_taken(monkeypatch):
    """handler 的 409 检查与生成器取闸门之间隔着一次响应往返。

    那段窄竞态里第二个请求不能静默排队几十秒，必须给出明确错误。
    """
    stream = FakeRenderStream([])
    monkeypatch.setattr(ws.orchestrator, "render", FakeRenderRouter(stream))
    monkeypatch.setattr(ws.orchestrator, "tts", FakeTTS())

    body = admin_debug.RenderDebugRequest(avatarId="a1", source="silence")
    state: dict = {"stream": None, "feeder": None}

    async def cleanup() -> None:
        return None

    await admin_debug._RENDER_GATE.acquire()
    try:
        events = [
            chunk
            async for chunk in admin_debug._guarded(
                lambda watch: admin_debug._render_events(
                    watch,
                    body=body,
                    backend="musetalk",
                    session_id="dbg_x",
                    utterance_id="dbgu_x",
                    state=state,
                ),
                service="render",
                cleanup=cleanup,
                gate=admin_debug._RENDER_GATE,
            )
        ]
    finally:
        admin_debug._RENDER_GATE.release()

    blob = "".join(events)
    assert "CONFLICT" in blob
    # 没建流就退出了，不应该有 meta 之后的任何渲染事件
    assert state["stream"] is None
    assert "event: done" not in blob


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [None, RenderCapacityError()])
async def test_render_gate_covers_cleanup_and_reports_completion_after_release(failure):
    gate = asyncio.Semaphore(1)
    cleanup_started = asyncio.Event()
    allow_cleanup = asyncio.Event()
    chunks = []

    async def body(_watch):
        yield admin_debug._sse("meta", {"service": "render"})
        if failure is not None:
            raise failure

    async def cleanup():
        assert gate.locked()
        cleanup_started.set()
        await allow_cleanup.wait()

    async def run():
        async for chunk in admin_debug._guarded(
            body, service="render", cleanup=cleanup, gate=gate
        ):
            chunks.append(chunk)

    running = asyncio.create_task(run())
    try:
        await cleanup_started.wait()
        assert gate.locked()
        assert "event: done" not in "".join(chunks)
        allow_cleanup.set()
        await running
    finally:
        allow_cleanup.set()
        await running
    assert not gate.locked()
    events = _parse_sse("".join(chunks))
    if failure is None:
        assert _pick(events, "done")[0]["ok"] is True
    else:
        assert _pick(events, "error")[0]["code"] == "RENDER_BUSY"
        assert _pick(events, "error")[0]["retryable"] is True
        assert not _pick(events, "done")


@pytest.mark.asyncio
async def test_render_cleanup_failure_still_releases_gate():
    gate = asyncio.Semaphore(1)

    async def body(_watch):
        yield admin_debug._sse("meta", {"service": "render"})

    async def cleanup():
        assert gate.locked()
        raise RuntimeError("cleanup failed")

    with pytest.raises(RuntimeError, match="cleanup failed"):
        async for _ in admin_debug._guarded(
            body, service="render", cleanup=cleanup, gate=gate
        ):
            pass
    assert not gate.locked()


@pytest.mark.asyncio
async def test_render_cancel_scope_keeps_gate_until_cleanup_finishes():
    gate = asyncio.Semaphore(1)
    waiting = asyncio.Event()
    cleaned = False

    async def body(_watch):
        yield admin_debug._sse("meta", {"service": "render"})
        waiting.set()
        await asyncio.Event().wait()

    async def cleanup():
        nonlocal cleaned
        assert gate.locked()
        await asyncio.sleep(0)
        assert gate.locked()
        cleaned = True

    with CancelScope() as scope:
        async def cancel():
            await waiting.wait()
            scope.cancel()

        cancelling = asyncio.create_task(cancel())
        try:
            async for _ in admin_debug._guarded(
                body, service="render", cleanup=cleanup, gate=gate
            ):
                pass
        finally:
            await cancelling
    assert cleaned
    assert not gate.locked()
