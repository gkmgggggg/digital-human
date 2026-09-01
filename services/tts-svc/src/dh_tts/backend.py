from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import numpy as np


class TTSBackend(Protocol):
    sample_rate: int

    @property
    def voices(self) -> tuple[str, ...]: ...

    def synthesize(self, text: str, voice_id: str) -> Iterator[bytes]: ...

    def preview_path(self, voice_id: str) -> Path | None: ...


@dataclass(slots=True, frozen=True)
class Voice:
    mode: Literal["zero_shot", "sft"]
    speaker_id: str = ""
    prompt_text: str = ""
    prompt_wav: str = ""


class CosyVoiceBackend:
    """Thin adapter around the pinned official CosyVoice API."""

    def __init__(self, model_dir: str, voices_path: str, *, fp16: bool) -> None:
        from cosyvoice.cli.cosyvoice import AutoModel

        self._model: Any = AutoModel(model_dir=model_dir, fp16=fp16)
        self.sample_rate = int(self._model.sample_rate)
        self._voice_configs = _load_voices(voices_path)

        available_speakers = set(self._model.list_available_spks())
        for voice_id, voice in self._voice_configs.items():
            if voice.mode == "zero_shot":
                added = self._model.add_zero_shot_spk(
                    voice.prompt_text, voice.prompt_wav, voice_id
                )
                if added is not True:
                    raise RuntimeError(f"failed to register zero-shot voice {voice_id!r}")
            elif voice.speaker_id not in available_speakers:
                raise ValueError(
                    f"voice {voice_id!r} references unavailable SFT speaker "
                    f"{voice.speaker_id!r}"
                )

    @property
    def voices(self) -> tuple[str, ...]:
        return tuple(self._voice_configs)

    def preview_path(self, voice_id: str) -> Path | None:
        """参考音频路径，供上游预览内置音色。SFT 音色没有本地素材。"""
        voice = self._voice_configs.get(voice_id)
        if voice is None or voice.mode != "zero_shot":
            return None
        return Path(voice.prompt_wav)

    def synthesize(self, text: str, voice_id: str) -> Iterator[bytes]:
        voice = self._voice_configs[voice_id]
        if voice.mode == "zero_shot":
            output = self._model.inference_zero_shot(
                text,
                "",
                "",
                zero_shot_spk_id=voice_id,
                stream=True,
            )
        else:
            output = self._model.inference_sft(text, voice.speaker_id, stream=True)

        for item in output:
            speech = item["tts_speech"].detach().cpu().float().numpy()
            pcm = np.clip(speech, -1.0, 32767 / 32768)
            yield np.rint(pcm * 32768).astype("<i2", copy=False).tobytes()


def _load_voices(path: str) -> dict[str, Voice]:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot load voices config {path!r}: {exc}") from exc
    if not isinstance(raw, dict) or not raw:
        raise ValueError("voices config must be a non-empty JSON object")

    voices: dict[str, Voice] = {}
    for voice_id, value in raw.items():
        if not isinstance(voice_id, str) or not voice_id or not isinstance(value, dict):
            raise ValueError("each voice must have a non-empty string ID and object config")
        mode = value.get("mode")
        if mode == "zero_shot":
            prompt_text = value.get("promptText")
            prompt_wav = value.get("promptWav")
            if not isinstance(prompt_text, str) or not prompt_text.strip():
                raise ValueError(f"voice {voice_id!r} requires promptText")
            if not isinstance(prompt_wav, str) or not prompt_wav:
                raise ValueError(f"voice {voice_id!r} requires promptWav")
            if not Path(prompt_wav).is_file():
                raise ValueError(f"voice {voice_id!r} promptWav does not exist: {prompt_wav}")
            voices[voice_id] = Voice(
                mode="zero_shot",
                prompt_text=prompt_text.strip(),
                prompt_wav=prompt_wav,
            )
        elif mode == "sft":
            speaker_id = value.get("speakerId")
            if not isinstance(speaker_id, str) or not speaker_id:
                raise ValueError(f"voice {voice_id!r} requires speakerId")
            voices[voice_id] = Voice(mode="sft", speaker_id=speaker_id)
        else:
            raise ValueError(f"voice {voice_id!r} has unsupported mode {mode!r}")
    return voices
