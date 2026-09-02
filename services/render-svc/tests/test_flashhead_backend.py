from __future__ import annotations

import queue
import threading
from collections import OrderedDict, deque
from pathlib import Path
from types import SimpleNamespace
from typing import Self

import numpy as np

from dh_render.config import Settings
from dh_render.flashhead_backend import FlashHeadBackend, NativeFlashHeadSession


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
    session._idle_frames = [np.full((4, 4, 3), value, dtype=np.uint8) for value in range(3)]
    session._idle_index = 0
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


def test_idle_frames_cycle_back_and_forth() -> None:
    session = make_session()

    order = [int(session._next_idle_frame()[0, 0, 0]) for _ in range(8)]

    assert order == [0, 1, 2, 2, 1, 0, 0, 1]


def test_single_idle_frame_keeps_static_avatar() -> None:
    session = make_session()
    session._idle_frames = [np.zeros((4, 4, 3), dtype=np.uint8)]

    assert all(session._next_idle_frame().shape == (4, 4, 3) for _ in range(4))
    assert session._idle_index == 0


def test_idle_loop_is_rendered_once_and_cached_per_avatar(tmp_path) -> None:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    backend.settings = Settings(
        runtime_root=str(tmp_path),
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
        flashhead_idle_seconds=2,
    )
    backend.infer_params = {"width": 4, "height": 4}
    backend._idle_cache = OrderedDict()
    backend._idle_failures = {}
    backend._idle_lock = threading.Lock()
    renders: list[int] = []

    def render(_avatar_path, target):
        renders.append(target)
        return [np.zeros((4, 4, 3), dtype=np.uint8) for _ in range(target)]

    backend._render_idle_frames = render
    backend._read_idle_cache = lambda _dir, _source, _target: None
    backend._write_idle_cache = lambda _dir, _source, _frames: None

    first = backend._ensure_idle_frames("a1", tmp_path, tmp_path / "source.png")
    second = backend._ensure_idle_frames("a1", tmp_path, tmp_path / "source.png")

    assert renders == [50]
    assert len(first) == 50
    assert second is first


def test_idle_loop_falls_back_to_static_frame_when_rendering_fails(tmp_path) -> None:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    backend.settings = Settings(
        runtime_root=str(tmp_path),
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
        flashhead_idle_seconds=2,
    )
    backend.infer_params = {"width": 4, "height": 4}
    backend._idle_cache = OrderedDict()
    backend._idle_failures = {}
    backend._idle_lock = threading.Lock()
    attempts: list[int] = []

    def explode(_avatar_path, _target):
        attempts.append(1)
        raise RuntimeError("cuda oom")

    backend._render_idle_frames = explode
    backend._read_idle_cache = lambda _dir, _source, _target: None
    backend._write_idle_cache = lambda _dir, _source, _frames: None

    assert backend._ensure_idle_frames("a1", tmp_path, tmp_path / "source.png") == []
    # 首次 TorchDynamo 编译失败是偶发的，失败不进缓存，后续会话要能重试。
    assert backend._ensure_idle_frames("a1", tmp_path, tmp_path / "source.png") == []
    assert backend._ensure_idle_frames("a1", tmp_path, tmp_path / "source.png") == []
    assert backend._ensure_idle_frames("a1", tmp_path, tmp_path / "source.png") == []
    assert len(attempts) == 3


def test_idle_loop_is_disabled_when_seconds_is_zero(tmp_path) -> None:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    backend.settings = Settings(
        runtime_root=str(tmp_path),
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
        flashhead_idle_seconds=0,
    )
    backend._idle_cache = OrderedDict()
    backend._idle_failures = {}
    backend._idle_lock = threading.Lock()

    assert backend._ensure_idle_frames("a1", tmp_path, tmp_path / "source.png") == []


def test_every_avatar_idle_loop_is_warmed_up_at_startup(monkeypatch, tmp_path) -> None:
    for avatar_id in ("av_one", "av_two"):
        avatar = tmp_path / "data" / "avatars" / avatar_id
        avatar.mkdir(parents=True)
        (avatar / "source.png").write_bytes(b"image")
        (avatar / "avatar.json").write_text(
            f'{{"avatarId":"{avatar_id}","backend":"flashhead","source":"source.png"}}',
            "utf-8",
        )
    pipeline_module = SimpleNamespace(COMPILE_MODEL=True, COMPILE_VAE=True)
    inference_module = SimpleNamespace(
        get_pipeline=lambda **_kwargs: SimpleNamespace(),
        get_base_data=object(),
        get_infer_params=lambda: {"tgt_fps": 25, "sample_rate": 16000},
        get_audio_embedding=object(),
        run_pipeline=object(),
    )
    modules = {
        "flash_head.inference": inference_module,
        "flash_head.src.pipeline.flash_head_pipeline": pipeline_module,
        "av": SimpleNamespace(),
        "cv2": SimpleNamespace(),
        "scipy.signal": SimpleNamespace(resample_poly=object()),
    }
    monkeypatch.setattr(
        "dh_render.flashhead_backend.importlib.import_module", modules.__getitem__
    )
    warmed: list[str] = []
    monkeypatch.setattr(
        FlashHeadBackend,
        "_ensure_idle_frames",
        lambda _self, avatar_id, _dir, _path: warmed.append(avatar_id) or [],
    )
    config = Settings(
        runtime_root=str(tmp_path),
        default_avatar_id="av_one",
        sample_rate=24000,
        render_sample_rate=16000,
        fps=25,
        batch_size=8,
        max_concurrency=1,
        queue_size=4,
        bitrate=2_000_000,
        port=19005,
        backend="flashhead",
        flashhead_idle_seconds=4,
    )

    FlashHeadBackend(config)

    # 建流等不起一次推理，所以每个形象的循环都要在启动阶段备好；"default" 只是别名。
    assert warmed == ["av_one", "av_two"]


class _FakeStream:
    def __init__(self) -> None:
        self.options: dict[str, str] = {}
        self.height = 0
        self.width = 0
        self.pix_fmt = ""

    def encode(self, frame=None):
        return [b"packet"]


class _FakeContainer:
    def __init__(self) -> None:
        self.muxed = 0

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc) -> bool:
        return False

    def add_stream(self, _codec: str, rate: int) -> _FakeStream:
        self.rate = rate
        return _FakeStream()

    def mux(self, _packets) -> None:
        self.muxed += 1


class _FakeDecodedFrame:
    def __init__(self, image: np.ndarray) -> None:
        self.image = image

    def to_ndarray(self, format: str) -> np.ndarray:
        return self.image


class _FakeDecodeContainer:
    def __init__(self, frames: list[np.ndarray]) -> None:
        self.frames = frames

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc) -> bool:
        return False

    def decode(self, video: int = 0) -> list[_FakeDecodedFrame]:
        return [_FakeDecodedFrame(image) for image in self.frames]


def make_idle_backend(tmp_path, frames: list[np.ndarray], **overrides) -> FlashHeadBackend:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    backend.settings = Settings(
        runtime_root=str(tmp_path),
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
        flashhead_idle_seconds=2,
        **overrides,
    )
    height, width = frames[0].shape[:2]
    backend.infer_params = {"width": width, "height": height}

    def fake_open(path: str, mode: str = "r", format: str | None = None):
        if mode == "w":
            Path(path).write_bytes(b"video")
            return _FakeContainer()
        return _FakeDecodeContainer(frames)

    backend.modules = SimpleNamespace(
        av=SimpleNamespace(
            open=fake_open,
            VideoFrame=SimpleNamespace(from_ndarray=lambda image, format: image),
        )
    )
    return backend


def write_idle_loop(tmp_path, backend: FlashHeadBackend, frames: list[np.ndarray]) -> Path:
    source = tmp_path / "source.png"
    source.write_bytes(b"image")
    backend._write_idle_cache(tmp_path, source, frames)
    return source


def test_idle_loop_is_reused_when_it_was_rendered_under_the_same_settings(tmp_path) -> None:
    frames = [np.zeros((4, 4, 3), dtype=np.uint8) for _ in range(3)]
    backend = make_idle_backend(tmp_path, frames)
    source = write_idle_loop(tmp_path, backend, frames)

    assert (tmp_path / "idle_loop.json").is_file()
    assert backend._read_idle_cache(tmp_path, source, len(frames)) is not None


def test_idle_loop_is_discarded_when_the_crop_setting_changes(tmp_path) -> None:
    frames = [np.zeros((4, 4, 3), dtype=np.uint8) for _ in range(3)]
    backend = make_idle_backend(tmp_path, frames)
    source = write_idle_loop(tmp_path, backend, frames)
    cropped = make_idle_backend(tmp_path, frames, flashhead_use_face_crop=True)

    # 头肩取景与整图取景生成的循环分辨率相同，只有指纹能把两者区分开。
    assert cropped._read_idle_cache(tmp_path, source, len(frames)) is None


def test_idle_loop_is_discarded_when_the_reference_image_changes(tmp_path) -> None:
    frames = [np.zeros((4, 4, 3), dtype=np.uint8) for _ in range(3)]
    backend = make_idle_backend(tmp_path, frames)
    source = write_idle_loop(tmp_path, backend, frames)
    source.write_bytes(b"a different portrait")

    assert backend._read_idle_cache(tmp_path, source, len(frames)) is None


def test_idle_loop_without_a_fingerprint_is_regenerated(tmp_path) -> None:
    frames = [np.zeros((4, 4, 3), dtype=np.uint8) for _ in range(3)]
    backend = make_idle_backend(tmp_path, frames)
    source = write_idle_loop(tmp_path, backend, frames)
    (tmp_path / "idle_loop.json").unlink()

    # 指纹落地之前生成的循环取景不明，只能重新生成一次。
    assert backend._read_idle_cache(tmp_path, source, len(frames)) is None


def test_idle_cache_is_written_with_an_explicit_container_format(tmp_path) -> None:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    backend.settings = Settings(
        runtime_root=str(tmp_path),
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
    opened: list[tuple[str, str, str | None]] = []

    def fake_open(path: str, mode: str = "r", format: str | None = None) -> _FakeContainer:
        opened.append((path, mode, format))
        Path(path).write_bytes(b"video")
        return _FakeContainer()

    backend.modules = SimpleNamespace(
        av=SimpleNamespace(
            open=fake_open,
            VideoFrame=SimpleNamespace(from_ndarray=lambda image, format: image),
        )
    )
    cache = tmp_path / "idle_loop.mp4"

    source = tmp_path / "source.png"
    source.write_bytes(b"image")

    backend._write_idle_cache(tmp_path, source, [np.zeros((4, 4, 3), dtype=np.uint8)])

    # 临时文件是 .mp4.tmp，pyav 无法从后缀推断容器，必须显式传 format。
    assert opened == [(f"{cache}.tmp", "w", "mp4")]
    assert cache.is_file()
    assert not (tmp_path / "idle_loop.mp4.tmp").exists()


def test_building_a_session_never_renders_an_idle_loop(tmp_path) -> None:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    backend.settings = Settings(
        runtime_root=str(tmp_path),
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
        flashhead_idle_seconds=2,
    )
    backend._idle_cache = OrderedDict()
    backend._idle_failures = {}
    backend._idle_lock = threading.Lock()
    backend._read_idle_cache = lambda _dir, _source, _target: None

    def explode(*_args, **_kwargs):
        raise AssertionError("session setup must not run inference")

    backend._render_idle_frames = explode

    # app 等 session.ready 只有 5 秒，一次完整推理要二十秒以上，建流路径只能读缓存。
    assert backend.cached_idle_frames("a1", tmp_path, tmp_path / "source.png") == []


def test_cached_idle_loop_is_reused_across_sessions(tmp_path) -> None:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    backend.settings = Settings(
        runtime_root=str(tmp_path),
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
        flashhead_idle_seconds=2,
    )
    backend._idle_cache = OrderedDict()
    backend._idle_failures = {}
    backend._idle_lock = threading.Lock()
    reads: list[int] = []
    loop = [np.zeros((4, 4, 3), dtype=np.uint8) for _ in range(50)]

    def read(_dir, _source, _target):
        reads.append(1)
        return loop

    backend._read_idle_cache = read

    first = backend.cached_idle_frames("a1", tmp_path, tmp_path / "source.png")
    second = backend.cached_idle_frames("a1", tmp_path, tmp_path / "source.png")

    assert first is loop
    assert second is loop
    assert len(reads) == 1


def test_eager_model_is_restored_after_idle_rendering() -> None:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    original = object()
    compiled = SimpleNamespace(_orig_mod=original)
    backend.pipeline = SimpleNamespace(model=compiled)

    with backend._eager_model():
        # 编译过的模型在目标环境上随机崩，待机生成要走原始模型。
        assert backend.pipeline.model is original

    assert backend.pipeline.model is compiled


def test_eager_model_is_a_noop_without_compilation() -> None:
    backend = FlashHeadBackend.__new__(FlashHeadBackend)
    plain = object()
    backend.pipeline = SimpleNamespace(model=plain)

    with backend._eager_model():
        assert backend.pipeline.model is plain

    assert backend.pipeline.model is plain
