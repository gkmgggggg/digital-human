from __future__ import annotations

import hashlib
import importlib
import json
import logging
import os
import queue
import sys
import threading
import time
from collections import OrderedDict, deque
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from pathlib import Path

import numpy as np

from .avatar_processing import is_prepared_flashhead_avatar
from .backend import RenderedMedia, validate_encoder_size
from .config import Settings
from .framing import EncodedFrame

log = logging.getLogger(__name__)
IDLE_LOOP_FILENAME = "idle_loop.mp4"
IDLE_FINGERPRINT_FILENAME = "idle_loop.json"
IDLE_RENDER_ATTEMPTS = 3
# 每个形象的循环占几十 MB，只留最近用过的；被弹出的帧仍被在用会话持有，不会中断播放。
IDLE_CACHE_AVATARS = 2


@dataclass(slots=True)
class _FlashHeadModules:
    get_pipeline: object
    get_base_data: object
    get_infer_params: object
    get_audio_embedding: object
    run_pipeline: object
    av: object
    cv2: object
    resample_poly: object


class FlashHeadBackend:
    """One isolated SoulX-FlashHead Lite runtime.

    The upstream pipeline stores motion state on the pipeline object, so this adapter deliberately
    permits one active session per process. Scale-out uses additional render service processes.
    """

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        root = Path(settings.runtime_root).resolve()
        if not root.is_dir():
            raise RuntimeError(f"FlashHead runtime root does not exist: {root}")
        if settings.max_concurrency != 1:
            raise RuntimeError("FlashHead runtime is stateful; use one active session per process")

        os.chdir(root)
        if str(root) not in sys.path:
            sys.path.insert(0, str(root))
        inference = importlib.import_module("flash_head.inference")
        self.modules = _FlashHeadModules(
            get_pipeline=inference.get_pipeline,
            get_base_data=inference.get_base_data,
            get_infer_params=inference.get_infer_params,
            get_audio_embedding=inference.get_audio_embedding,
            run_pipeline=inference.run_pipeline,
            av=importlib.import_module("av"),
            cv2=importlib.import_module("cv2"),
            resample_poly=importlib.import_module("scipy.signal").resample_poly,
        )
        log.info("loading SoulX-FlashHead %s from %s", settings.flashhead_model_type, root)
        self.pipeline = self.modules.get_pipeline(
            world_size=1,
            ckpt_dir=settings.flashhead_ckpt_dir,
            model_type=settings.flashhead_model_type,
            wav2vec_dir=settings.flashhead_wav2vec_dir,
        )
        self.infer_params = self.modules.get_infer_params()
        if self.infer_params["tgt_fps"] != settings.fps:
            raise RuntimeError(
                f"FlashHead fps {self.infer_params['tgt_fps']} does not match configured "
                f"fps {settings.fps}"
            )
        if self.infer_params["sample_rate"] != settings.render_sample_rate:
            raise RuntimeError(
                "FlashHead audio sample rate does not match DH_RENDER_INFERENCE_SAMPLE_RATE"
            )
        self._idle_cache: OrderedDict[str, list[np.ndarray]] = OrderedDict()
        self._idle_failures: dict[str, int] = {}
        self._idle_lock = threading.Lock()
        if settings.default_avatar_id not in self.avatar_ids:
            raise RuntimeError(f"FlashHead avatar does not exist: {settings.default_avatar_id}")
        log.info("SoulX-FlashHead ready with avatar %s", settings.default_avatar_id)
        self._warm_up_idle_loops()

    @property
    def avatar_ids(self) -> list[str]:
        avatars_root = Path(self.settings.runtime_root).resolve() / "data" / "avatars"
        if not avatars_root.is_dir():
            return []
        discovered = sorted(
            path.name for path in avatars_root.iterdir() if is_prepared_flashhead_avatar(path)
        )
        return ["default", *discovered]

    def create_session(self, avatar_id: str, session_id: str) -> NativeFlashHeadSession:
        resolved_id = self.settings.default_avatar_id if avatar_id == "default" else avatar_id
        if resolved_id not in self.avatar_ids:
            raise KeyError(avatar_id)
        avatar_dir = Path(self.settings.runtime_root).resolve() / "data" / "avatars" / resolved_id
        avatar_path = _avatar_source(avatar_dir)
        return NativeFlashHeadSession(
            self.settings,
            self.modules,
            self.pipeline,
            self.infer_params,
            avatar_path,
            session_id,
            idle_frames=self.cached_idle_frames(resolved_id, avatar_dir, avatar_path),
        )

    def _warm_up_idle_loops(self) -> None:
        """启动时把已有形象的待机循环都准备好。

        生成必须发生在这里或形象预处理里，不能放到建流路径上：app 等 `session.ready`
        只有 5 秒，而冷启动后的第一段循环实测就要 6 秒左右（后续每段约 2 秒）。
        """
        if self.settings.flashhead_idle_seconds <= 0:
            return
        avatars_root = Path(self.settings.runtime_root).resolve() / "data" / "avatars"
        if not avatars_root.is_dir():
            return
        # 直接扫目录而不是走 avatar_ids：后者的首项 "default" 是别名，按名字过滤会连同
        # 真的叫 default 的形象一起漏掉。
        for path in sorted(avatars_root.iterdir()):
            if is_prepared_flashhead_avatar(path):
                self.prepare_idle_loop(path.name)

    def preview_path(self, avatar_id: str) -> Path | None:
        """FlashHead 形象就是一张参考图，直接回放它。"""
        resolved_id = self.settings.default_avatar_id if avatar_id == "default" else avatar_id
        if resolved_id not in self.avatar_ids:
            return None
        avatar_dir = Path(self.settings.runtime_root).resolve() / "data" / "avatars" / resolved_id
        try:
            return _avatar_source(avatar_dir)
        except (OSError, ValueError, KeyError, RuntimeError):
            log.warning("cannot resolve FlashHead preview for %s", resolved_id, exc_info=True)
            return None

    def prepare_idle_loop(self, avatar_id: str) -> None:
        """为一个形象准备待机循环。启动预热与形象预处理都走这里，两者都不受建流超时约束。"""
        if self.settings.flashhead_idle_seconds <= 0:
            return
        avatar_dir = Path(self.settings.runtime_root).resolve() / "data" / "avatars" / avatar_id
        if not avatar_dir.is_dir():
            return
        try:
            self._ensure_idle_frames(avatar_id, avatar_dir, _avatar_source(avatar_dir))
        except Exception:
            log.exception("FlashHead idle warm-up failed for %s", avatar_id)

    def cached_idle_frames(
        self, avatar_id: str, avatar_dir: Path, avatar_path: Path
    ) -> list[np.ndarray]:
        """取已就绪的待机循环，没有就退回静态底图。建流路径只能走这条，不能现场推理。"""
        target = self.settings.flashhead_idle_seconds * self.settings.fps
        if target <= 0:
            return []
        with self._idle_lock:
            cached = self._idle_cache.get(avatar_id)
            if cached is not None:
                self._idle_cache.move_to_end(avatar_id)
                return cached
            frames = self._read_idle_cache(avatar_dir, avatar_path, target)
            if frames is None:
                log.warning(
                    "FlashHead avatar %s has no idle loop yet; falling back to a static frame",
                    avatar_id,
                )
                return []
            self._remember_idle_frames(avatar_id, frames)
            return frames

    def _ensure_idle_frames(
        self, avatar_id: str, avatar_dir: Path, avatar_path: Path
    ) -> list[np.ndarray]:
        target = self.settings.flashhead_idle_seconds * self.settings.fps
        if target <= 0:
            return []
        with self._idle_lock:
            cached = self._idle_cache.get(avatar_id)
            if cached is not None:
                return cached
            failures = self._idle_failures.get(avatar_id, 0)
            if failures >= IDLE_RENDER_ATTEMPTS:
                return []
            frames = self._read_idle_cache(avatar_dir, avatar_path, target)
            if frames is None:
                try:
                    frames = self._render_idle_frames(avatar_path, target)
                except Exception:
                    # 生成失败只回退静态底图，不连累服务启动；失败不写缓存，下次还能重试。
                    self._idle_failures[avatar_id] = failures + 1
                    log.exception(
                        "could not render FlashHead idle loop for avatar %s (failure %d/%d)",
                        avatar_id,
                        failures + 1,
                        IDLE_RENDER_ATTEMPTS,
                    )
                    return []
                self._write_idle_cache(avatar_dir, avatar_path, frames)
            self._remember_idle_frames(avatar_id, frames)
            return frames

    def _remember_idle_frames(self, avatar_id: str, frames: list[np.ndarray]) -> None:
        self._idle_cache[avatar_id] = frames
        self._idle_cache.move_to_end(avatar_id)
        while len(self._idle_cache) > IDLE_CACHE_AVATARS:
            self._idle_cache.popitem(last=False)

    @contextmanager
    def _eager_model(self):
        """待机生成期间换回未编译的模型。

        目标环境的 torch.compile 并不稳定：inductor 缓存反序列化和 dynamo 的 fix_vars
        都随机失败过。待机循环是一次性离线任务，慢一点无所谓，但不该被编译问题整段废掉。
        说话推理仍然用编译版本，性能不受影响。
        """
        compiled = getattr(self.pipeline, "model", None)
        original = getattr(compiled, "_orig_mod", None)
        if original is None:
            yield
            return
        self.pipeline.model = original
        try:
            yield
        finally:
            self.pipeline.model = compiled

    def _render_idle_frames(self, avatar_path: Path, target: int) -> list[np.ndarray]:
        params = self.infer_params
        slice_frames = params["frame_num"] - params["motion_frames_num"]
        cached_samples = params["sample_rate"] * params["cached_audio_duration"]
        audio_end_idx = params["cached_audio_duration"] * self.settings.fps
        audio_start_idx = audio_end_idx - params["frame_num"]
        silence = [0.0] * (slice_frames * params["sample_rate"] // self.settings.fps)
        started_at = time.perf_counter()
        self.modules.get_base_data(
            self.pipeline,
            cond_image_path_or_dir=str(avatar_path),
            base_seed=self.settings.flashhead_seed,
            use_face_crop=self.settings.flashhead_use_face_crop,
        )
        audio_dq: deque[float] = deque([0.0] * cached_samples, maxlen=cached_samples)
        frames: list[np.ndarray] = []
        with self._eager_model():
            # 多跑一个切片：第一个切片刚从静态底图冷启动，运动还没收敛，留着会让循环接缝抖动。
            for index in range(1 + -(-target // slice_frames)):
                audio_dq.extend(silence)
                embedding = self.modules.get_audio_embedding(
                    self.pipeline,
                    np.asarray(audio_dq, dtype=np.float32),
                    audio_start_idx,
                    audio_end_idx,
                )
                video = self.modules.run_pipeline(self.pipeline, embedding)
                video = video[params["motion_frames_num"] :]
                chunk = video.cpu().numpy().clip(0, 255).astype(np.uint8)[..., ::-1].copy()
                if index == 0:
                    continue
                frames.extend(chunk)
        frames = frames[:target]
        log.info(
            "rendered %d FlashHead idle frames from %s in %.1fs (motion=%.2f)",
            len(frames),
            avatar_path.name,
            time.perf_counter() - started_at,
            _mean_frame_delta(frames),
        )
        return frames

    def _idle_fingerprint(self, avatar_path: Path) -> dict[str, object]:
        """待机循环的生成条件。任何一项变了，磁盘上的旧循环就不再代表当前配置。

        分辨率和帧数不放进来：那两项能直接从缓存视频本身读出来。裁剪开关必须放进来，
        它决定送进模型的是头肩特写还是整张参考图，而两种取景生成的循环分辨率相同。
        """
        return {
            "source": avatar_path.name,
            "sourceSha256": hashlib.sha256(avatar_path.read_bytes()).hexdigest(),
            "useFaceCrop": self.settings.flashhead_use_face_crop,
            "seed": self.settings.flashhead_seed,
            "modelType": self.settings.flashhead_model_type,
        }

    def _idle_fingerprint_matches(self, avatar_dir: Path, avatar_path: Path) -> bool:
        path = avatar_dir / IDLE_FINGERPRINT_FILENAME
        try:
            stored = json.loads(path.read_text("utf-8"))
        except FileNotFoundError:
            # 指纹落地之前生成的循环没有旁文件，取景无从判断，重新生成一次。
            return False
        except (OSError, ValueError):
            log.warning("discarding unreadable FlashHead idle fingerprint %s", path)
            return False
        try:
            current = self._idle_fingerprint(avatar_path)
        except OSError:
            log.warning("cannot fingerprint FlashHead avatar source %s", avatar_path)
            return False
        return stored == current

    def _read_idle_cache(
        self, avatar_dir: Path, avatar_path: Path, target: int
    ) -> list[np.ndarray] | None:
        path = avatar_dir / IDLE_LOOP_FILENAME
        if not path.is_file():
            return None
        if not self._idle_fingerprint_matches(avatar_dir, avatar_path):
            log.info("discarding FlashHead idle loop %s: it was rendered under other settings", path)
            return None
        try:
            with self.modules.av.open(str(path)) as container:
                frames = [
                    frame.to_ndarray(format="bgr24") for frame in container.decode(video=0)
                ]
        except Exception:  # noqa: BLE001
            log.warning("discarding unreadable FlashHead idle cache %s", path)
            return None
        if len(frames) != target:
            # 帧数不符说明 DH_RENDER_FLASHHEAD_IDLE_SECONDS 或 fps 变了，重新生成。
            return None
        height, width = frames[0].shape[:2]
        if (width, height) != (int(self.infer_params["width"]), int(self.infer_params["height"])):
            return None
        log.info("reusing FlashHead idle loop cache %s (%d frames)", path, len(frames))
        return frames

    def _write_idle_cache(
        self, avatar_dir: Path, avatar_path: Path, frames: list[np.ndarray]
    ) -> None:
        path = avatar_dir / IDLE_LOOP_FILENAME
        fingerprint = avatar_dir / IDLE_FINGERPRINT_FILENAME
        staging = path.with_name(f"{path.name}.tmp")
        # 指纹先失效再写视频：中途崩溃只会让下次重新生成，不会让旧指纹认领新循环。
        fingerprint.unlink(missing_ok=True)
        try:
            # 落地名是 idle_loop.mp4.tmp，pyav 猜不出容器，必须显式指定。
            with self.modules.av.open(str(staging), mode="w", format="mp4") as container:
                stream = container.add_stream("libx264", rate=self.settings.fps)
                stream.height, stream.width = frames[0].shape[:2]
                stream.pix_fmt = "yuv420p"
                stream.options = {"crf": "16", "preset": "veryfast"}
                for image in frames:
                    container.mux(
                        stream.encode(
                            self.modules.av.VideoFrame.from_ndarray(image, format="bgr24")
                        )
                    )
                container.mux(stream.encode())
            staging.replace(path)
            fingerprint.write_text(
                json.dumps(self._idle_fingerprint(avatar_path), ensure_ascii=False), "utf-8"
            )
        except Exception:
            # 缓存写不下去只影响下次启动速度，本次会话仍然用内存里的帧。
            log.exception("could not persist FlashHead idle loop cache %s", path)
            staging.unlink(missing_ok=True)
            fingerprint.unlink(missing_ok=True)


def _mean_frame_delta(frames: list[np.ndarray]) -> float:
    """相邻帧的平均像素差。接近 0 说明模型对静音几乎不动，待机循环等同静态图。"""
    if len(frames) < 2:
        return 0.0
    deltas = [
        float(np.abs(current.astype(np.int16) - following.astype(np.int16)).mean())
        for current, following in pairwise(frames)
    ]
    return sum(deltas) / len(deltas)


def _avatar_source(avatar_dir: Path) -> Path:
    manifest = json.loads((avatar_dir / "avatar.json").read_text("utf-8"))
    source = avatar_dir / manifest["source"]
    if not source.is_file() or source.parent != avatar_dir:
        raise RuntimeError(f"invalid FlashHead avatar manifest: {avatar_dir}")
    return source


class NativeFlashHeadSession:
    def __init__(
        self,
        settings: Settings,
        modules: _FlashHeadModules,
        pipeline: object,
        infer_params: dict,
        avatar_path: Path,
        session_id: str,
        idle_frames: list[np.ndarray] | None = None,
    ) -> None:
        self.settings = settings
        self.modules = modules
        self.pipeline = pipeline
        self.infer_params = infer_params
        self.avatar_path = avatar_path
        self.session_id = session_id
        self.slice_frames = infer_params["frame_num"] - infer_params["motion_frames_num"]
        self.input_chunk_bytes = self.slice_frames * settings.sample_rate // settings.fps * 2
        self.audio_frame_bytes = settings.sample_rate // settings.fps * 2
        self._pcm_pending = bytearray()
        self._audio_pending = bytearray()
        self._audio_frames: deque[bytes] = deque()
        self._generated_frames: deque[np.ndarray] = deque()
        self._speech_lock = threading.Lock()
        self._current_utterance_id: str | None = None
        self._expected_frames: int | None = None
        self._total_audio_frames = 0
        self._speech_frames_emitted = 0
        self._epoch = 0
        self._stop = threading.Event()
        self._force_keyframe = threading.Event()
        self._closed = False
        self._frames_emitted = 0
        self._commands: queue.Queue[tuple[int, np.ndarray]] = queue.Queue(
            maxsize=settings.queue_size
        )
        self._results: queue.Queue[tuple[int, np.ndarray]] = queue.Queue(
            maxsize=settings.queue_size
        )
        self._out: queue.Queue[RenderedMedia | BaseException] = queue.Queue(
            maxsize=settings.queue_size
        )
        self._idle_frames = list(idle_frames or ()) or [self._load_idle_frame()]
        self._idle_index = 0
        log.info(
            "FlashHead session %s uses %d idle frame(s)", session_id, len(self._idle_frames)
        )
        self._threads = [
            threading.Thread(
                target=self._inference_loop,
                name=f"flashhead-infer-{session_id}",
                daemon=True,
            ),
            threading.Thread(
                target=self._output_loop,
                name=f"flashhead-encode-{session_id}",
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
            self._epoch += 1
            self._current_utterance_id = utterance_id
            self._reset_buffers_locked()

    def push_pcm(self, chunk: bytes) -> None:
        if self._stop.is_set() or not chunk:
            return
        if len(chunk) % 2:
            raise ValueError("s16le PCM chunk must contain complete samples")
        blocks: list[tuple[int, bytes]] = []
        with self._speech_lock:
            if self._current_utterance_id is None or self._expected_frames is not None:
                raise RuntimeError("no writable speech is active")
            self._pcm_pending.extend(chunk)
            self._audio_pending.extend(chunk)
            self._collect_audio_frames_locked()
            while len(self._pcm_pending) >= self.input_chunk_bytes:
                block = bytes(self._pcm_pending[: self.input_chunk_bytes])
                del self._pcm_pending[: self.input_chunk_bytes]
                blocks.append((self._epoch, block))
        for epoch, block in blocks:
            self._enqueue_pcm(epoch, block)

    def finish_speech(self, utterance_id: str) -> None:
        block: tuple[int, bytes] | None = None
        with self._speech_lock:
            if self._current_utterance_id != utterance_id:
                raise RuntimeError("speech is not active")
            if self._expected_frames is not None:
                return
            if self._pcm_pending:
                block = (
                    self._epoch,
                    bytes(self._pcm_pending).ljust(self.input_chunk_bytes, b"\x00"),
                )
                self._pcm_pending.clear()
            self._collect_audio_frames_locked(final=True)
            self._expected_frames = self._total_audio_frames
            if self._expected_frames == 0:
                raise ValueError("speech PCM must not be empty")
        if block is not None:
            self._enqueue_pcm(*block)

    def interrupt_speech(self, utterance_id: str | None = None) -> bool:
        with self._speech_lock:
            current = self._current_utterance_id
            if current is not None and utterance_id is not None and utterance_id != current:
                return False
            interrupted = current is not None
            self._epoch += 1
            self._current_utterance_id = None
            self._expected_frames = None
            self._reset_buffers_locked()
            self._force_keyframe.set()
        self._drain(self._commands)
        self._drain(self._results)
        self._drain(self._out)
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
        for thread in self._threads:
            thread.join(timeout=3)

    def _collect_audio_frames_locked(self, *, final: bool = False) -> None:
        while len(self._audio_pending) >= self.audio_frame_bytes:
            self._audio_frames.append(bytes(self._audio_pending[: self.audio_frame_bytes]))
            del self._audio_pending[: self.audio_frame_bytes]
            self._total_audio_frames += 1
        if final and self._audio_pending:
            self._audio_frames.append(
                bytes(self._audio_pending).ljust(self.audio_frame_bytes, b"\x00")
            )
            self._audio_pending.clear()
            self._total_audio_frames += 1

    def _enqueue_pcm(self, epoch: int, pcm: bytes) -> None:
        source = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        audio = self.modules.resample_poly(source, 2, 3).astype(np.float32)
        expected = self.slice_frames * self.settings.render_sample_rate // self.settings.fps
        if audio.shape[0] != expected:
            audio = np.resize(audio, expected).astype(np.float32)
        while not self._stop.is_set():
            try:
                self._commands.put((epoch, audio), timeout=0.1)
                return
            except queue.Full:
                continue

    def _inference_loop(self) -> None:
        worker_epoch = -1
        audio_dq: deque[float] = deque()
        cached_samples = (
            self.infer_params["sample_rate"] * self.infer_params["cached_audio_duration"]
        )
        audio_end_idx = self.infer_params["cached_audio_duration"] * self.settings.fps
        audio_start_idx = audio_end_idx - self.infer_params["frame_num"]
        try:
            while not self._stop.is_set():
                try:
                    epoch, audio = self._commands.get(timeout=0.1)
                except queue.Empty:
                    continue
                if epoch != worker_epoch:
                    self.modules.get_base_data(
                        self.pipeline,
                        cond_image_path_or_dir=str(self.avatar_path),
                        base_seed=self.settings.flashhead_seed,
                        use_face_crop=self.settings.flashhead_use_face_crop,
                    )
                    audio_dq = deque([0.0] * cached_samples, maxlen=cached_samples)
                    worker_epoch = epoch
                audio_dq.extend(audio.tolist())
                embedding = self.modules.get_audio_embedding(
                    self.pipeline,
                    np.asarray(audio_dq, dtype=np.float32),
                    audio_start_idx,
                    audio_end_idx,
                )
                video = self.modules.run_pipeline(self.pipeline, embedding)
                video = video[self.infer_params["motion_frames_num"] :]
                frames = video.cpu().numpy().clip(0, 255).astype(np.uint8)
                frames = frames[..., ::-1].copy()
                while not self._stop.is_set():
                    try:
                        self._results.put((epoch, frames), timeout=0.1)
                        break
                    except queue.Full:
                        continue
        except Exception as exc:  # noqa: BLE001
            self._put_error(exc)
            self._stop.set()

    def _output_loop(self) -> None:
        try:
            encoder = self._create_encoder()
            interval = 1.0 / self.settings.fps
            started_at = time.perf_counter()
            while not self._stop.is_set():
                target = started_at + self._frames_emitted * interval
                remaining = target - time.perf_counter()
                if remaining > 0:
                    self._stop.wait(remaining)
                    if self._stop.is_set():
                        return
                self._collect_generated_frames()
                audio: bytes | None = None
                utterance_id: str | None = None
                speech_ended = False
                final_pts_us: int | None = None
                with self._speech_lock:
                    epoch = self._epoch
                    if (
                        self._current_utterance_id is not None
                        and self._generated_frames
                        and self._audio_frames
                    ):
                        frame = self._generated_frames.popleft()
                        audio = self._audio_frames.popleft()
                        utterance_id = self._current_utterance_id
                        self._speech_frames_emitted += 1
                    else:
                        frame = self._next_idle_frame()
                    force_keyframe = self._force_keyframe.is_set()
                    if force_keyframe:
                        self._force_keyframe.clear()
                pts_us = self._frames_emitted * 1_000_000 // self.settings.fps
                packets = tuple(
                    self._encode_frame(
                        encoder,
                        frame,
                        self._frames_emitted,
                        force_keyframe=force_keyframe,
                    )
                )
                with self._speech_lock:
                    if epoch != self._epoch:
                        continue
                    self._frames_emitted += 1
                    if (
                        self._current_utterance_id is not None
                        and self._expected_frames is not None
                        and self._speech_frames_emitted >= self._expected_frames
                    ):
                        utterance_id = self._current_utterance_id
                        speech_ended = True
                        final_pts_us = self._frames_emitted * 1_000_000 // self.settings.fps
                        self._current_utterance_id = None
                        self._expected_frames = None
                        self._reset_buffers_locked()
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

    def _collect_generated_frames(self) -> None:
        while True:
            try:
                epoch, frames = self._results.get_nowait()
            except queue.Empty:
                return
            with self._speech_lock:
                if epoch == self._epoch and self._current_utterance_id is not None:
                    self._generated_frames.extend(frames)

    def _next_idle_frame(self) -> np.ndarray:
        """待机帧按来回镜像顺序推进，循环回到起点时不会出现方向突变。"""
        length = len(self._idle_frames)
        index = self._idle_index
        self._idle_index = (index + 1) % (2 * length) if length > 1 else 0
        turn, offset = divmod(index, length)
        return self._idle_frames[offset if turn % 2 == 0 else length - offset - 1]

    def _load_idle_frame(self) -> np.ndarray:
        frame = self.modules.cv2.imread(str(self.avatar_path))
        if frame is None:
            raise RuntimeError(f"could not decode FlashHead avatar: {self.avatar_path}")
        width = int(self.infer_params["width"])
        height = int(self.infer_params["height"])
        return self.modules.cv2.resize(frame, (width, height))

    def _create_encoder(self):
        height, width = self._idle_frames[0].shape[:2]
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
            "repeat_headers": "1",
            "annexb": "1",
            "rc-lookahead": "0",
        }
        codec.open()
        return codec

    def _encode_frame(
        self,
        encoder,
        image: np.ndarray,
        frame_index: int,
        *,
        force_keyframe: bool,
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

    def _reset_buffers_locked(self) -> None:
        self._pcm_pending.clear()
        self._audio_pending.clear()
        self._audio_frames.clear()
        self._generated_frames.clear()
        self._total_audio_frames = 0
        self._speech_frames_emitted = 0

    @staticmethod
    def _drain(target: queue.Queue) -> None:
        while True:
            try:
                target.get_nowait()
            except queue.Empty:
                return

    def _put_error(self, exc: BaseException) -> None:
        self._put(exc)

    def _put(self, item: RenderedMedia | BaseException) -> bool:
        while not self._stop.is_set() or isinstance(item, BaseException):
            try:
                self._out.put(item, timeout=0.1)
                return True
            except queue.Full:
                if self._stop.is_set():
                    return False
        return False
