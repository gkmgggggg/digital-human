"""控制 WebSocket 与 WebRTC 信令端点测试。"""

import pytest
from fastapi.testclient import TestClient

from dh_app.main import app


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
        assert ready["transport"] == "webrtc"
        assert ready["iceServers"] == []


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


def test_webrtc_offer_rejects_unknown_session(client):
    response = client.post(
        "/api/webrtc/offer/s_doesnotexist",
        json={"type": "offer", "sdp": "v=0\r\n"},
    )
    assert response.status_code == 404


def test_webrtc_offer_requires_offer_type(client):
    with client.websocket_connect("/ws/control") as ctrl:
        sid = ctrl.receive_json()["sessionId"]
        response = client.post(
            f"/api/webrtc/offer/{sid}",
            json={"type": "answer", "sdp": "v=0\r\n"},
        )
        assert response.status_code == 422


async def test_webrtc_offer_returns_answer(monkeypatch):
    from dh_app.api import ws as ws_api
    from dh_app.session import registry

    class FakePeerConnection:
        connectionState = "new"
        localDescription = None

        def __init__(self, _configuration):
            self.handlers = {}

        def on(self, event):
            def register(handler):
                self.handlers[event] = handler
                return handler

            return register

        async def setRemoteDescription(self, description):
            self.remote_description = description

        async def createAnswer(self):
            return type("Description", (), {"sdp": "v=0\r\nanswer", "type": "answer"})()

        async def setLocalDescription(self, description):
            self.localDescription = description

        async def close(self):
            self.connectionState = "closed"

    class FakeControl:
        async def send_text(self, _message):
            pass

    monkeypatch.setattr(ws_api, "RTCPeerConnection", FakePeerConnection)
    session = registry.create(FakeControl())  # type: ignore[arg-type]
    try:
        response = await ws_api.webrtc_offer(
            session.id,
            ws_api.WebRTCOffer(type="offer", sdp="v=0\r\noffer"),
        )
        assert response.model_dump() == {"type": "answer", "sdp": "v=0\r\nanswer"}
    finally:
        await registry.drop(session.id)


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
