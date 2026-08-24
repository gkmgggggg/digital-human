import pytest

from dh_app.media.backpressure import BackpressurePolicy
from dh_app.media.framing import FrameType


def test_no_drop_below_soft_limit():
    p = BackpressurePolicy(soft_limit=10, hard_limit=30)
    assert not p.should_drop(FrameType.VIDEO_DELTA, 5)
    assert p.stats.dropped == 0


def test_drops_delta_above_soft_limit():
    p = BackpressurePolicy(soft_limit=10, hard_limit=30)
    assert p.should_drop(FrameType.VIDEO_DELTA, 15)
    assert p.stats.dropped == 1


def test_never_drops_audio():
    """丢音频会直接断声，比画面卡顿严重得多。"""
    p = BackpressurePolicy(soft_limit=10, hard_limit=30)
    assert not p.should_drop(FrameType.AUDIO, 100)


def test_never_drops_keyframe():
    """丢 IDR 会一直花屏到下个 GOP。"""
    p = BackpressurePolicy(soft_limit=10, hard_limit=30)
    assert not p.should_drop(FrameType.VIDEO_KEY, 100)


def test_never_drops_config():
    p = BackpressurePolicy(soft_limit=10, hard_limit=30)
    assert not p.should_drop(FrameType.VIDEO_CONFIG, 100)


def test_tracks_peak_depth():
    p = BackpressurePolicy(soft_limit=10, hard_limit=30)
    p.should_drop(FrameType.AUDIO, 5)
    p.should_drop(FrameType.AUDIO, 42)
    p.should_drop(FrameType.AUDIO, 8)
    assert p.stats.peak_depth == 42


def test_congestion_flag():
    p = BackpressurePolicy(soft_limit=10, hard_limit=30)
    assert not p.is_congested
    p.should_drop(FrameType.AUDIO, 35)
    assert p.is_congested


def test_drop_rate():
    p = BackpressurePolicy(soft_limit=10, hard_limit=30)
    for _ in range(3):
        p.should_drop(FrameType.VIDEO_DELTA, 15)   # drop
    for _ in range(7):
        p.should_drop(FrameType.VIDEO_DELTA, 1)    # keep
    assert p.stats.drop_rate == pytest.approx(0.3)


def test_invalid_limits():
    with pytest.raises(ValueError):
        BackpressurePolicy(soft_limit=30, hard_limit=10)
