from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _default_musetalk_code_root() -> str:
    """Vendored LiveTalking MuseTalk runtime shipped inside this repository.

    Layout: services/render-svc/{src/dh_render/config.py, vendor/livetalking}.
    """
    return str(Path(__file__).resolve().parents[2] / "vendor" / "livetalking")


@dataclass(slots=True, frozen=True)
class Settings:
    runtime_root: str
    default_avatar_id: str
    sample_rate: int
    render_sample_rate: int
    fps: int
    batch_size: int
    max_concurrency: int
    queue_size: int
    bitrate: int
    port: int
    backend: str = "musetalk"
    avatar_max_mb: int = 500
    avatar_prepare_timeout_s: int = 3600
    musetalk_code_root: str = field(default_factory=_default_musetalk_code_root)
    flashhead_ckpt_dir: str = "models/SoulX-FlashHead-1_3B"
    flashhead_wav2vec_dir: str = "models/wav2vec2-base-960h"
    flashhead_model_type: str = "lite"
    flashhead_seed: int = 9999
    flashhead_use_face_crop: bool = False
    flashhead_idle_seconds: int = 4

    def __post_init__(self) -> None:
        if self.sample_rate % self.fps:
            raise ValueError("DH_RENDER_SAMPLE_RATE must be divisible by DH_RENDER_FPS")
        if self.backend not in {"musetalk", "flashhead"}:
            raise ValueError("DH_RENDER_BACKEND must be musetalk or flashhead")
        if self.backend == "musetalk" and 50 % self.fps:
            raise ValueError("DH_RENDER_FPS must divide the 50 Hz MuseTalk audio cadence")
        if self.backend == "flashhead" and self.max_concurrency != 1:
            raise ValueError("FlashHead adapter currently requires DH_RENDER_MAX_CONCURRENCY=1")
        if self.flashhead_idle_seconds < 0:
            raise ValueError("DH_RENDER_FLASHHEAD_IDLE_SECONDS must not be negative")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            backend=os.getenv("DH_RENDER_BACKEND", "musetalk").lower(),
            runtime_root=os.getenv("DH_RENDER_RUNTIME_ROOT", "/runtime"),
            default_avatar_id=os.getenv("DH_RENDER_DEFAULT_AVATAR_ID", "musetalk_avatar1"),
            musetalk_code_root=os.getenv(
                "DH_RENDER_MUSETALK_CODE_ROOT", _default_musetalk_code_root()
            ),
            sample_rate=_positive_int("DH_RENDER_SAMPLE_RATE", 24000),
            render_sample_rate=_positive_int("DH_RENDER_INFERENCE_SAMPLE_RATE", 16000),
            fps=_positive_int("DH_RENDER_FPS", 25),
            batch_size=_positive_int("DH_RENDER_BATCH_SIZE", 8),
            max_concurrency=_positive_int("DH_RENDER_MAX_CONCURRENCY", 1),
            queue_size=_positive_int("DH_RENDER_QUEUE_SIZE", 16),
            bitrate=_positive_int("DH_RENDER_BITRATE", 2_000_000),
            port=_positive_int("DH_RENDER_PORT", 19004),
            avatar_max_mb=_positive_int("DH_RENDER_AVATAR_MAX_MB", 500),
            avatar_prepare_timeout_s=_positive_int(
                "DH_RENDER_AVATAR_PREPARE_TIMEOUT_S", 3600
            ),
            flashhead_ckpt_dir=os.getenv(
                "DH_RENDER_FLASHHEAD_CKPT_DIR", "models/SoulX-FlashHead-1_3B"
            ),
            flashhead_wav2vec_dir=os.getenv(
                "DH_RENDER_FLASHHEAD_WAV2VEC_DIR", "models/wav2vec2-base-960h"
            ),
            flashhead_model_type=os.getenv("DH_RENDER_FLASHHEAD_MODEL_TYPE", "lite"),
            flashhead_seed=int(os.getenv("DH_RENDER_FLASHHEAD_SEED", "9999")),
            flashhead_use_face_crop=os.getenv(
                "DH_RENDER_FLASHHEAD_USE_FACE_CROP", "false"
            ).lower()
            in {"1", "true", "yes"},
            flashhead_idle_seconds=int(
                os.getenv("DH_RENDER_FLASHHEAD_IDLE_SECONDS", "4")
            ),
        )
