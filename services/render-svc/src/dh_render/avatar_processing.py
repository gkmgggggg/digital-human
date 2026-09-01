from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

from .config import Settings

REQUIRED_AVATAR_PATHS = (
    "full_imgs",
    "mask",
    "coords.pkl",
    "mask_coords.pkl",
    "latents.pt",
)


def is_prepared_musetalk_avatar(path: Path) -> bool:
    return path.is_dir() and all((path / name).exists() for name in REQUIRED_AVATAR_PATHS)


def is_prepared_flashhead_avatar(path: Path) -> bool:
    if not path.is_dir() or not (path / "avatar.json").is_file():
        return False
    return any((path / f"source{suffix}").is_file() for suffix in (".png", ".jpg", ".jpeg"))


def is_prepared_avatar(path: Path, backend: str = "musetalk") -> bool:
    if backend == "flashhead":
        return is_prepared_flashhead_avatar(path)
    return is_prepared_musetalk_avatar(path)


async def prepare_avatar(settings: Settings, avatar_id: str, source: Path) -> None:
    if settings.backend == "flashhead":
        await prepare_flashhead_avatar(settings, avatar_id, source)
        return
    await prepare_musetalk_avatar(settings, avatar_id, source)


async def prepare_musetalk_avatar(settings: Settings, avatar_id: str, source: Path) -> None:
    root = Path(settings.runtime_root).resolve()
    code_root = Path(settings.musetalk_code_root).resolve()
    script = code_root / "avatars" / "musetalk" / "genavatar.py"
    avatars_root = root / "data" / "avatars"
    target = avatars_root / avatar_id
    if not script.is_file():
        raise RuntimeError(f"MuseTalk avatar processor does not exist: {script}")
    if is_prepared_musetalk_avatar(target):
        return
    if target.exists():
        await asyncio.to_thread(shutil.rmtree, target)

    process_env = os.environ.copy()
    # face_detection resolves submodules through a dynamic string import, so its
    # parent directory has to stay importable as a top-level package.
    python_paths = [str(code_root), str(code_root / "avatars" / "musetalk" / "utils")]
    if existing_python_path := process_env.get("PYTHONPATH"):
        python_paths.append(existing_python_path)
    process_env["PYTHONPATH"] = os.pathsep.join(python_paths)

    prepared_source = source.parent if source.suffix.lower() in {".png", ".jpg", ".jpeg"} else source
    if source.is_file() and source.suffix.lower() == ".webm":
        prepared_source = source.with_suffix(".mp4")
        conversion = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-r",
            "25",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(prepared_source),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        output, _ = await conversion.communicate()
        if conversion.returncode != 0:
            raise RuntimeError(
                output.decode("utf-8", errors="replace")[-2000:]
                or "ffmpeg could not convert the WEBM avatar source"
            )

    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "avatars.musetalk.genavatar",
        "--file",
        str(prepared_source),
        "--avatar_id",
        avatar_id,
        "--save_path",
        str(avatars_root),
        "--version",
        "v15",
        cwd=root,
        env=process_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        stdout, _ = await asyncio.wait_for(
            process.communicate(), timeout=settings.avatar_prepare_timeout_s
        )
    except asyncio.CancelledError:
        process.kill()
        await process.wait()
        await asyncio.to_thread(shutil.rmtree, target, True)
        raise
    except TimeoutError:
        process.kill()
        await process.wait()
        await asyncio.to_thread(shutil.rmtree, target, True)
        raise RuntimeError("MuseTalk avatar preprocessing timed out") from None

    output = stdout.decode("utf-8", errors="replace").strip()
    if process.returncode != 0 or not is_prepared_musetalk_avatar(target):
        await asyncio.to_thread(shutil.rmtree, target, True)
        detail = output[-2000:] if output else f"processor exited with code {process.returncode}"
        raise RuntimeError(detail)


async def prepare_flashhead_avatar(
    settings: Settings, avatar_id: str, source: Path
) -> None:
    if not source.is_file() or source.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        raise RuntimeError("FlashHead avatar source must be a PNG or JPG image")
    root = Path(settings.runtime_root).resolve()
    avatars_root = root / "data" / "avatars"
    target = avatars_root / avatar_id
    if is_prepared_flashhead_avatar(target):
        return
    staging = avatars_root / f".{avatar_id}.preparing"
    await asyncio.to_thread(shutil.rmtree, staging, True)
    await asyncio.to_thread(staging.mkdir, parents=True, exist_ok=False)
    try:
        destination = staging / f"source{source.suffix.lower()}"
        await asyncio.to_thread(shutil.copy2, source, destination)
        manifest = json.dumps(
            {"avatarId": avatar_id, "backend": "flashhead", "source": destination.name},
            ensure_ascii=False,
        )
        await asyncio.to_thread((staging / "avatar.json").write_text, manifest, "utf-8")
        if target.exists():
            await asyncio.to_thread(shutil.rmtree, target)
        await asyncio.to_thread(staging.replace, target)
    except BaseException:
        await asyncio.to_thread(shutil.rmtree, staging, True)
        raise
