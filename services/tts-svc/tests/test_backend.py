import json
import sys
from types import ModuleType

import pytest

from dh_tts.backend import CosyVoiceBackend, _load_voices


def test_load_zero_shot_and_sft_voices(tmp_path):
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"placeholder")
    config = tmp_path / "voices.json"
    config.write_text(
        json.dumps(
            {
                "voice_default": {
                    "mode": "zero_shot",
                    "promptText": "你好。",
                    "promptWav": str(wav),
                },
                "builtin": {"mode": "sft", "speakerId": "中文女"},
            }
        ),
        encoding="utf-8",
    )
    voices = _load_voices(str(config))
    assert voices["voice_default"].prompt_text == "你好。"
    assert voices["builtin"].speaker_id == "中文女"


def test_voice_config_rejects_missing_prompt_file(tmp_path):
    config = tmp_path / "voices.json"
    config.write_text(
        json.dumps(
            {
                "voice_default": {
                    "mode": "zero_shot",
                    "promptText": "你好。",
                    "promptWav": str(tmp_path / "missing.wav"),
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="does not exist"):
        _load_voices(str(config))


def test_backend_registers_zero_shot_voice_with_prompt_path(tmp_path, monkeypatch):
    wav = tmp_path / "voice.wav"
    wav.write_bytes(b"placeholder")
    config = tmp_path / "voices.json"
    config.write_text(
        json.dumps(
            {
                "voice_default": {
                    "mode": "zero_shot",
                    "promptText": "你好。",
                    "promptWav": str(wav),
                }
            }
        ),
        encoding="utf-8",
    )

    calls = []

    class FakeModel:
        sample_rate = 24000

        def list_available_spks(self):
            return []

        def add_zero_shot_spk(self, prompt_text, prompt_wav, voice_id):
            calls.append((prompt_text, prompt_wav, voice_id))
            return True

    cosyvoice_module = ModuleType("cosyvoice")
    cli_module = ModuleType("cosyvoice.cli")
    model_module = ModuleType("cosyvoice.cli.cosyvoice")
    model_module.AutoModel = lambda **_kwargs: FakeModel()
    monkeypatch.setitem(sys.modules, "cosyvoice", cosyvoice_module)
    monkeypatch.setitem(sys.modules, "cosyvoice.cli", cli_module)
    monkeypatch.setitem(sys.modules, "cosyvoice.cli.cosyvoice", model_module)

    CosyVoiceBackend("/models/test", str(config), fp16=True)

    assert calls == [("你好。", str(wav), "voice_default")]


def test_backend_registers_and_persists_voice_without_prompt_text(tmp_path, monkeypatch):
    seed_wav = tmp_path / "seed.wav"
    seed_wav.write_bytes(b"seed")
    config = tmp_path / "voices.json"
    config.write_text(
        json.dumps(
            {
                "voice_default": {
                    "mode": "zero_shot",
                    "promptText": "你好。",
                    "promptWav": str(seed_wav),
                }
            }
        ),
        encoding="utf-8",
    )
    calls = []
    cross_lingual_calls = []

    class FakeModel:
        sample_rate = 24000

        def list_available_spks(self):
            return []

        def add_zero_shot_spk(self, prompt_text, prompt_wav, voice_id):
            calls.append((prompt_text, prompt_wav, voice_id))
            return True

        def inference_cross_lingual(
            self, text, prompt_wav, *, zero_shot_spk_id, stream
        ):
            cross_lingual_calls.append((text, prompt_wav, zero_shot_spk_id, stream))
            return iter(())

    cosyvoice_module = ModuleType("cosyvoice")
    cli_module = ModuleType("cosyvoice.cli")
    model_module = ModuleType("cosyvoice.cli.cosyvoice")
    model_module.AutoModel = lambda **_kwargs: FakeModel()
    monkeypatch.setitem(sys.modules, "cosyvoice", cosyvoice_module)
    monkeypatch.setitem(sys.modules, "cosyvoice.cli", cli_module)
    monkeypatch.setitem(sys.modules, "cosyvoice.cli.cosyvoice", model_module)

    backend = CosyVoiceBackend("/models/test", str(config), fp16=True)
    uploaded = tmp_path / ".upload"
    uploaded.write_bytes(b"new voice")
    backend.register_voice("vo_new", uploaded, "", ".wav")
    assert list(backend.synthesize("测试。", "vo_new")) == []

    persisted = json.loads(config.read_text(encoding="utf-8"))
    assert persisted["vo_new"] == {
        "mode": "zero_shot",
        "promptText": "",
        "promptWav": str(tmp_path / "vo_new.wav"),
    }
    assert backend.voices == ("voice_default", "vo_new")
    assert calls[-1] == ("", str(tmp_path / "vo_new.wav"), "vo_new")
    assert cross_lingual_calls == [("测试。", "", "vo_new", True)]
