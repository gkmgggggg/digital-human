from __future__ import annotations

import time
import uuid

from argon2 import PasswordHasher
from fastapi.testclient import TestClient

from dh_app.admin.builtin_assets import BuiltinPreviewError
from dh_app.config import settings
from dh_app.main import app


def _configured_client(monkeypatch, tmp_path):
    async def prepared(_resource_id, _source, _render_backend):
        return None

    async def registered(_resource_id, _source, _reference_text):
        return None

    monkeypatch.setattr(
        "dh_app.admin.avatar_processor.submit_avatar_to_renderer", prepared
    )
    monkeypatch.setattr("dh_app.admin.voice_processor.submit_voice_to_tts", registered)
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


def _wait_for_voice_status(client: TestClient, voice_id: str, status: str) -> dict:
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        items = client.get(f"/api/admin/voices?search={voice_id}").json()["items"]
        if items and items[0]["processingStatus"] == status:
            return items[0]
        time.sleep(0.01)
    raise AssertionError(f"voice {voice_id} did not reach {status}")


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


def test_voice_upload_registers_without_reference_text(monkeypatch, tmp_path):
    captured = {}

    async def registered(resource_id, source, reference_text):
        captured.update(
            resource_id=resource_id,
            source=source.name,
            reference_text=reference_text,
        )

    with _configured_client(monkeypatch, tmp_path) as client:
        monkeypatch.setattr("dh_app.admin.voice_processor.submit_voice_to_tts", registered)
        csrf = _login(client)
        resource_name = f"测试音色-{uuid.uuid4().hex[:6]}"
        response = client.post(
            "/api/admin/voices",
            headers={"X-CSRF-Token": csrf},
            data={
                "name": resource_name,
                "authorized": "true",
            },
            files={"file": ("voice.wav", b"RIFF-test-wave", "audio/wav")},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["processingStatus"] == "processing"
        assert payload["processingCode"] is None
        assert payload["referenceText"] is None
        assert payload["authorized"] is True
        preview = client.get(payload["previewUrl"])
        assert preview.status_code == 200
        assert preview.content == b"RIFF-test-wave"

        ready = _wait_for_voice_status(client, payload["id"], "ready")
        assert ready["processingCode"] is None
        assert captured == {
            "resource_id": payload["id"],
            "source": f"{payload['id']}.wav",
            "reference_text": None,
        }

        listed = client.get("/api/admin/voices")
        assert listed.status_code == 200
        assert any(item["id"] == payload["id"] for item in listed.json()["items"])


def test_voice_list_paginates(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        for index in range(3):
            response = client.post(
                "/api/admin/voices",
                headers={"X-CSRF-Token": csrf},
                data={"name": f"分页音色 {index}", "authorized": "true"},
                files={"file": (f"voice-{index}.wav", b"RIFF-test-wave", "audio/wav")},
            )
            assert response.status_code == 200

        first = client.get("/api/admin/voices?page=1&pageSize=2").json()
        second = client.get("/api/admin/voices?page=2&pageSize=2").json()
        assert first["page"] == 1
        assert second["page"] == 2
        assert first["pageSize"] == second["pageSize"] == 2
        assert first["total"] == second["total"] >= 4
        assert not {item["id"] for item in first["items"]} & {
            item["id"] for item in second["items"]
        }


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


def test_persona_drafts_can_be_paginated_edited_and_deleted(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        created = []
        for index in range(3):
            response = client.post(
                "/api/admin/personas",
                headers={"X-CSRF-Token": csrf},
                json={
                    "name": f"分页草稿 {index}",
                    "systemPrompt": f"你是分页测试助手 {index}。",
                    "welcomeMessage": "欢迎测试。",
                },
            )
            assert response.status_code == 200
            created.append(response.json())

        first_page = client.get("/api/admin/personas?page=1&pageSize=2").json()
        second_page = client.get("/api/admin/personas?page=2&pageSize=2").json()
        assert first_page["page"] == 1
        assert first_page["pageSize"] == 2
        assert first_page["total"] >= 3
        assert len(first_page["items"]) == 2
        assert not {item["id"] for item in first_page["items"]} & {
            item["id"] for item in second_page["items"]
        }
        assert "published" in first_page

        draft = created[-1]
        updated = client.patch(
            f"/api/admin/personas/{draft['id']}",
            headers={"X-CSRF-Token": csrf},
            json={
                "name": "编辑后的草稿",
                "systemPrompt": "你是编辑后的测试助手。",
                "welcomeMessage": "编辑成功。",
            },
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "编辑后的草稿"
        assert updated.json()["systemPrompt"] == "你是编辑后的测试助手。"

        deleted = client.delete(
            f"/api/admin/personas/{draft['id']}",
            headers={"X-CSRF-Token": csrf},
        )
        assert deleted.status_code == 200
        assert deleted.json() == {"ok": True}


def test_published_persona_cannot_be_edited_or_deleted(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        csrf = _login(client)
        persona = client.post(
            "/api/admin/personas",
            headers={"X-CSRF-Token": csrf},
            json={"name": "受保护版本", "systemPrompt": "不可变。", "welcomeMessage": ""},
        ).json()
        client.post(
            f"/api/admin/personas/{persona['id']}/publish",
            headers={"X-CSRF-Token": csrf},
        )

        edited = client.patch(
            f"/api/admin/personas/{persona['id']}",
            headers={"X-CSRF-Token": csrf},
            json={"name": "不应生效"},
        )
        assert edited.status_code == 409
        assert edited.json()["message"] == "已发布版本不可编辑，请创建新版本"

        deleted = client.delete(
            f"/api/admin/personas/{persona['id']}",
            headers={"X-CSRF-Token": csrf},
        )
        assert deleted.status_code == 409
        assert deleted.json()["message"] == "已发布版本不可删除，请先发布其他版本"


def test_annotate_render_probes_marks_impact():
    """渲染后端离线时，detail 要说明有多少形象会因此建流失败。"""
    from dh_app.api.admin import _annotate_render_probes

    probes = [
        {"name": "Render · MuseTalk", "status": "offline", "detail": "ConnectError"},
        {"name": "Render · FlashHead", "status": "healthy", "detail": None},
        {"name": "ASR", "status": "offline", "detail": "ConnectError"},
    ]
    _annotate_render_probes(probes, {"musetalk": 3, "flashhead": 1})

    assert probes[0]["detail"] == "ConnectError · 3 个已就绪形象绑定该后端，选中后无法建流"
    # 健康的后端不加噪音，非渲染服务不受影响
    assert probes[1]["detail"] is None
    assert probes[2]["detail"] == "ConnectError"


def test_annotate_render_probes_without_bound_avatars():
    """互斥的另一个后端没有形象绑定时，离线是预期状态，不该读起来像故障。"""
    from dh_app.api.admin import _annotate_render_probes

    probes = [{"name": "Render · FlashHead", "status": "offline", "detail": None}]
    _annotate_render_probes(probes, {"musetalk": 2})

    assert probes[0]["detail"] == "当前没有形象绑定该后端"


def test_services_reports_render_backend_impact(monkeypatch, tmp_path):
    """/services 端点串起健康探测与形象统计，渲染后端离线时要带上影响面。"""
    import dh_app.api.admin as admin_module

    client = _configured_client(monkeypatch, tmp_path)
    # 开发者的 services/app/.env 可能把端点指向真实服务器，健康探测会打到线上实例，
    # 用例结果就随对端是否在跑而变。全部改指到必然拒绝连接的地址，让 offline 是确定的。
    unreachable = "http://127.0.0.1:1"
    for field in (
        "asr_endpoint",
        "llm_endpoint",
        "tts_endpoint",
        "render_endpoint",
        "flashhead_render_endpoint",
        "rag_endpoint",
    ):
        monkeypatch.setattr(settings, field, unreachable)
    monkeypatch.setattr(settings, "admin_health_timeout_s", 0.05)
    monkeypatch.setattr(settings, "admin_health_cache_seconds", 0.0)
    monkeypatch.setattr(admin_module, "_services_cache", None)

    _login(client)
    items = {item["name"]: item for item in client.get("/api/admin/services").json()["items"]}

    # 用例之间共享同一个测试库，形象数量不固定，因此按当前库里的真实状态断言。
    expected: dict[str, int] = {}
    for avatar in client.get("/api/admin/avatars?pageSize=100").json()["items"]:
        if avatar["enabled"] and avatar["processingStatus"] == "ready":
            backend = avatar["renderBackend"]
            expected[backend] = expected.get(backend, 0) + 1

    assert items["App"]["status"] == "healthy"
    for name, backend in (("Render · MuseTalk", "musetalk"), ("Render · FlashHead", "flashhead")):
        assert items[name]["status"] == "offline"
        bound = expected.get(backend, 0)
        if bound:
            assert f"{bound} 个已就绪形象绑定该后端" in items[name]["detail"]
        else:
            assert "没有形象绑定该后端" in items[name]["detail"]


def test_builtin_resources_preview_from_downstream(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        _login(client)
        avatar = next(
            item
            for item in client.get("/api/admin/avatars").json()["items"]
            if item["id"] == "default"
        )
        voice = next(
            item
            for item in client.get("/api/admin/voices").json()["items"]
            if item["id"] == "voice_default"
        )
        # 内置资源不持有文件，但预览地址仍要给出，否则后台只能看到一个置灰的按钮。
        assert avatar["previewUrl"] == "/api/admin/assets/default/content"
        assert avatar["previewMimeType"] == "image/*"
        assert voice["previewUrl"] == "/api/admin/assets/voice_default/content"
        assert voice["previewMimeType"] == "audio/*"

        calls: list[tuple[str, str, str]] = []

        async def fake_fetch(kind, resource_id, render_backend):
            calls.append((kind, resource_id, render_backend))
            return (b"\x89PNG\r\n", "image/png")

        monkeypatch.setattr("dh_app.api.admin.fetch_builtin_preview", fake_fetch)
        response = client.get(avatar["previewUrl"])
        assert response.status_code == 200
        assert response.content == b"\x89PNG\r\n"
        assert response.headers["content-type"].startswith("image/png")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert calls == [("avatar", "default", "musetalk")]


def test_builtin_preview_reports_downstream_outage(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        _login(client)

        async def unavailable(_kind, _resource_id, _render_backend):
            raise BuiltinPreviewError(503, "tts-svc 当前不可用")

        monkeypatch.setattr("dh_app.api.admin.fetch_builtin_preview", unavailable)
        response = client.get("/api/admin/assets/voice_default/content")
        assert response.status_code == 503
        assert response.json()["message"] == "tts-svc 当前不可用"


def test_builtin_knowledge_base_has_no_preview(monkeypatch, tmp_path):
    with _configured_client(monkeypatch, tmp_path) as client:
        _login(client)
        knowledge = next(
            item
            for item in client.get("/api/admin/knowledge-bases").json()["items"]
            if item["id"] == "kb_default"
        )
        # 知识库没有可回放的素材，不能给出一个必然 404 的预览地址。
        assert knowledge["previewUrl"] is None
        assert knowledge["previewMimeType"] is None
        assert client.get("/api/admin/assets/kb_default/content").status_code == 404


def test_session_detail_rounds_preserve_text_and_events(monkeypatch, tmp_path):
    from dh_app.admin.database import session_factory
    from dh_app.admin.models import ConversationEvent, ConversationRecord, ConversationTurn, utcnow

    sid = f"s_detail_{uuid.uuid4().hex[:8]}"

    async def seed():
        async with session_factory() as db:
            db.add(ConversationRecord(id=sid, state="ended"))
            await db.flush()
            for role, text in [("user", "测试提问"), ("assistant", "测试回答")]:
                db.add(
                    ConversationTurn(session_id=sid, utterance_id="u_detail", role=role, text=text)
                )
            for name, elapsed, value in [
                ("input_received", 100, None),
                ("input_final", 105, "text"),
                ("llm_request_started", 110, None),
                ("llm_first_delta", 150, None),
            ]:
                db.add(
                    ConversationEvent(
                        session_id=sid,
                        utterance_id="u_detail",
                        event=name,
                        value=value,
                        elapsed_ms=elapsed,
                        occurred_at=utcnow(),
                    )
                )
            await db.commit()

    with _configured_client(monkeypatch, tmp_path) as client:
        assert client.get(f"/api/admin/sessions/{sid}").status_code == 401
        _login(client)
        client.portal.call(seed)
        response = client.get(f"/api/admin/sessions/{sid}")
        assert response.status_code == 200
        detail = response.json()
        assert len(detail["turns"]) == 2
        assert len(detail["events"]) == 4
        round_ = detail["rounds"][0]
        assert round_["turnIds"] == [turn["id"] for turn in detail["turns"]]
        assert round_["inputType"] == "text"
        assert round_["status"] == "completed"
        metric = next(item for item in round_["metrics"] if item["stage"] == "llm_first_delta")
        assert metric == {
            "stage": "llm_first_delta",
            "durationMs": 40,
            "cumulativeMs": 50,
            "state": "measured",
        }
