from __future__ import annotations

import os
from dataclasses import dataclass


def _positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def _boolean(name: str, default: bool) -> bool:
    value = os.getenv(name, str(default)).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"{name} must be a boolean")


@dataclass(slots=True, frozen=True)
class Settings:
    model_dir: str
    voices_path: str
    sample_rate: int
    max_text_chars: int
    max_concurrency: int
    queue_size: int
    voice_max_bytes: int
    fp16: bool

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            model_dir=os.getenv("DH_TTS_MODEL_DIR", "/models/CosyVoice2-0.5B"),
            voices_path=os.getenv("DH_TTS_VOICES_PATH", "/voices/voices.json"),
            sample_rate=_positive_int("DH_TTS_SAMPLE_RATE", 24000),
            max_text_chars=_positive_int("DH_TTS_MAX_TEXT_CHARS", 500),
            max_concurrency=_positive_int("DH_TTS_MAX_CONCURRENCY", 1),
            queue_size=_positive_int("DH_TTS_QUEUE_SIZE", 4),
            voice_max_bytes=_positive_int("DH_TTS_VOICE_MAX_MB", 50) * 1024 * 1024,
            fp16=_boolean("DH_TTS_FP16", True),
        )
