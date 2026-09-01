from __future__ import annotations

import httpx
import pytest

from dh_app.admin import builtin_assets
from dh_app.admin.builtin_assets import BuiltinPreviewError, fetch_builtin_preview
from dh_app.config import settings


def _patch_transport(monkeypatch, handler) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    original = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(record)
        return original(*args, **kwargs)

    monkeypatch.setattr(builtin_assets.httpx, "AsyncClient", factory)
    return seen


@pytest.mark.anyio
async def test_avatar_preview_routes_to_the_backend_specific_renderer(monkeypatch):
    monkeypatch.setattr(settings, "flashhead_render_endpoint", "http://render-fh:19005")
    seen = _patch_transport(
        monkeypatch,
        lambda _request: httpx.Response(200, content=b"img", headers={"content-type": "image/png"}),
    )

    payload, media_type = await fetch_builtin_preview("avatar", "default", "flashhead")

    assert (payload, media_type) == (b"img", "image/png")
    assert str(seen[0].url) == "http://render-fh:19005/v1/avatars/default/preview"


@pytest.mark.anyio
async def test_voice_preview_routes_to_tts(monkeypatch):
    monkeypatch.setattr(settings, "tts_endpoint", "http://tts:19003")
    seen = _patch_transport(
        monkeypatch,
        lambda _request: httpx.Response(
            200, content=b"wav", headers={"content-type": "audio/wav; charset=binary"}
        ),
    )

    payload, media_type = await fetch_builtin_preview("voice", "voice_default", "musetalk")

    assert (payload, media_type) == (b"wav", "audio/wav")
    assert str(seen[0].url) == "http://tts:19003/v1/voices/voice_default/preview"


@pytest.mark.anyio
async def test_missing_downstream_asset_maps_to_404(monkeypatch):
    _patch_transport(monkeypatch, lambda _request: httpx.Response(404))

    with pytest.raises(BuiltinPreviewError) as excinfo:
        await fetch_builtin_preview("voice", "voice_default", "musetalk")
    assert excinfo.value.status_code == 404


@pytest.mark.anyio
async def test_downstream_failure_maps_to_502(monkeypatch):
    _patch_transport(monkeypatch, lambda _request: httpx.Response(500))

    with pytest.raises(BuiltinPreviewError) as excinfo:
        await fetch_builtin_preview("avatar", "default", "musetalk")
    assert excinfo.value.status_code == 502


@pytest.mark.anyio
async def test_unreachable_downstream_maps_to_503(monkeypatch):
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    _patch_transport(monkeypatch, refuse)

    with pytest.raises(BuiltinPreviewError) as excinfo:
        await fetch_builtin_preview("avatar", "default", "musetalk")
    assert excinfo.value.status_code == 503


@pytest.mark.anyio
async def test_unexpected_media_type_is_rejected(monkeypatch):
    # 下游若回了 HTML 错误页而非素材，宁可报错也不要把它塞进 <img>。
    _patch_transport(
        monkeypatch,
        lambda _request: httpx.Response(
            200, content=b"<html>", headers={"content-type": "text/html"}
        ),
    )

    with pytest.raises(BuiltinPreviewError) as excinfo:
        await fetch_builtin_preview("avatar", "default", "musetalk")
    assert excinfo.value.status_code == 502


@pytest.mark.anyio
async def test_oversized_preview_is_rejected(monkeypatch):
    monkeypatch.setattr(builtin_assets, "MAX_PREVIEW_BYTES", 8)
    _patch_transport(
        monkeypatch,
        lambda _request: httpx.Response(
            200, content=b"x" * 64, headers={"content-type": "image/png"}
        ),
    )

    with pytest.raises(BuiltinPreviewError) as excinfo:
        await fetch_builtin_preview("avatar", "default", "musetalk")
    assert excinfo.value.status_code == 502


@pytest.mark.anyio
async def test_knowledge_has_no_downstream_route():
    with pytest.raises(BuiltinPreviewError) as excinfo:
        await fetch_builtin_preview("knowledge", "kb_default", "musetalk")
    assert excinfo.value.status_code == 404
