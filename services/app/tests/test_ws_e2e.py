"""控制通道与媒体通道的端到端测试。"""
import json
import struct

import pytest
from fastapi.testclient import TestClient

from dh_app.main import app
from dh_app.media.framing import Frame, FrameType


@pytest.fixture
def client():
    return TestClient(app)


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200 and r.json()["status"] == "ok"


def test_control_handshake(client):
    with client.websocket_connect("/ws/control") as ws:
        ready = ws.receive_json()
        assert ready["type"] == "session.ready"
        assert ready["sessionId"].startswith("s_")
        assert ready["micSampleRate"] == 16000
        assert ready["audioSampleRate"] == 24000


def test_session_start_moves_to_listening(client):
    from dh_app.session import registry

    with client.websocket_connect("/ws/control") as ws:
        sid = ws.receive_json()["sessionId"]
        ws.send_json({"type": "session.start"})
        msg = ws.receive_json()
        assert msg == {"type": "state", "value": "listening"}
        assert registry.get(sid).avatar_id == "default"


def test_bad_message_returns_error_not_crash(client):
    with client.websocket_connect("/ws/control") as ws:
        ws.receive_json()
        ws.send_text('{"type":"nonsense"}')
        err = ws.receive_json()
        assert err["type"] == "error" and err["code"] == "BAD_MESSAGE"
        # 连接必须存活，单条坏消息不应杀死会话
        ws.send_json({"type": "session.start"})
        assert ws.receive_json()["type"] == "state"


def test_text_input_moves_to_thinking(client):
    with client.websocket_connect("/ws/control") as ws:
        ws.receive_json()
        ws.send_json({"type": "session.start"})
        ws.receive_json()
        ws.send_json({"type": "text.input", "text": "你好"})
        assert ws.receive_json() == {"type": "state", "value": "thinking"}


def test_media_channel_rejects_unknown_session(client):
    with pytest.raises(Exception):
        with client.websocket_connect("/ws/media/s_doesnotexist"):
            pass


def test_media_channel_accepts_uplink_pcm(client):
    with client.websocket_connect("/ws/control") as ctrl:
        sid = ctrl.receive_json()["sessionId"]
        with client.websocket_connect(f"/ws/media/{sid}") as media:
            pcm = b"\x00\x01" * 320  # 20ms @16k mono s16
            media.send_bytes(Frame(FrameType.MIC_AUDIO, 0, pcm).encode())
            media.send_bytes(Frame(FrameType.MIC_AUDIO, 20_000, pcm).encode())


def test_media_channel_survives_malformed_frame(client):
    """坏帧只应被记录并忽略，不能杀死媒体通道。"""
    with client.websocket_connect("/ws/control") as ctrl:
        sid = ctrl.receive_json()["sessionId"]
        with client.websocket_connect(f"/ws/media/{sid}") as media:
            media.send_bytes(b"\xff\xff")  # 过短
            media.send_bytes(struct.pack(">BQI", 0xFF, 0, 0))  # 未知类型
            good = Frame(FrameType.MIC_AUDIO, 0, b"\x00" * 640).encode()
            media.send_bytes(good)


def test_interrupt_without_speech_is_safe(client):
    """未在发言时收到 interrupt 不应报错。"""
    with client.websocket_connect("/ws/control") as ws:
        ws.receive_json()
        ws.send_json({"type": "session.start"})
        ws.receive_json()
        ws.send_json({"type": "interrupt"})
        ws.send_json({"type": "text.input", "text": "还活着吗"})
        assert ws.receive_json()["type"] == "state"


def test_session_registry_cleanup(client):
    from dh_app.session import registry

    before = len(registry)
    with client.websocket_connect("/ws/control") as ws:
        ws.receive_json()
        assert len(registry) == before + 1
    assert len(registry) == before
