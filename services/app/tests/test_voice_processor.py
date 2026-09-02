from __future__ import annotations

import httpx

from dh_app.admin.voice_processor import submit_voice_to_tts


async def test_submit_voice_streams_multipart_with_optional_text(monkeypatch, tmp_path):
    captured = {}

    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, *, params, content, headers):
            body = b"".join([chunk async for chunk in content])
            captured.update(url=url, params=params, body=body, headers=headers)
            return httpx.Response(200, request=httpx.Request("POST", url))

    monkeypatch.setattr("dh_app.admin.voice_processor.httpx.AsyncClient", FakeClient)
    source = tmp_path / "voice.wav"
    source.write_bytes(b"RIFF-audio")

    await submit_voice_to_tts("vo_test", source, "逐字参考文本。")

    assert captured["url"].endswith("/v1/voices/vo_test/register")
    assert captured["params"] == {"extension": ".wav"}
    assert captured["headers"]["Content-Type"].startswith("multipart/form-data; boundary=")
    assert "逐字参考文本。".encode() in captured["body"]
    assert b"RIFF-audio" in captured["body"]


async def test_submit_voice_treats_duplicate_as_completed(monkeypatch, tmp_path):
    class FakeClient:
        def __init__(self, **_kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def post(self, url, **_kwargs):
            return httpx.Response(409, request=httpx.Request("POST", url))

    monkeypatch.setattr("dh_app.admin.voice_processor.httpx.AsyncClient", FakeClient)
    source = tmp_path / "voice.wav"
    source.write_bytes(b"RIFF-audio")

    await submit_voice_to_tts("vo_test", source, None)
