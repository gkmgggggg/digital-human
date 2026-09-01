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


def settings(runtime_root: Path, code_root: Path | None = None) -> Settings:
    return Settings(
        runtime_root=str(runtime_root),
        musetalk_code_root=str(code_root if code_root is not None else runtime_root),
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
    # 代码与数据分置：vendored 运行时在仓库内，权重与形象在部署机上。
    code_root = tmp_path / "vendor"
    data_root = tmp_path / "data-root"
    data_root.mkdir()
    script = code_root / "avatars" / "musetalk" / "genavatar.py"
    script.parent.mkdir(parents=True)
    script.touch()
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    target = data_root / "data" / "avatars" / "av_new"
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
    await prepare_avatar(settings(data_root, code_root), "av_new", source)

    args = captured["args"]
    assert args[:3] == (sys.executable, "-m", "avatars.musetalk.genavatar")
    # 权重按工作目录相对解析，因此子进程必须落在数据根而非 vendored 代码里
    assert captured["cwd"] == data_root.resolve()
    # 模块与 face_detection 的动态 import 都要从 vendored 代码根解析
    python_path = captured["env"]["PYTHONPATH"].split(os.pathsep)
    assert python_path[:2] == [
        str(code_root.resolve()),
        str(code_root.resolve() / "avatars" / "musetalk" / "utils"),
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


def test_default_musetalk_code_root_points_at_vendored_runtime() -> None:
    """vendored 运行时必须随仓库存在，否则 MuseTalk 后端在部署机上起不来。

    历史上这段代码来自部署机的 ~/projects/LiveTalking 工作树，删除该目录会让服务失效；
    现在它随仓库分发，此测试锁住这个契约。来源与改动见 vendor/livetalking/NOTICE.md。
    """
    code_root = Path(Settings.__dataclass_fields__["musetalk_code_root"].default_factory())
    assert (code_root / "avatars" / "musetalk_avatar.py").is_file()
    assert (code_root / "avatars" / "musetalk" / "genavatar.py").is_file()
    assert (code_root / "registry.py").is_file()
    assert (code_root / "LICENSE").is_file()


def test_vendored_runtime_has_no_tts_or_streamout_dependency() -> None:
    """BaseAvatar 曾在构造时动态 import tts.* 与 streamout.*，使两个无关目录成为硬依赖。

    dh_render 自己负责音频输入与编码输出，这些插件永远空闲。移除后 vendor 体积和
    依赖面都变小，此测试防止将来同步上游时又把这段带回来。
    """
    code_root = Path(Settings.__dataclass_fields__["musetalk_code_root"].default_factory())
    source = (code_root / "avatars" / "base_avatar.py").read_text(encoding="utf-8")
    assert "importlib.import_module(_tts_modules" not in source
    assert "importlib.import_module(_output_modules" not in source
    assert not (code_root / "tts").exists()
    assert not (code_root / "streamout").exists()
