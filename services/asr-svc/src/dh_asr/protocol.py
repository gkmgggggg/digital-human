from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from typing import Literal


class ProtocolError(ValueError):
    """The incoming PCM record stream is malformed."""


@dataclass(slots=True, frozen=True)
class PCMRecord:
    pts_us: int
    payload: bytes


def sanitize_pcm_for_funasr(payload: bytes) -> bytes:
    """Nudge a leading sample that FunASR would mistake for an MPEG sync word.

    FunASR 1.4.3 sniffs raw PCM bytes for container magic before decoding them.
    A record starting with ``FF Ex`` looks like an MPEG frame header, so the
    whole segment is handed to the mpg123 decoder and fails, losing that
    utterance. Digital silence commonly encodes as ``FF FF`` (sample -1), which
    lands in that range, so low-level audio triggers it intermittently. Lowering
    the first sample by one LSB defeats the sniff and is inaudible.
    """
    if len(payload) >= 2 and payload[0] == 0xFF and payload[1] & 0xE0 == 0xE0:
        return b"\xfe" + payload[1:]
    return payload


class PCMRecordParser:
    HEADER_SIZE = 12

    def __init__(self, max_payload_bytes: int) -> None:
        self._max_payload_bytes = max_payload_bytes
        self._buffer = bytearray()
        self._payload_length: int | None = None
        self._pts_us = 0

    def feed(self, data: bytes) -> list[PCMRecord]:
        self._buffer.extend(data)
        records: list[PCMRecord] = []
        while True:
            if self._payload_length is None:
                if len(self._buffer) < self.HEADER_SIZE:
                    break
                self._pts_us = int.from_bytes(self._buffer[:8], "big")
                self._payload_length = int.from_bytes(self._buffer[8:12], "big")
                del self._buffer[: self.HEADER_SIZE]
                if self._payload_length > self._max_payload_bytes:
                    raise ProtocolError(
                        f"PCM record exceeds {self._max_payload_bytes} bytes"
                    )
                if self._payload_length % 2:
                    raise ProtocolError("s16le PCM record length must be even")
            if len(self._buffer) < self._payload_length:
                break
            payload = bytes(self._buffer[: self._payload_length])
            del self._buffer[: self._payload_length]
            records.append(PCMRecord(self._pts_us, payload))
            self._payload_length = None
        return records

    def finish(self) -> None:
        if self._payload_length is not None or self._buffer:
            raise ProtocolError("incomplete PCM record at end of request")


EventType = Literal["vad.start", "vad.end", "asr.partial", "asr.final"]


@dataclass(slots=True, frozen=True)
class ASREvent:
    type: EventType
    text: str = ""

    def as_dict(self) -> dict[str, str]:
        payload: dict[str, str] = {"type": self.type}
        if self.text:
            payload["text"] = self.text
        return payload


class FastEnergyVAD:
    """Small, streaming VAD used only for prompt barge-in control events."""

    def __init__(
        self,
        *,
        sample_rate: int,
        frame_ms: int,
        start_frames: int,
        end_frames: int,
        rms_threshold: int,
        peak_threshold: int,
    ) -> None:
        self._frame_bytes = sample_rate * frame_ms // 1000 * 2
        self._start_frames = start_frames
        self._end_frames = end_frames
        self._rms_threshold = rms_threshold
        self._peak_threshold = peak_threshold
        self._buffer = bytearray()
        self._speech_frames = 0
        self._silence_frames = 0
        self._active = False

    def feed(self, pcm: bytes) -> list[ASREvent]:
        self._buffer.extend(pcm)
        events: list[ASREvent] = []
        while len(self._buffer) >= self._frame_bytes:
            frame = bytes(self._buffer[: self._frame_bytes])
            del self._buffer[: self._frame_bytes]
            event = self._accept_frame(frame)
            if event is not None:
                events.append(event)
        return events

    def finish(self) -> list[ASREvent]:
        if self._active:
            self._active = False
            return [ASREvent("vad.end")]
        return []

    def _accept_frame(self, frame: bytes) -> ASREvent | None:
        samples = struct.unpack(f"<{len(frame) // 2}h", frame)
        peak = max(abs(sample) for sample in samples)
        rms = math.isqrt(sum(sample * sample for sample in samples) // len(samples))
        speech = rms >= self._rms_threshold and peak >= self._peak_threshold

        if not self._active:
            self._speech_frames = self._speech_frames + 1 if speech else 0
            if self._speech_frames >= self._start_frames:
                self._active = True
                self._silence_frames = 0
                return ASREvent("vad.start")
            return None

        if speech:
            self._silence_frames = 0
            return None
        self._silence_frames += 1
        if self._silence_frames >= self._end_frames:
            self._active = False
            self._speech_frames = 0
            return ASREvent("vad.end")
        return None


class FunASRResultMapper:
    def __init__(self) -> None:
        self._online_text = ""

    def map(self, message: str | bytes) -> list[ASREvent]:
        if isinstance(message, bytes):
            message = message.decode("utf-8")
        try:
            data = json.loads(message)
        except json.JSONDecodeError as exc:
            raise ProtocolError("FunASR returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise ProtocolError("FunASR result must be a JSON object")

        mode = str(data.get("mode", ""))
        text = str(data.get("text", "")).strip()
        if not text:
            return []
        if mode in {"online", "2pass-online"}:
            self._online_text += text
            return [ASREvent("asr.partial", self._online_text)]
        if mode in {"offline", "2pass-offline"}:
            self._online_text = ""
            return [ASREvent("asr.final", text)]
        return []
