from __future__ import annotations

import importlib
import logging
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol

import numpy as np

from .config import Settings
from .framing import EncodedFrame

log = logging.getLogger(__name__)
_DONE = object()


class RenderSession(Protocol):
    def push_pcm(self, chunk: bytes) -> None: ...

    def finish_input(self) -> None: ...

    def next_frame(self, timeout: float) -> EncodedFrame | BaseException | object: ...

    def abort(self) -> None: ...

    def close(self) -> None: ...


class RendererBackend(Protocol):
    @property
    def avatar_ids(self) -> list[str]: ...

    def create_session(self, avatar_id: str, session_id: str) -> RenderSession: ...


@dataclass(slots=True)
class _RuntimeModules:
    muse_real: type
    load_model: object
    load_avatar: object
    warm_up: object
    mirror_index: object
    av: object
    resample_poly: object


class MuseTalkBackend:
    """Load one shared MuseTalk model and create an isolated pipeline per request."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        root = Path(settings.runtime_root).resolve()
        if not root.is_dir():
            raise RuntimeError(f"MuseTalk runtime root does not exist: {root}")
        avatar_dir = root / "data" / "avatars" / settings.default_avatar_id
        if not avatar_dir.is_dir():
            raise RuntimeError(f"avatar does not exist: {avatar_dir}")

        os.chdir(root)
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        module = importlib.import_module("avatars.musetalk_avatar")
        image_module = importlib.import_module("utils.image")
        self.modules = _RuntimeModules(
            muse_real=module.MuseReal,
            load_model=module.load_model,
            load_avatar=module.load_avatar,
            warm_up=module.warm_up,
            mirror_index=image_module.mirror_index,
            av=importlib.import_module("av"),
            resample_poly=importlib.import_module("scipy.signal").resample_poly,
        )
        log.info("loading MuseTalk model from %s", root)
        self.model = self.modules.load_model()
        self.avatar = self.modules.load_avatar(settings.default_avatar_id)
        self.modules.warm_up(settings.batch_size, self.model)
        self._avatar_ids = [settings.default_avatar_id, "default"]
        log.info("MuseTalk ready with avatar %s", settings.default_avatar_id)

    @property
    def avatar_ids(self) -> list[str]:
        return self._avatar_ids

    def create_session(self, avatar_id: str, session_id: str) -> NativeMuseTalkSession:
        if avatar_id not in self._avatar_ids:
            raise KeyError(avatar_id)
        return NativeMuseTalkSession(
            self.settings,
            self.modules,
            self.model,
            self.avatar,
            session_id,
        )


class NativeMuseTalkSession:
    input_frame_bytes = 480 * 2  # 20 ms mono s16le at 24 kHz

    def __init__(
        self,
        settings: Settings,
        modules: _RuntimeModules,
        model: object,
        avatar_data: object,
        session_id: str,
    ) -> None:
        self.settings = settings
        self.modules = modules
        self._input = bytearray()
        self._input_chunks = 0
        self._input_finished = threading.Event()
        self._stop = threading.Event()
        self._done = threading.Event()
        self._finish_lock = threading.Lock()
        self._closed = False
        self._frames_emitted = 0
        self._expected_frames = 0
        self._out: queue.Queue[EncodedFrame | BaseException | object] = queue.Queue(
            maxsize=settings.queue_size
        )

        opt = SimpleNamespace(
            fps=settings.fps,
            batch_size=settings.batch_size,
            sessionid=session_id,
            customopt=[],
            # BaseAvatar requires registered plugin names during construction. These
            # objects remain idle; PCM ingestion and encoded output are owned here.
            tts="edgetts",
            transport="webrtc",
            REF_FILE="",
            l=10,
            m=8,
            r=10,
        )
        self.avatar = modules.muse_real(opt, model, avatar_data)
        self._threads = [
            threading.Thread(target=self._drive, name=f"render-drive-{session_id}", daemon=True),
            threading.Thread(
                target=self.avatar.inference,
                args=(self._stop,),
                name=f"render-infer-{session_id}",
                daemon=True,
            ),
            threading.Thread(
                target=self._process_frames,
                name=f"render-encode-{session_id}",
                daemon=True,
            ),
        ]
        for thread in self._threads:
            thread.start()

    def push_pcm(self, chunk: bytes) -> None:
        if self._input_finished.is_set() or self._stop.is_set():
            return
        self._input.extend(chunk)
        while len(self._input) >= self.input_frame_bytes:
            block = bytes(self._input[: self.input_frame_bytes])
            del self._input[: self.input_frame_bytes]
            self._push_input_frame(block)

    def finish_input(self) -> None:
        if self._input_finished.is_set():
            return
        if len(self._input) % 2:
            self._put_error(ValueError("s16le stream ended with an incomplete sample"))
            self._input_finished.set()
            self._stop.set()
            return
        if self._input:
            block = bytes(self._input).ljust(self.input_frame_bytes, b"\x00")
            self._input.clear()
            self._push_input_frame(block)
        self._expected_frames = (self._input_chunks + 1) // 2
        self._input_finished.set()
        self._finish_if_complete()

    def next_frame(self, timeout: float) -> EncodedFrame | BaseException | object:
        return self._out.get(timeout=timeout)

    def abort(self) -> None:
        self._stop.set()
        self.avatar.asr.flush_talk()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.abort()
        for thread in self._threads:
            thread.join(timeout=3)

    def _push_input_frame(self, pcm: bytes) -> None:
        while (
            self.avatar.asr.queue.qsize() >= self.settings.queue_size
            and not self._stop.is_set()
        ):
            time.sleep(0.005)
        if self._stop.is_set():
            return
        source = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        rendered = self.modules.resample_poly(source, 2, 3).astype(np.float32)
        expected = self.settings.render_sample_rate // 50
        if rendered.shape[0] != expected:
            rendered = np.resize(rendered, expected).astype(np.float32)
        self.avatar.put_audio_frame(rendered)
        self._input_chunks += 1

    def _drive(self) -> None:
        try:
            while not self._stop.is_set():
                self.avatar.asr.run_step()
        except Exception as exc:  # noqa: BLE001
            self._put_error(exc)
            self._stop.set()

    def _process_frames(self) -> None:
        try:
            encoder = self._create_encoder()
            length = len(self.avatar.frame_list_cycle)
            while not self._stop.is_set():
                try:
                    result, audio_frames, idx = self.avatar.res_frame_queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                if not any(audio_frame.type == 0 for audio_frame in audio_frames):
                    continue
                if result is None:
                    frame = self.avatar.frame_list_cycle[
                        self.modules.mirror_index(length, idx)
                    ].copy()
                else:
                    frame = self.avatar.paste_back_frame(result, idx)
                for packet in self._encode_frame(encoder, frame, self._frames_emitted):
                    if not self._put(packet):
                        return
                self._frames_emitted += 1
                if self._finish_if_complete():
                    return
        except Exception as exc:  # noqa: BLE001
            self._put_error(exc)
            self._stop.set()

    def _create_encoder(self):
        first = self.avatar.frame_list_cycle[0]
        height, width = first.shape[:2]
        codec = self.modules.av.CodecContext.create("h264_nvenc", "w")
        codec.width = width
        codec.height = height
        codec.pix_fmt = "yuv420p"
        codec.time_base = Fraction(1, self.settings.fps)
        codec.framerate = Fraction(self.settings.fps, 1)
        codec.bit_rate = self.settings.bitrate
        codec.max_b_frames = 0
        codec.gop_size = self.settings.fps
        codec.options = {
            "preset": "p1",
            "tune": "ull",
            "zerolatency": "1",
            "delay": "0",
            "g": str(self.settings.fps),
            "bf": "0",
            "profile": "baseline",
            "level": "3.1",
            "repeat_headers": "1",
            "annexb": "1",
            "rc-lookahead": "0",
        }
        codec.open()
        return codec

    def _encode_frame(self, encoder, image, frame_index: int) -> list[EncodedFrame]:
        frame = self.modules.av.VideoFrame.from_ndarray(image, format="bgr24")
        frame.pts = frame_index
        frame.time_base = Fraction(1, self.settings.fps)
        pts_us = frame_index * 1_000_000 // self.settings.fps
        return [
            EncodedFrame(bytes(packet), pts_us, bool(packet.is_keyframe))
            for packet in encoder.encode(frame)
        ]

    def _put_error(self, exc: BaseException) -> None:
        self._put(exc)

    def _finish_if_complete(self) -> bool:
        if not self._input_finished.is_set() or self._frames_emitted < self._expected_frames:
            return False
        with self._finish_lock:
            if self._done.is_set():
                return True
            self._done.set()
            self._put(_DONE)
            self._stop.set()
            return True

    def _put(self, item: EncodedFrame | BaseException | object) -> bool:
        while not self._stop.is_set() or item is _DONE or isinstance(item, BaseException):
            try:
                self._out.put(item, timeout=0.1)
                return True
            except queue.Full:
                if self._stop.is_set():
                    return False
        return False


DONE = _DONE
