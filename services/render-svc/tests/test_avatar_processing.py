from __future__ import annotations

import os
import sys
from pathlib import Path

from dh_render.avatar_processing import (
    REQUIRED_AVATAR_PATHS,
    is_prepared_flashhead_avatar,
    prepare_avatar,
)
from dh_render.config import Settings


def settings(runtime_root: Path) -> Settings:
    return Settings(
        runtime_root=str(runtime_root),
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


def create_prepared_avatar(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name in REQUIRED_AVATAR_PATHS:
        path = target / name
        path.mkdir() if "." not in name else path.touch()


async def test_preprocessor_runs_as_module_with_livetalking_import_paths(
    tmp_path, monkeypatch
) -> None:
    script = tmp_path / "avatars" / "musetalk" / "genavatar.py"
    script.parent.mkdir(parents=True)
    script.touch()
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    target = tmp_path / "data" / "avatars" / "av_new"
    captured: dict[str, object] = {}

    class Process:
        returncode = 0

        async def communicate(self):
            create_prepared_avatar(target)
            return b"Avatar generated", None

    async def create_process(*args, **kwargs):
        captured["args"] = args
        captured["cwd"] = kwargs["cwd"]
        captured["env"] = kwargs["env"]
        return Process()

    monkeypatch.setattr("asyncio.create_subprocess_exec", create_process)
    await prepare_avatar(settings(tmp_path), "av_new", source)

    args = captured["args"]
    assert args[:3] == (sys.executable, "-m", "avatars.musetalk.genavatar")
    assert captured["cwd"] == tmp_path.resolve()
    python_path = captured["env"]["PYTHONPATH"].split(os.pathsep)
    assert python_path[:2] == [
        str(tmp_path.resolve()),
        str(tmp_path.resolve() / "avatars" / "musetalk" / "utils"),
    ]


async def test_prepared_avatar_is_idempotent(tmp_path, monkeypatch) -> None:
    script = tmp_path / "avatars" / "musetalk" / "genavatar.py"
    script.parent.mkdir(parents=True)
    script.touch()
    target = tmp_path / "data" / "avatars" / "av_ready"
    create_prepared_avatar(target)

    called = False

    async def create_process(*_args, **_kwargs):
        nonlocal called
        called = True

    monkeypatch.setattr("asyncio.create_subprocess_exec", create_process)
    await prepare_avatar(settings(tmp_path), "av_ready", tmp_path / "source.mp4")

    assert called is False


async def test_flashhead_preparer_stores_reference_image_atomically(tmp_path) -> None:
    source = tmp_path / "portrait.jpg"
    source.write_bytes(b"image")
    config = settings(tmp_path)
    object.__setattr__(config, "backend", "flashhead")

    await prepare_avatar(config, "av_flash", source)

    target = tmp_path / "data" / "avatars" / "av_flash"
    assert is_prepared_flashhead_avatar(target)
    assert (target / "source.jpg").read_bytes() == b"image"
    assert '"backend": "flashhead"' in (target / "avatar.json").read_text("utf-8")
