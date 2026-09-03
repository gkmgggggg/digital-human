"""上行音频的解析、重采样与分帧。

只服务于管理后台的服务自测通路（api/admin_debug.py）：把运维上传的音频
变成 ASR 要求的 16kHz mono s16le，再按 20ms 切帧喂进 ASRClient。

刻意不引入 soundfile / librosa / av —— app 服务自己从不解码音频
（admin/voice_processor.py 是把原始文件透传给 tts-svc 的），
为一个调试端点拉进解码依赖不划算。因此这里只认两种输入：

* PCM16 的 RIFF/WAVE 文件
* 裸 s16le PCM（采样率由调用方声明）

管理页会先用浏览器的 WebAudio 把 mp3/m4a/ogg 解码成裸 PCM 再上传，
所以运维侧感知不到这个限制；限制只对直接用 curl 的调用者可见。

全部是无 IO 的纯函数。
"""
from __future__ import annotations

import struct
from collections.abc import Iterator

import numpy as np

__all__ = [
    "decode_upload",
    "downmix_to_mono",
    "iter_frames",
    "parse_wav",
    "resample_s16le",
]

WAV_FORMAT_PCM = 0x0001
WAV_FORMAT_EXTENSIBLE = 0xFFFE


def parse_wav(data: bytes) -> tuple[bytes, int, int]:
    """解析 RIFF/WAVE，返回 (pcm, sample_rate, channels)。

    只接受 16 位整数 PCM。块遍历是必须的：真实文件里 ``fmt ``与 ``data``
    之间常夹着 ``LIST`` / ``fact`` 等块，按固定偏移读会拿到垃圾数据。
    """
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("不是合法的 RIFF/WAVE 文件")

    sample_rate = 0
    channels = 0
    bits = 0
    pcm: bytes | None = None

    pos = 12
    while pos + 8 <= len(data):
        chunk_id = data[pos : pos + 4]
        (chunk_size,) = struct.unpack_from("<I", data, pos + 4)
        body = pos + 8
        if chunk_id == b"fmt ":
            if chunk_size < 16 or body + 16 > len(data):
                raise ValueError("WAV 的 fmt 块不完整")
            fmt_tag, channels, sample_rate, _byte_rate, _align, bits = struct.unpack_from(
                "<HHIIHH", data, body
            )
            if fmt_tag not in (WAV_FORMAT_PCM, WAV_FORMAT_EXTENSIBLE):
                raise ValueError(f"仅支持 PCM 编码的 WAV，实际格式标记为 0x{fmt_tag:04x}")
        elif chunk_id == b"data":
            # 末块的 size 字段可能大于真实剩余长度（录音中断的文件），按实际截断。
            pcm = data[body : body + min(chunk_size, len(data) - body)]
        # 块以偶数字节对齐，奇数长度后有一个填充字节。
        pos = body + chunk_size + (chunk_size & 1)

    if pcm is None or not sample_rate or not channels:
        raise ValueError("WAV 缺少 fmt 或 data 块")
    if bits != 16:
        raise ValueError(f"仅支持 16 位 PCM，实际为 {bits} 位")
    if len(pcm) % 2:
        pcm = pcm[:-1]
    return pcm, sample_rate, channels


def downmix_to_mono(pcm: bytes, channels: int) -> bytes:
    """多声道下混成单声道。"""
    if channels <= 1:
        return pcm
    samples = np.frombuffer(pcm, dtype="<i2")
    usable = (len(samples) // channels) * channels
    if usable == 0:
        return b""
    frames = samples[:usable].reshape(-1, channels)
    # 先升到 int32 再平均，否则多声道求和会溢出 int16。
    mono = frames.astype(np.int32).mean(axis=1)
    return np.clip(mono, -32768, 32767).astype("<i2").tobytes()


def resample_s16le(pcm: bytes, src_rate: int, dst_rate: int) -> bytes:
    """线性插值重采样。

    与浏览器端 mic-worklet.js 的降采样策略一致（同为线性插值），
    因此上传文件与麦克风两条路径喂给 ASR 的信号特性可比。
    调试探针不追求抗混叠质量。
    """
    if src_rate == dst_rate:
        return pcm
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError("采样率必须为正")
    samples = np.frombuffer(pcm, dtype="<i2")
    if samples.size == 0:
        return b""
    count = int(samples.size * dst_rate / src_rate)
    if count <= 0:
        return b""
    src_idx = np.arange(samples.size, dtype=np.float64)
    dst_idx = np.arange(count, dtype=np.float64) * (src_rate / dst_rate)
    resampled = np.interp(dst_idx, src_idx, samples.astype(np.float64))
    return np.clip(np.rint(resampled), -32768, 32767).astype("<i2").tobytes()


def decode_upload(data: bytes, *, declared_rate: int, target_rate: int) -> tuple[bytes, int]:
    """把上传内容变成 target_rate 的单声道 s16le，返回 (pcm, source_rate)。

    RIFF 开头按 WAV 解析（忽略 declared_rate，以文件头为准）；
    否则按 declared_rate 的裸 s16le 处理。
    """
    if data[:4] == b"RIFF":
        pcm, rate, channels = parse_wav(data)
        pcm = downmix_to_mono(pcm, channels)
    else:
        if len(data) % 2:
            raise ValueError("裸 s16le PCM 的字节数必须为偶数")
        pcm, rate = data, declared_rate
    if not pcm:
        raise ValueError("音频内容为空")
    return resample_s16le(pcm, rate, target_rate), rate


def iter_frames(pcm: bytes, *, sample_rate: int, frame_ms: int) -> Iterator[tuple[bytes, int]]:
    """按 frame_ms 切帧，产出 (frame, pts_us)。

    pts 由累计样本数推导而非累加毫秒，避免整除误差随帧数累积。
    不足一帧的尾部照常产出，ASR 不要求等长帧。
    """
    frame_bytes = (sample_rate * frame_ms // 1000) * 2
    if frame_bytes <= 0:
        raise ValueError("帧长过小")
    emitted = 0
    for start in range(0, len(pcm), frame_bytes):
        frame = pcm[start : start + frame_bytes]
        if not frame:
            break
        yield frame, emitted * 1_000_000 // sample_rate
        emitted += len(frame) // 2
