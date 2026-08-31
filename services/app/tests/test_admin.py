from __future__ import annotations

import time
import uuid

from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from dh_app.config import settings
from dh_app.main import app


def _configured_client(monkeypatch, tmp_path):
    async def prepared(_resource_id, _source, _render_backend):
        return None

    monkeypatch.setattr(
        "dh_app.admin.avatar_processor.submit_avatar_to_renderer", prepared
    )
    monkeypatch.setattr(settings, "admin_username", "operator")
    monkeypatch.setattr(settings, "admin_password_hash", PasswordHasher().hash("safe-password"))
    monkeypatch.setattr(settings, "admin_session_secret", "test-session-secret")
    monkeypatch.setattr(settings, "admin_asset_dir", str(tmp_path / "assets"))
    return TestClient(app)


def _wait_for_avatar_status(client: TestClient, avatar_id: str, status: str) -> dict:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        items = client.get(f"/api/admin/avatars?search={avatar_id}").json()["items"]
        if items and items[0]["processingStatus"] == status:
            return items[0]
        time.sleep(0.01)
    raise AssertionError(f"avatar {avatar_id} did not reach {status}")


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


def test_avatar_lifecycle_and_authenticated_preview(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        created = client.post(
            "/api/admin/avatars",
            headers={"X-CSRF-Token": csrf},
            data={"name": "展厅讲解员", "description": "正面半身待机素材"},
            files={"file": ("guide.mp4", b"avatar-video", "video/mp4")},
        )
        assert created.status_code == 200
        avatar = created.json()
        assert avatar["enabled"] is True
        assert avatar["processingStatus"] == "processing"
        assert avatar["renderBackend"] == "musetalk"
        assert avatar["previewUrl"].endswith(f"/{avatar['id']}/content")

        ready = _wait_for_avatar_status(client, avatar["id"], "ready")
        assert ready["processingCode"] is None

        searched = client.get(f"/api/admin/avatars?search={avatar['id']}")
        assert [item["id"] for item in searched.json()["items"]] == [avatar["id"]]

        preview = client.get(avatar["previewUrl"])
        assert preview.status_code == 200
        assert preview.headers["content-type"].startswith("video/mp4")
        assert preview.content == b"avatar-video"

        disabled = client.patch(
            f"/api/admin/avatars/{avatar['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"enabled": False},
        )
        assert disabled.status_code == 200
        assert disabled.json()["enabled"] is False

        enabled = client.patch(
            f"/api/admin/avatars/{avatar['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"enabled": True},
        )
        assert enabled.status_code == 200
        assert enabled.json()["enabled"] is True

        deleted = client.delete(
            f"/api/admin/avatars/{avatar['id']}",
            headers={"X-CSRF-Token": csrf},
        )
        assert deleted.status_code == 200
        assert deleted.json() == {"ok": True}
        assert client.get(avatar["previewUrl"]).status_code == 404
        assert all(
            item["id"] != avatar["id"]
            for item in client.get("/api/admin/avatars").json()["items"]
        )


def test_flashhead_avatar_uses_isolated_processor(monkeypatch, tmp_path):
    captured = {}

    async def prepared(resource_id, source, render_backend):
        captured.update(
            resource_id=resource_id,
            source=source.name,
            render_backend=render_backend,
        )

    with _configured_client(monkeypatch, tmp_path) as client:
        monkeypatch.setattr(
            "dh_app.admin.avatar_processor.submit_avatar_to_renderer", prepared
        )
        csrf = _login(client)
        created = client.post(
            "/api/admin/avatars",
            headers={"X-CSRF-Token": csrf},
            data={"name": "参考图形象", "renderBackend": "flashhead"},
            files={"file": ("portrait.jpg", b"image", "image/jpeg")},
        )
        assert created.status_code == 200
        payload = created.json()
        assert payload["renderBackend"] == "flashhead"
        _wait_for_avatar_status(client, payload["id"], "ready")
        assert captured == {
            "resource_id": payload["id"],
            "source": f"{payload['id']}.jpg",
            "render_backend": "flashhead",
        }


def test_avatar_list_filters_by_backend_and_paginates(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        created = []
        for index in range(2):
            created.append(
                client.post(
                    "/api/admin/avatars",
                    headers={"X-CSRF-Token": csrf},
                    data={"name": f"视频形象 {index}"},
                    files={"file": (f"guide{index}.mp4", b"avatar-video", "video/mp4")},
                ).json()
            )
        flashhead = client.post(
            "/api/admin/avatars",
            headers={"X-CSRF-Token": csrf},
            data={"name": "参考图形象", "renderBackend": "flashhead"},
            files={"file": ("portrait.jpg", b"image", "image/jpeg")},
        ).json()

        filtered = client.get("/api/admin/avatars?renderBackend=flashhead&pageSize=100")
        assert filtered.status_code == 200
        flashhead_items = filtered.json()["items"]
        assert flashhead["id"] in {item["id"] for item in flashhead_items}
        assert {item["renderBackend"] for item in flashhead_items} == {"flashhead"}

        musetalk = client.get("/api/admin/avatars?renderBackend=musetalk&pageSize=100").json()
        musetalk_ids = {item["id"] for item in musetalk["items"]}
        assert {avatar["id"] for avatar in created} <= musetalk_ids
        assert flashhead["id"] not in musetalk_ids

        first_page = client.get("/api/admin/avatars?page=1&pageSize=2").json()
        assert first_page["pageSize"] == 2
        assert len(first_page["items"]) == 2
        second_page = client.get("/api/admin/avatars?page=2&pageSize=2").json()
        assert second_page["page"] == 2
        assert first_page["total"] == second_page["total"] >= 4
        assert not {item["id"] for item in first_page["items"]} & {
            item["id"] for item in second_page["items"]
        }

        invalid = client.get("/api/admin/avatars?renderBackend=unknown")
        assert invalid.status_code == 422


def test_avatar_rename_persists(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        avatar = client.post(
            "/api/admin/avatars",
            headers={"X-CSRF-Token": csrf},
            data={"name": "旧名称", "description": "旧说明"},
            files={"file": ("guide.mp4", b"avatar-video", "video/mp4")},
        ).json()

        updated = client.patch(
            f"/api/admin/avatars/{avatar['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"name": "展厅讲解员", "description": "更新后的说明"},
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "展厅讲解员"
        assert updated.json()["description"] == "更新后的说明"

        listed = client.get(f"/api/admin/avatars?search={avatar['id']}").json()["items"][0]
        assert listed["name"] == "展厅讲解员"
        assert listed["description"] == "更新后的说明"


def test_flashhead_avatar_rejects_video(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        response = client.post(
            "/api/admin/avatars",
            headers={"X-CSRF-Token": csrf},
            data={"name": "错误素材", "renderBackend": "flashhead"},
            files={"file": ("portrait.mp4", b"video", "video/mp4")},
        )
        assert response.status_code == 422
        assert "PNG 或 JPG" in response.json()["message"]


def test_default_avatar_cannot_be_disabled(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        response = client.patch(
            "/api/admin/avatars/default",
            headers={"X-CSRF-Token": csrf},
            json={"enabled": False},
        )
        assert response.status_code == 409
        assert response.json()["message"] == "默认资源不能停用，请先更换默认绑定"


def test_avatar_preprocessing_failure_is_reported(monkeypatch, tmp_path):
    async def failed(_resource_id, _source, _render_backend):
        raise RuntimeError("no face detected")

    with _configured_client(monkeypatch, tmp_path) as client:
        monkeypatch.setattr(
            "dh_app.admin.avatar_processor.submit_avatar_to_renderer", failed
        )
        csrf = _login(client)
        created = client.post(
            "/api/admin/avatars",
            headers={"X-CSRF-Token": csrf},
            data={"name": "无效形象"},
            files={"file": ("invalid.mp4", b"video", "video/mp4")},
        ).json()

        failed_avatar = _wait_for_avatar_status(client, created["id"], "failed")
        assert failed_avatar["processingCode"] == "AVATAR_PREPROCESSING_FAILED"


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
