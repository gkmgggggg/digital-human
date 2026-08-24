import pytest

from dh_app.media.framing import (
    HEADER_SIZE,
    Frame,
    FrameType,
    decode,
    pcm_bytes_to_samples,
    samples_to_pts_us,
)


def test_roundtrip():
    f = Frame(FrameType.AUDIO, 123456, b"\x01\x02\x03")
    assert decode(f.encode()) == f


def test_header_size():
    assert HEADER_SIZE == 13
    assert len(Frame(FrameType.AUDIO, 0, b"").encode()) == 13


def test_empty_payload():
    f = Frame(FrameType.VIDEO_CONFIG, 0, b"")
    assert decode(f.encode()).payload == b""


def test_large_pts():
    """8 字节 pts 需能表达长会话。24h = 8.64e10 us。"""
    f = Frame(FrameType.AUDIO, 86_400_000_000, b"x")
    assert decode(f.encode()).pts_us == 86_400_000_000


def test_reject_short():
    with pytest.raises(ValueError, match="帧过短"):
        decode(b"\x01\x02")


def test_reject_length_mismatch():
    bad = Frame(FrameType.AUDIO, 0, b"abc").encode()[:-1]
    with pytest.raises(ValueError, match="长度不符"):
        decode(bad)


def test_reject_unknown_type():
    bad = bytes([0xFF]) + b"\x00" * 8 + b"\x00" * 4
    with pytest.raises(ValueError, match="未知帧类型"):
        decode(bad)


def test_reject_negative_pts():
    with pytest.raises(ValueError, match="pts 不可为负"):
        Frame(FrameType.AUDIO, -1, b"").encode()


def test_droppable_only_delta():
    assert FrameType.VIDEO_DELTA.is_droppable
    assert not FrameType.VIDEO_KEY.is_droppable
    assert not FrameType.AUDIO.is_droppable


def test_is_video():
    assert FrameType.VIDEO_KEY.is_video and FrameType.VIDEO_DELTA.is_video
    assert not FrameType.AUDIO.is_video
    assert not FrameType.VIDEO_CONFIG.is_video


@pytest.mark.parametrize(
    "idx,rate,expect",
    [(0, 16000, 0), (16000, 16000, 1_000_000), (24000, 24000, 1_000_000), (320, 16000, 20_000)],
)
def test_pts_conversion(idx, rate, expect):
    assert samples_to_pts_us(idx, rate) == expect


def test_pts_no_drift():
    """整数运算不应累积误差：1 小时 24kHz 精确等于 3600s。"""
    assert samples_to_pts_us(24000 * 3600, 24000) == 3600 * 1_000_000


def test_pcm_bytes_to_samples():
    assert pcm_bytes_to_samples(640) == 320  # 20ms @16k mono s16
