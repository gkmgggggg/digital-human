import json
import struct

import pytest

from dh_asr.protocol import (
    FastEnergyVAD,
    FunASRResultMapper,
    PCMRecordParser,
    ProtocolError,
)


def record(pts_us: int, pcm: bytes) -> bytes:
    return pts_us.to_bytes(8, "big") + len(pcm).to_bytes(4, "big") + pcm


def test_pcm_parser_supports_arbitrary_splits_and_coalescing():
    parser = PCMRecordParser(1024)
    wire = record(20_000, b"\x01\x00\x02\x00") + record(40_000, b"\x03\x00")
    parsed = []
    for chunk in (wire[:3], wire[3:15], wire[15:]):
        parsed.extend(parser.feed(chunk))
    parser.finish()
    assert [(item.pts_us, item.payload) for item in parsed] == [
        (20_000, b"\x01\x00\x02\x00"),
        (40_000, b"\x03\x00"),
    ]


def test_pcm_parser_rejects_odd_oversized_and_incomplete_records():
    with pytest.raises(ProtocolError, match="even"):
        PCMRecordParser(1024).feed(record(0, b"x"))
    with pytest.raises(ProtocolError, match="exceeds"):
        PCMRecordParser(2).feed(record(0, b"\0\0\0\0")[:12])
    parser = PCMRecordParser(1024)
    parser.feed(record(0, b"\0\0")[:-1])
    with pytest.raises(ProtocolError, match="incomplete"):
        parser.finish()


def test_funasr_result_mapping_accumulates_partial_and_resets_after_final():
    mapper = FunASRResultMapper()
    first = mapper.map(json.dumps({"mode": "2pass-online", "text": "你"}))
    second = mapper.map(json.dumps({"mode": "2pass-online", "text": "好"}))
    final = mapper.map(json.dumps({"mode": "2pass-offline", "text": "你好。"}))
    next_partial = mapper.map(json.dumps({"mode": "2pass-online", "text": "再"}))
    assert [event.text for event in first + second] == ["你", "你好"]
    assert [(event.type, event.text) for event in final] == [("asr.final", "你好。")]
    assert next_partial[0].text == "再"


def test_fast_vad_emits_one_start_and_end():
    vad = FastEnergyVAD(
        sample_rate=16000,
        frame_ms=20,
        start_frames=2,
        end_frames=2,
        rms_threshold=500,
        peak_threshold=1000,
    )
    speech = struct.pack("<320h", *([2000] * 320))
    silence = bytes(640)
    events = vad.feed(speech + speech + speech + silence + silence)
    assert [event.type for event in events] == ["vad.start", "vad.end"]
