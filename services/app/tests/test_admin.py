from __future__ import annotations

import uuid

from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from dh_app.config import settings
from dh_app.main import app


def _configured_client(monkeypatch, tmp_path):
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
    assert response.cookies.get("dh_admin_session")
    return response.json()["csrfToken"]


def test_admin_requires_configuration(monkeypatch):
    monkeypatch.setattr(settings, "admin_username", "")
    monkeypatch.setattr(settings, "admin_password_hash", "")
    monkeypatch.setattr(settings, "admin_session_secret", "")
    with TestClient(app) as client:
        response = client.post(
            "/api/admin/auth/login",
            json={"username": "admin", "password": "password"},
        )
    assert response.status_code == 503
    assert response.json()["code"] == "ADMIN_NOT_CONFIGURED"


def test_login_session_and_csrf(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        assert client.get("/api/admin/overview").status_code == 401
        csrf = _login(client)
        session = client.get("/api/admin/auth/session")
        assert session.status_code == 200
        assert session.json()["username"] == "operator"
        rejected = client.put(
            "/api/admin/defaults",
            json={"avatarId": "default", "voiceId": "voice_default", "kbId": "kb_default"},
        )
        assert rejected.status_code == 403
        accepted = client.put(
            "/api/admin/defaults",
            headers={"X-CSRF-Token": csrf},
            json={"avatarId": "default", "voiceId": "voice_default", "kbId": "kb_default"},
        )
        assert accepted.status_code == 200


def test_voice_upload_is_blocked_until_processor_exists(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        resource_name = f"测试音色-{uuid.uuid4().hex[:6]}"
        response = client.post(
            "/api/admin/voices",
            headers={"X-CSRF-Token": csrf},
            data={
                "name": resource_name,
                "referenceText": "这是一段经过授权的参考文本。",
                "authorized": "true",
            },
            files={"file": ("voice.wav", b"RIFF-test-wave", "audio/wav")},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["processingStatus"] == "blocked"
        assert payload["processingCode"] == "PROCESSOR_NOT_CONFIGURED"
        assert payload["authorized"] is True
        preview = client.get(payload["previewUrl"])
        assert preview.status_code == 200
        assert preview.content == b"RIFF-test-wave"

        listed = client.get("/api/admin/voices")
        assert listed.status_code == 200
        assert any(item["id"] == payload["id"] for item in listed.json()["items"])


def test_avatar_upload_rejects_mismatched_mime(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        response = client.post(
            "/api/admin/avatars",
            headers={"X-CSRF-Token": csrf},
            data={"name": "MIME 校验"},
            files={"file": ("avatar.mp4", b"not-a-video", "text/plain")},
        )
        assert response.status_code == 415
        assert response.json()["code"] == "INVALID_MIME_TYPE"


def test_persona_publish_changes_new_session_profile(monkeypatch, tmp_path):
    from dh_app.admin.service import resolve_session_profile

    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        response = client.post(
            "/api/admin/personas",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "测试接待人设",
                "systemPrompt": "你是测试接待员。",
                "welcomeMessage": "欢迎进入测试环境。",
            },
        )
        assert response.status_code == 200
        persona_id = response.json()["id"]
        published = client.post(
            f"/api/admin/personas/{persona_id}/publish",
            headers={"X-CSRF-Token": csrf},
        )
        assert published.status_code == 200

        import asyncio

        profile = asyncio.run(resolve_session_profile(None, None, None))
        assert profile.system_prompt == "你是测试接待员。"
        assert profile.welcome_message == "欢迎进入测试环境。"
