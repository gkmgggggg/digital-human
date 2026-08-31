from __future__ import annotations

import queue
import threading
from collections import deque
from types import SimpleNamespace

import numpy as np

from dh_render.config import Settings
from dh_render.flashhead_backend import NativeFlashHeadSession


def make_session() -> NativeFlashHeadSession:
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
        port=19005,
        backend="flashhead",
    )
    session = NativeFlashHeadSession.__new__(NativeFlashHeadSession)
    session.settings = config
    session.modules = SimpleNamespace(
        resample_poly=lambda source, _up, _down: np.zeros(15360, dtype=np.float32)
    )
    session.slice_frames = 24
    session.input_chunk_bytes = 24 * config.sample_rate // config.fps * 2
    session.audio_frame_bytes = config.sample_rate // config.fps * 2
    session._pcm_pending = bytearray()
    session._audio_pending = bytearray()
    session._audio_frames = deque()
    session._generated_frames = deque()
    session._speech_lock = threading.Lock()
    session._current_utterance_id = None
    session._expected_frames = None
    session._total_audio_frames = 0
    session._speech_frames_emitted = 0
    session._epoch = 0
    session._stop = threading.Event()
    session._force_keyframe = threading.Event()
    session._commands = queue.Queue(maxsize=config.queue_size)
    session._results = queue.Queue(maxsize=config.queue_size)
    session._out = queue.Queue(maxsize=config.queue_size)
    return session


def test_pcm_is_incrementally_chunked_for_flashhead() -> None:
    session = make_session()
    session.start_speech("u1")
    pcm = b"\x01\x00" * (24 * 960)

    session.push_pcm(pcm[:778])
    session.push_pcm(pcm[778:])
    session.finish_speech("u1")

    epoch, audio = session._commands.get_nowait()
    assert epoch == 1
    assert audio.shape == (15360,)
    assert session._expected_frames == 24
    assert len(session._audio_frames) == 24


def test_interrupt_drops_flashhead_work_and_forces_idr() -> None:
    session = make_session()
    session.start_speech("u1")
    session.push_pcm(b"\x01\x00" * (24 * 960))
    session._results.put((session._epoch, np.zeros((24, 4, 4, 3), dtype=np.uint8)))

    assert session.interrupt_speech("u1") is True

    assert session._current_utterance_id is None
    assert session._commands.empty()
    assert session._results.empty()
    assert session._force_keyframe.is_set()
