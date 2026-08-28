from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

HEADER = struct.Struct(">BQI")
MAX_PAYLOAD = 8 * 1024 * 1024


class FrameType(IntEnum):
    AUDIO = 0x01
    VIDEO_KEY = 0x02
    VIDEO_DELTA = 0x03
    VIDEO_CONFIG = 0x04


@dataclass(slots=True, frozen=True)
class EncodedFrame:
    payload: bytes
    pts_us: int
    key: bool


def encode_record(frame_type: FrameType, pts_us: int, payload: bytes) -> bytes:
    if pts_us < 0:
        raise ValueError("pts_us must not be negative")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload exceeds {MAX_PAYLOAD} bytes")
    return HEADER.pack(frame_type, pts_us, len(payload)) + payload
