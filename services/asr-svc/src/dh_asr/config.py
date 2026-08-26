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
    backend_ws_url: str
    hotwords_path: str
    max_record_bytes: int
    backend_open_timeout_s: int
    backend_close_timeout_s: int
    vad_frame_ms: int
    vad_start_frames: int
    vad_end_frames: int
    vad_rms_threshold: int
    vad_peak_threshold: int

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            backend_ws_url=os.getenv(
                "DH_ASR_BACKEND_WS_URL", "ws://funasr-runtime:10095"
            ),
            hotwords_path=os.getenv("DH_ASR_HOTWORDS_PATH", ""),
            max_record_bytes=_positive_int("DH_ASR_MAX_RECORD_BYTES", 1024 * 1024),
            backend_open_timeout_s=_positive_int("DH_ASR_BACKEND_OPEN_TIMEOUT_S", 10),
            backend_close_timeout_s=_positive_int("DH_ASR_BACKEND_CLOSE_TIMEOUT_S", 5),
            vad_frame_ms=_positive_int("DH_ASR_VAD_FRAME_MS", 20),
            vad_start_frames=_positive_int("DH_ASR_VAD_START_FRAMES", 6),
            vad_end_frames=_positive_int("DH_ASR_VAD_END_FRAMES", 10),
            vad_rms_threshold=_positive_int("DH_ASR_VAD_RMS_THRESHOLD", 500),
            vad_peak_threshold=_positive_int("DH_ASR_VAD_PEAK_THRESHOLD", 1200),
        )
