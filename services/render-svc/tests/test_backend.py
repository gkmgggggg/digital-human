from __future__ import annotations

import queue
import threading
from collections import deque
from types import SimpleNamespace

import numpy as np

from dh_render.backend import NativeMuseTalkSession, RenderedMedia
from dh_render.config import Settings


class FakeASR:
    def __init__(self) -> None:
        self.queue: queue.Queue = queue.Queue()
        self.flushed = 0

    def flush_talk(self) -> None:
        self.flushed += 1
        while not self.queue.empty():
            self.queue.get_nowait()


class FakeAvatar:
    def __init__(self) -> None:
        self.asr = FakeASR()
        self.res_frame_queue: queue.Queue = queue.Queue()
        self.audio_frames = []

    def put_audio_frame(self, frame) -> None:
        self.audio_frames.append(frame)


def make_session() -> NativeMuseTalkSession:
    config = Settings(
        runtime_root="/unused",
        default_avatar_id="default",
        sample_rate=24000,
        render_sample_rate=16000,
        fps=25,
        batch_size=8,
        max_concurrency=1,
        queue_size=4,
        bitrate=2_000_000,
        port=19004,
    )
    session = NativeMuseTalkSession.__new__(NativeMuseTalkSession)
    session.settings = config
    session.modules = SimpleNamespace(
        resample_poly=lambda source, _up, _down: np.zeros(320, dtype=np.float32)
    )
    session.input_frame_bytes = config.sample_rate // 50 * 2
    session._input = bytearray()
    session._audio_pending = bytearray()
    session._audio_frames = deque()
    session._speech_lock = threading.Lock()
    session._current_utterance_id = None
    session._input_chunks = 0
    session._expected_frames = None
    session._speech_frames_emitted = 0
    session._speech_output_started = False
    session._media_epoch = 0
    session._stop = threading.Event()
    session._force_keyframe = threading.Event()
    session._closed = False
    session._frames_emitted = 0
    session._last_speaking_frame = None
    session._out = queue.Queue(maxsize=config.queue_size)
    session.avatar = FakeAvatar()
    return session


def test_speech_pcm_is_paired_to_one_video_tick() -> None:
    session = make_session()
    session.start_speech("u1")

    session.push_pcm(b"\x01\x00" * 480)  # 20 ms
    session.finish_speech("u1")

    assert len(session.avatar.audio_frames) == 1
    assert session.avatar.audio_frames[0].shape == (320,)
    assert session._expected_frames == 1
    assert len(session._audio_frames) == 1
    assert len(session._audio_frames[0]) == 1920  # 40 ms at 24 kHz s16le


def test_interrupt_clears_inflight_media_and_forces_keyframe() -> None:
    session = make_session()
    session.start_speech("u1")
    session.push_pcm(b"\x01\x00" * 480)
    session.avatar.res_frame_queue.put((None, [], 0))
    session._out.put(RenderedMedia(pts_us=0, video=()))

    assert session.interrupt_speech("u1") is True

    assert session._current_utterance_id is None
    assert session._media_epoch == 1
    assert session._force_keyframe.is_set()
    assert session.avatar.asr.flushed == 1
    assert session.avatar.res_frame_queue.empty()
    assert session._out.empty()


def test_idle_interrupt_still_creates_decoder_recovery_boundary() -> None:
    session = make_session()
    session._out.put(RenderedMedia(pts_us=0, video=()))

    assert session.interrupt_speech("u-thinking") is False

    assert session._media_epoch == 1
    assert session._force_keyframe.is_set()
    assert session._out.empty()
