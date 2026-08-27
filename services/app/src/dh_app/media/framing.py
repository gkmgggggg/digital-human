"""媒体通道二进制分帧协议。

帧格式（大端，无填充）::

    [1B type][8B pts_us][4B length][payload...]

协议定义见 shared/schemas/ws-protocol.md v0.3。
音频与视频共用同一时间基（音频采样时钟），这是客户端做音视频同步的前提。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

HEADER_FMT = ">BQI"
HEADER_SIZE = struct.calcsize(HEADER_FMT)  # 13
MAX_PAYLOAD = 8 * 1024 * 1024


class FrameType(IntEnum):
    AUDIO = 0x01           # S→C  PCM s16le 24kHz mono
    VIDEO_KEY = 0x02       # S→C  H.264 IDR
    VIDEO_DELTA = 0x03     # S→C  H.264 非关键帧
    VIDEO_CONFIG = 0x04    # S→C  SPS/PPS，首帧前下发一次
    MIC_AUDIO = 0x10       # C→S  上行 PCM s16le 16kHz mono

    @property
    def is_video(self) -> bool:
        return self in (
            FrameType.VIDEO_KEY,
            FrameType.VIDEO_DELTA,
            FrameType.VIDEO_CONFIG,
        )

    @property
    def is_droppable(self) -> bool:
        """背压时可丢弃。

        实时传输积压时必须主动丢帧，否则延迟会雪崩。
        只丢非关键帧：丢了 IDR 会一直花屏到下个 GOP。
        """
        return self is FrameType.VIDEO_DELTA


@dataclass(slots=True, frozen=True)
class Frame:
    type: FrameType
    pts_us: int
    payload: bytes

    def encode(self) -> bytes:
        if len(self.payload) > MAX_PAYLOAD:
            raise ValueError(f"payload 过大: {len(self.payload)} > {MAX_PAYLOAD}")
        if self.pts_us < 0:
            raise ValueError(f"pts 不可为负: {self.pts_us}")
        return struct.pack(HEADER_FMT, self.type, self.pts_us, len(self.payload)) + self.payload


def decode(data: bytes) -> Frame:
    """解析单帧。数据不足或长度不符即抛错——媒体通道每条 WS 消息恰为一帧。"""
    if len(data) < HEADER_SIZE:
        raise ValueError(f"帧过短: {len(data)} < {HEADER_SIZE}")
    raw_type, pts_us, length = struct.unpack_from(HEADER_FMT, data)
    body = data[HEADER_SIZE:]
    if len(body) != length:
        raise ValueError(f"长度不符: 声明 {length}, 实际 {len(body)}")
    try:
        ftype = FrameType(raw_type)
    except ValueError:
        raise ValueError(f"未知帧类型: 0x{raw_type:02x}") from None
    return Frame(ftype, pts_us, body)


def samples_to_pts_us(sample_index: int, sample_rate: int) -> int:
    """采样序号 → 微秒 PTS。

    先乘后除，避免浮点累积误差 —— 长会话下浮点会漂移到音视频不同步。
    """
    return sample_index * 1_000_000 // sample_rate


def pcm_bytes_to_samples(nbytes: int, channels: int = 1, sample_width: int = 2) -> int:
    return nbytes // (channels * sample_width)
