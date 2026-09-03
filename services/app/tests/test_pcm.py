"""media/pcm.py 的解析与重采样。"""
from __future__ import annotations

import struct

import numpy as np
import pytest

from dh_app.media.pcm import (
    decode_upload,
    downmix_to_mono,
    iter_frames,
    parse_wav,
    resample_s16le,
)


def _wav(pcm: bytes, *, rate: int = 16000, channels: int = 1, bits: int = 16,
         fmt_tag: int = 1, extra_chunk: bytes = b"") -> bytes:
    block_align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", fmt_tag, channels, rate, rate * block_align, block_align, bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
    body += extra_chunk
    body += b"data" + struct.pack("<I", len(pcm)) + pcm
    return b"RIFF" + struct.pack("<I", len(body)) + body


def _tone(samples: int, rate: int) -> bytes:
    t = np.arange(samples) / rate
    wave = (np.sin(2 * np.pi * 440 * t) * 16000).astype("<i2")
    return wave.tobytes()


def test_parse_wav_mono() -> None:
    pcm = _tone(1600, 16000)
    parsed, rate, channels = parse_wav(_wav(pcm))
    assert parsed == pcm
    assert rate == 16000
    assert channels == 1


def test_parse_wav_skips_intervening_chunks() -> None:
    """真实文件常在 fmt 与 data 之间夹 LIST 块，按固定偏移读会拿到垃圾。"""
    pcm = _tone(800, 16000)
    junk = b"INFOxxxxxxxx"  # 偶数长度，无需对齐填充
    extra = b"LIST" + struct.pack("<I", len(junk)) + junk
    parsed, rate, _ = parse_wav(_wav(pcm, extra_chunk=extra))
    assert parsed == pcm
    assert rate == 16000


def test_parse_wav_handles_odd_chunk_padding() -> None:
    junk = b"INFOx"  # 奇数长度，后面有一个填充字节
    extra = b"LIST" + struct.pack("<I", len(junk)) + junk + b"\x00"
    pcm = _tone(400, 16000)
    parsed, _, _ = parse_wav(_wav(pcm, extra_chunk=extra))
    assert parsed == pcm


def test_parse_wav_rejects_non_pcm() -> None:
    with pytest.raises(ValueError, match="PCM"):
        parse_wav(_wav(b"\x00\x00", fmt_tag=0x0003))


def test_parse_wav_rejects_24bit() -> None:
    with pytest.raises(ValueError, match="16 位"):
        parse_wav(_wav(b"\x00" * 6, bits=24))


def test_parse_wav_rejects_truncated_header() -> None:
    with pytest.raises(ValueError, match="RIFF"):
        parse_wav(b"RIFF\x00\x00")


def test_parse_wav_truncated_data_chunk_is_clamped() -> None:
    """录音中断的文件里 data 的 size 字段会大于真实剩余长度。"""
    pcm = _tone(100, 16000)
    body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + struct.pack(
        "<HHIIHH", 1, 1, 16000, 32000, 2, 16
    )
    body += b"data" + struct.pack("<I", len(pcm) * 4) + pcm
    parsed, _, _ = parse_wav(b"RIFF" + struct.pack("<I", len(body)) + body)
    assert parsed == pcm


def test_downmix_to_mono_averages_channels() -> None:
    stereo = np.array([[100, 300], [-200, -400]], dtype="<i2").tobytes()
    mono = np.frombuffer(downmix_to_mono(stereo, 2), dtype="<i2")
    assert list(mono) == [200, -300]


def test_downmix_does_not_overflow() -> None:
    """int16 直接求和会溢出，必须先升位。"""
    stereo = np.array([[32000, 32000]], dtype="<i2").tobytes()
    mono = np.frombuffer(downmix_to_mono(stereo, 2), dtype="<i2")
    assert list(mono) == [32000]


def test_downmix_passthrough_for_mono() -> None:
    pcm = _tone(64, 16000)
    assert downmix_to_mono(pcm, 1) == pcm


def test_resample_48k_to_16k_length() -> None:
    pcm = _tone(4800, 48000)
    out = resample_s16le(pcm, 48000, 16000)
    assert len(out) // 2 == 1600


def test_resample_identity_is_zero_copy() -> None:
    pcm = _tone(320, 16000)
    assert resample_s16le(pcm, 16000, 16000) is pcm


def test_resample_preserves_signal_shape() -> None:
    """线性插值后 440Hz 正弦的幅度不应塌陷。"""
    out = resample_s16le(_tone(4800, 48000), 48000, 16000)
    peak = np.abs(np.frombuffer(out, dtype="<i2").astype(np.int32)).max()
    assert peak > 14000


def test_decode_upload_wav_overrides_declared_rate() -> None:
    pcm, source_rate = decode_upload(
        _wav(_tone(4800, 48000), rate=48000), declared_rate=16000, target_rate=16000
    )
    assert source_rate == 48000
    assert len(pcm) // 2 == 1600


def test_decode_upload_stereo_wav_downmixes() -> None:
    stereo = np.repeat(np.frombuffer(_tone(1600, 16000), dtype="<i2"), 2).tobytes()
    pcm, _ = decode_upload(
        _wav(stereo, channels=2), declared_rate=16000, target_rate=16000
    )
    assert len(pcm) // 2 == 1600


def test_decode_upload_raw_pcm_uses_declared_rate() -> None:
    raw = _tone(3200, 32000)
    pcm, source_rate = decode_upload(raw, declared_rate=32000, target_rate=16000)
    assert source_rate == 32000
    assert len(pcm) // 2 == 1600


def test_decode_upload_rejects_odd_raw_length() -> None:
    with pytest.raises(ValueError, match="偶数"):
        decode_upload(b"\x01\x02\x03", declared_rate=16000, target_rate=16000)


def test_decode_upload_rejects_empty() -> None:
    with pytest.raises(ValueError, match="为空"):
        decode_upload(b"", declared_rate=16000, target_rate=16000)


def test_iter_frames_pts_and_sizes() -> None:
    pcm = _tone(1600, 16000)  # 100ms
    frames = list(iter_frames(pcm, sample_rate=16000, frame_ms=20))
    assert len(frames) == 5
    assert all(len(f) == 640 for f, _ in frames)
    assert [pts for _, pts in frames] == [0, 20000, 40000, 60000, 80000]


def test_iter_frames_emits_short_tail() -> None:
    pcm = _tone(1600 + 160, 16000)  # 110ms
    frames = list(iter_frames(pcm, sample_rate=16000, frame_ms=20))
    assert len(frames) == 6
    assert len(frames[-1][0]) == 320
    assert frames[-1][1] == 100000


def test_iter_frames_empty_input() -> None:
    assert list(iter_frames(b"", sample_rate=16000, frame_ms=20)) == []
