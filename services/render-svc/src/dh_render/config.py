from __future__ import annotations

import os
from dataclasses import dataclass


def _positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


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
    avatar_max_mb: int = 500
    avatar_prepare_timeout_s: int = 3600

    def __post_init__(self) -> None:
        if self.sample_rate % self.fps:
            raise ValueError("DH_RENDER_SAMPLE_RATE must be divisible by DH_RENDER_FPS")
        if 50 % self.fps:
            raise ValueError("DH_RENDER_FPS must divide the 50 Hz MuseTalk audio cadence")

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            runtime_root=os.getenv("DH_RENDER_RUNTIME_ROOT", "/runtime"),
            default_avatar_id=os.getenv("DH_RENDER_DEFAULT_AVATAR_ID", "musetalk_avatar1"),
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
        )
