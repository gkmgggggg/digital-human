from __future__ import annotations

import asyncio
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


def is_prepared_avatar(path: Path) -> bool:
    return path.is_dir() and all((path / name).exists() for name in REQUIRED_AVATAR_PATHS)


async def prepare_avatar(settings: Settings, avatar_id: str, source: Path) -> None:
    root = Path(settings.runtime_root).resolve()
    script = root / "avatars" / "musetalk" / "genavatar.py"
    avatars_root = root / "data" / "avatars"
    target = avatars_root / avatar_id
    if not script.is_file():
        raise RuntimeError(f"MuseTalk avatar processor does not exist: {script}")
    if is_prepared_avatar(target):
        return
    if target.exists():
        await asyncio.to_thread(shutil.rmtree, target)

    process_env = os.environ.copy()
    python_paths = [str(root), str(root / "avatars" / "musetalk" / "utils")]
    if existing_python_path := process_env.get("PYTHONPATH"):
        python_paths.append(existing_python_path)
    process_env["PYTHONPATH"] = os.pathsep.join(python_paths)

    prepared_source = source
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
    if process.returncode != 0 or not is_prepared_avatar(target):
        await asyncio.to_thread(shutil.rmtree, target, True)
        detail = output[-2000:] if output else f"processor exited with code {process.returncode}"
        raise RuntimeError(detail)
