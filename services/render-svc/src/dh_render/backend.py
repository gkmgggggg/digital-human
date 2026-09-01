from __future__ import annotations

import importlib
import logging
import os
import queue
import sys
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol

import numpy as np

from .avatar_processing import is_prepared_avatar
from .config import Settings
from .framing import EncodedFrame

log = logging.getLogger(__name__)
PREVIEW_EXTENSIONS = {".png", ".jpg", ".jpeg"}


class RenderSession(Protocol):
    def start_speech(self, utterance_id: str) -> None: ...

    def push_pcm(self, chunk: bytes) -> None: ...

    def finish_speech(self, utterance_id: str) -> None: ...

    def interrupt_speech(self, utterance_id: str | None = None) -> bool: ...

    def next_media(self, timeout: float) -> RenderedMedia | BaseException: ...

    def abort(self) -> None: ...

    def close(self) -> None: ...


class RendererBackend(Protocol):
    @property
    def avatar_ids(self) -> list[str]: ...

    def create_session(self, avatar_id: str, session_id: str) -> RenderSession: ...

    def prepare_idle_loop(self, avatar_id: str) -> None: ...

    def preview_path(self, avatar_id: str) -> Path | None: ...


@dataclass(slots=True, frozen=True)
class RenderedMedia:
    """One wall-clock video tick and its optional aligned speech audio."""

    pts_us: int
    video: tuple[EncodedFrame, ...]
    audio: bytes | None = None
    utterance_id: str | None = None
    speech_ended: bool = False
    final_pts_us: int | None = None


def validate_encoder_size(width: int, height: int) -> None:
    """yuv420p 要求宽高均为偶数；奇数尺寸的形象素材会让 nvenc 在建流时失败。"""
    if width <= 0 or height <= 0:
        raise RuntimeError(f"avatar frame size is invalid: {width}x{height}")
    if width % 2 or height % 2:
        raise RuntimeError(
            f"avatar frame size {width}x{height} is not even; yuv420p requires even dimensions"
        )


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
    """Load one shared MuseTalk model and create an isolated pipeline per session."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        # Code and data live apart: the MuseTalk runtime is vendored in this repository
        # (vendor/livetalking) while weights and avatars stay on the deployment host.
        root = Path(settings.runtime_root).resolve()
        if not root.is_dir():
            raise RuntimeError(f"MuseTalk runtime root does not exist: {root}")
        code_root = Path(settings.musetalk_code_root).resolve()
        if not (code_root / "avatars" / "musetalk_avatar.py").is_file():
            raise RuntimeError(f"vendored MuseTalk runtime does not exist: {code_root}")
        avatar_dir = root / "data" / "avatars" / settings.default_avatar_id
        if not avatar_dir.is_dir():
            raise RuntimeError(f"avatar does not exist: {avatar_dir}")

        # load_all_model() resolves weights as paths relative to the working directory,
        # so the process must sit in the data root, not in the vendored code.
        os.chdir(root)
        if str(code_root) not in sys.path:
            sys.path.insert(0, str(code_root))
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
        self._avatars: OrderedDict[str, object] = OrderedDict(
            [(settings.default_avatar_id, self.avatar)]
        )
        self._avatar_lock = threading.Lock()
        log.info("MuseTalk ready with avatar %s", settings.default_avatar_id)

    @property
    def avatar_ids(self) -> list[str]:
        avatars_root = Path(self.settings.runtime_root).resolve() / "data" / "avatars"
        discovered = sorted(
            path.name for path in avatars_root.iterdir() if is_prepared_avatar(path)
        )
        if self.settings.default_avatar_id not in discovered:
            discovered.insert(0, self.settings.default_avatar_id)
        return ["default", *discovered]

    def create_session(self, avatar_id: str, session_id: str) -> NativeMuseTalkSession:
        resolved_id = (
            self.settings.default_avatar_id if avatar_id == "default" else avatar_id
        )
        if resolved_id not in self.avatar_ids:
            raise KeyError(avatar_id)
        with self._avatar_lock:
            avatar = self._avatars.get(resolved_id)
            if avatar is None:
                avatar = self.modules.load_avatar(resolved_id)
                self._avatars[resolved_id] = avatar
                log.info("loaded MuseTalk avatar %s", resolved_id)
        return NativeMuseTalkSession(
            self.settings,
            self.modules,
            self.model,
            avatar,
            session_id,
        )

    def prepare_idle_loop(self, avatar_id: str) -> None:
        """MuseTalk 的待机帧直接取自素材视频帧序列，不需要预生成。"""

    def preview_path(self, avatar_id: str) -> Path | None:
        """预处理产物的首帧，供上游预览本服务自带的内置形象。"""
        resolved_id = self.settings.default_avatar_id if avatar_id == "default" else avatar_id
        if resolved_id not in self.avatar_ids:
            return None
        frames_dir = (
            Path(self.settings.runtime_root).resolve()
            / "data"
            / "avatars"
            / resolved_id
            / "full_imgs"
        )
        if not frames_dir.is_dir():
            return None
        frames = sorted(
            path for path in frames_dir.iterdir() if path.suffix.lower() in PREVIEW_EXTENSIONS
        )
        return frames[0] if frames else None


class NativeMuseTalkSession:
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
        self.input_frame_bytes = settings.sample_rate // 50 * 2
        self._input = bytearray()
        self._audio_pending = bytearray()
        self._audio_frames: deque[bytes] = deque()
        self._speech_lock = threading.Lock()
        self._current_utterance_id: str | None = None
        self._input_chunks = 0
        self._expected_frames: int | None = None
        self._speech_frames_emitted = 0
        self._speech_output_started = False
        self._media_epoch = 0
        self._stop = threading.Event()
        self._force_keyframe = threading.Event()
        self._closed = False
        self._frames_emitted = 0
        self._last_speaking_frame = None
        self._out: queue.Queue[RenderedMedia | BaseException] = queue.Queue(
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
                target=self._run_inference,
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

    def start_speech(self, utterance_id: str) -> None:
        if not utterance_id:
            raise ValueError("utterance_id must not be empty")
        with self._speech_lock:
            if self._current_utterance_id is not None:
                raise RuntimeError("a speech is already active")
            self._current_utterance_id = utterance_id
            self._input.clear()
            self._audio_pending.clear()
            self._audio_frames.clear()
            self._input_chunks = 0
            self._expected_frames = None
            self._speech_frames_emitted = 0
            self._speech_output_started = False
            self._last_speaking_frame = None

    def push_pcm(self, chunk: bytes) -> None:
        if self._stop.is_set() or not chunk:
            return
        if len(chunk) % 2:
            raise ValueError("s16le PCM chunk must contain complete samples")
        blocks: list[bytes] = []
        with self._speech_lock:
            if self._current_utterance_id is None or self._expected_frames is not None:
                raise RuntimeError("no writable speech is active")
            self._input.extend(chunk)
            self._audio_pending.extend(chunk)
            while len(self._input) >= self.input_frame_bytes:
                block = bytes(self._input[: self.input_frame_bytes])
                del self._input[: self.input_frame_bytes]
                blocks.append(block)
            self._collect_audio_frames_locked()
            media_epoch = self._media_epoch
        for block in blocks:
            self._push_input_frame(block, media_epoch)

    def finish_speech(self, utterance_id: str) -> None:
        blocks: list[bytes] = []
        with self._speech_lock:
            if self._current_utterance_id != utterance_id:
                raise RuntimeError("speech is not active")
            if self._expected_frames is not None:
                return
            if self._input:
                block = bytes(self._input).ljust(self.input_frame_bytes, b"\x00")
                self._input.clear()
                blocks.append(block)
            self._collect_audio_frames_locked(final=True)
            self._expected_frames = (self._input_chunks + len(blocks) + 1) // 2
            media_epoch = self._media_epoch
        for block in blocks:
            self._push_input_frame(block, media_epoch)
        if self._expected_frames == 0:
            raise ValueError("speech PCM must not be empty")

    def interrupt_speech(self, utterance_id: str | None = None) -> bool:
        with self._speech_lock:
            current = self._current_utterance_id
            if current is not None and utterance_id is not None and utterance_id != current:
                return False
            interrupted = current is not None
            self._media_epoch += 1
            if interrupted:
                self._reset_speech_locked()
            self._force_keyframe.set()
        self.avatar.asr.flush_talk()
        self._drain_avatar_results()
        self._drain_output()
        return interrupted

    def next_media(self, timeout: float) -> RenderedMedia | BaseException:
        return self._out.get(timeout=timeout)

    def abort(self) -> None:
        self.interrupt_speech()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop.set()
        self.avatar.asr.flush_talk()
        for thread in self._threads:
            thread.join(timeout=3)

    def _collect_audio_frames_locked(self, *, final: bool = False) -> None:
        frame_bytes = self.settings.sample_rate // self.settings.fps * 2
        while len(self._audio_pending) >= frame_bytes:
            self._audio_frames.append(bytes(self._audio_pending[:frame_bytes]))
            del self._audio_pending[:frame_bytes]
        if final and self._audio_pending:
            self._audio_frames.append(
                bytes(self._audio_pending).ljust(frame_bytes, b"\x00")
            )
            self._audio_pending.clear()

    def _push_input_frame(self, pcm: bytes, media_epoch: int) -> None:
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
        with self._speech_lock:
            if media_epoch != self._media_epoch or self._current_utterance_id is None:
                return
            self.avatar.put_audio_frame(rendered)
            self._input_chunks += 1

    def _run_inference(self) -> None:
        """上游推理循环。裸线程里的异常必须回传，否则渲染会静默停在待机帧。"""
        try:
            self.avatar.inference(self._stop)
        except Exception as exc:  # noqa: BLE001
            self._put_error(exc)
            self._stop.set()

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
            frame_interval = 1.0 / self.settings.fps
            started_at = time.perf_counter()
            while not self._stop.is_set():
                target = started_at + self._frames_emitted * frame_interval
                remaining = target - time.perf_counter()
                if remaining < -frame_interval:
                    with self._speech_lock:
                        speaking = self._current_utterance_id is not None
                    if not speaking:
                        self._frames_emitted += int((-remaining) // frame_interval)
                        continue
                if remaining > 0:
                    self._stop.wait(remaining)
                    if self._stop.is_set():
                        return

                rendered = self._next_speaking_result()
                audio: bytes | None = None
                utterance_id: str | None = None
                speech_ended = False
                final_pts_us: int | None = None
                if rendered is not None:
                    result, _audio_frames, idx = rendered
                    with self._speech_lock:
                        if self._current_utterance_id is not None and self._audio_frames:
                            audio = self._audio_frames.popleft()
                            utterance_id = self._current_utterance_id
                            self._speech_frames_emitted += 1
                            self._speech_output_started = True
                    if audio is not None:
                        frame = (
                            self.avatar.frame_list_cycle[
                                self.modules.mirror_index(length, idx)
                            ].copy()
                            if result is None
                            else self.avatar.paste_back_frame(result, idx)
                        )
                        self._last_speaking_frame = frame
                    else:
                        frame = self._idle_frame(length)
                else:
                    with self._speech_lock:
                        active = self._current_utterance_id
                        output_started = self._speech_output_started
                    if active is not None and output_started and self._last_speaking_frame is not None:
                        frame = self._last_speaking_frame
                        audio = bytes(self.settings.sample_rate // self.settings.fps * 2)
                        utterance_id = active
                    else:
                        frame = self._idle_frame(length)

                pts_us = self._frames_emitted * 1_000_000 // self.settings.fps
                with self._speech_lock:
                    media_epoch = self._media_epoch
                    force_keyframe = self._force_keyframe.is_set()
                    if force_keyframe:
                        self._force_keyframe.clear()
                packets = tuple(
                    self._encode_frame(
                        encoder,
                        frame,
                        self._frames_emitted,
                        force_keyframe=force_keyframe,
                    )
                )
                with self._speech_lock:
                    if media_epoch != self._media_epoch:
                        continue
                    self._frames_emitted += 1
                    if (
                        self._current_utterance_id is not None
                        and self._expected_frames is not None
                        and self._speech_frames_emitted >= self._expected_frames
                    ):
                        utterance_id = self._current_utterance_id
                        speech_ended = True
                        final_pts_us = (
                            self._frames_emitted * 1_000_000 // self.settings.fps
                        )
                        self._reset_speech_locked()
                if not self._put(
                    RenderedMedia(
                        pts_us=pts_us,
                        video=packets,
                        audio=audio,
                        utterance_id=utterance_id,
                        speech_ended=speech_ended,
                        final_pts_us=final_pts_us,
                    )
                ):
                    return
        except Exception as exc:  # noqa: BLE001
            self._put_error(exc)
            self._stop.set()

    def _next_speaking_result(self):
        while True:
            try:
                item = self.avatar.res_frame_queue.get_nowait()
            except queue.Empty:
                return None
            _result, audio_frames, _idx = item
            if any(audio_frame.type == 0 for audio_frame in audio_frames):
                return item

    def _idle_frame(self, length: int):
        return self.avatar.frame_list_cycle[
            self.modules.mirror_index(length, self._frames_emitted)
        ].copy()

    def _create_encoder(self):
        first = self.avatar.frame_list_cycle[0]
        height, width = first.shape[:2]
        validate_encoder_size(width, height)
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
            # 不锁定 H.264 level：形象分辨率由上传素材决定（竖屏 1080x1920 已超出
            # level 3.1 的 1280x720 上限），锁定会让 nvenc 直接创建失败。
            "repeat_headers": "1",
            "annexb": "1",
            "rc-lookahead": "0",
        }
        codec.open()
        return codec

    def _encode_frame(
        self,
        encoder,
        image,
        frame_index: int,
        *,
        force_keyframe: bool = False,
    ) -> list[EncodedFrame]:
        frame = self.modules.av.VideoFrame.from_ndarray(image, format="bgr24")
        frame.pts = frame_index
        frame.time_base = Fraction(1, self.settings.fps)
        if force_keyframe:
            frame.pict_type = self.modules.av.video.frame.PictureType.I
        pts_us = frame_index * 1_000_000 // self.settings.fps
        return [
            EncodedFrame(bytes(packet), pts_us, bool(packet.is_keyframe))
            for packet in encoder.encode(frame)
        ]

    def _put_error(self, exc: BaseException) -> None:
        self._put(exc)

    def _reset_speech_locked(self) -> None:
        self._current_utterance_id = None
        self._input.clear()
        self._audio_pending.clear()
        self._audio_frames.clear()
        self._input_chunks = 0
        self._expected_frames = None
        self._speech_frames_emitted = 0
        self._speech_output_started = False
        self._last_speaking_frame = None

    def _drain_avatar_results(self) -> None:
        while True:
            try:
                self.avatar.res_frame_queue.get_nowait()
            except queue.Empty:
                return

    def _drain_output(self) -> None:
        while True:
            try:
                self._out.get_nowait()
            except queue.Empty:
                return

    def _put(self, item: RenderedMedia | BaseException) -> bool:
        while not self._stop.is_set() or isinstance(item, BaseException):
            try:
                self._out.put(item, timeout=0.1)
                return True
            except queue.Full:
                if self._stop.is_set():
                    return False
        return False
