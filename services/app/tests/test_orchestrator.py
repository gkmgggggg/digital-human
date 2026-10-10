import asyncio
import json

import pytest

from dh_app.clients import ASREvent, RenderClientRouter, RenderFrame, RenderSpeechEnded
from dh_app.config import Settings
from dh_app.media.framing import FrameType
from dh_app.pipeline.fsm import State
from dh_app.pipeline.orchestrator import PipelineOrchestrator
from dh_app.session import Session


class FakeControl:
    def __init__(self):
        self.messages = []

    async def send_text(self, raw: str):
        self.messages.append(json.loads(raw))


class FakeMedia:
    is_open = True

    def __init__(self):
        self.frames = []
        self.cleared = 0

    async def send_audio(self, pcm, pts):
        self.frames.append((FrameType.AUDIO, pts, pcm))

    async def send_video_config(self, payload):
        self.frames.append((FrameType.VIDEO_CONFIG, 0, payload))

    async def send_video(self, payload, pts, *, key):
        kind = FrameType.VIDEO_KEY if key else FrameType.VIDEO_DELTA
        self.frames.append((kind, pts, payload))

    def clear(self):
        self.cleared += 1

    def set_generation(self, generation):
        self.generation = generation

    async def close(self):
        pass


class FakeASR:
    def __init__(self, events=()):
        self.events = events

    async def stream(self, chunks, **kwargs):
        async for _ in chunks:
            for event in self.events:
                yield event
            return

    async def abort(self, *args):
        pass

    async def close(self):
        pass


class FakeLLM:
    def __init__(self, deltas=("你好，很高兴见到你。",)):
        self.deltas = deltas
        self.aborted = []

    async def stream(self, messages, **kwargs):
        for delta in self.deltas:
            await asyncio.sleep(0)
            yield delta

    async def abort(self, session_id, utterance_id):
        self.aborted.append((session_id, utterance_id))

    async def close(self):
        pass


class SlowLLM(FakeLLM):
    async def stream(self, messages, **kwargs):
        yield "正在为您查询，"
        await asyncio.Event().wait()


class FakeTTS:
    def __init__(self):
        self.aborted = []

    async def stream(self, text, **kwargs):
        yield b"\x01\x00" * 240  # 10ms at 24kHz

    async def abort(self, session_id, utterance_id):
        self.aborted.append((session_id, utterance_id))

    async def close(self):
        pass


class FakeRender:
    def __init__(self):
        self.aborted = []
        self.calls = 0
        self.audio_chunks = []
        self.stream = FakeRenderStream(self)

    async def open_session(self, **kwargs):
        self.calls += 1
        return self.stream

    async def abort(self, session_id, utterance_id):
        self.aborted.append((session_id, utterance_id))

    async def close(self):
        await self.stream.close()


class FakeRenderStream:
    def __init__(self, owner):
        self.owner = owner
        self.events_queue = asyncio.Queue()
        self.current_utterance = None
        self.audio_samples = 0
        self.interrupted = []
        self.closed = False

    async def events(self):
        yield RenderFrame(FrameType.VIDEO_CONFIG, 0, b"cfg")
        yield RenderFrame(FrameType.VIDEO_KEY, 0, b"idle")
        while True:
            event = await self.events_queue.get()
            if event is None:
                return
            yield event

    async def start_speech(self, utterance_id):
        self.current_utterance = utterance_id

    async def send_audio(self, pcm):
        self.owner.audio_chunks.append(pcm)
        pts = self.audio_samples * 1_000_000 // 24000
        self.audio_samples += len(pcm) // 2
        await self.events_queue.put(RenderFrame(FrameType.AUDIO, pts, pcm))
        await self.events_queue.put(RenderFrame(FrameType.VIDEO_KEY, pts, b"speech"))

    async def end_speech(self, utterance_id):
        final_pts = self.audio_samples * 1_000_000 // 24000
        await self.events_queue.put(RenderSpeechEnded(utterance_id, final_pts))
        self.current_utterance = None

    async def interrupt(self, utterance_id):
        self.interrupted.append(utterance_id)
        self.current_utterance = None

    async def close(self):
        if self.closed:
            return
        self.closed = True
        await self.events_queue.put(None)


def make_session():
    control = FakeControl()
    session = Session(id="s_test", control=control)  # type: ignore[arg-type]
    session.fsm.to(State.LISTENING)
    session.take_pending_state()
    session.media = FakeMedia()  # type: ignore[assignment]
    return session, control


def make_orchestrator(*, asr=None, llm=None, tts=None, render=None, config=None):
    return PipelineOrchestrator(
        asr or FakeASR(),
        llm or FakeLLM(),
        tts or FakeTTS(),
        render or FakeRender(),
        config=config or Settings(max_reply_chars=120),
    )


async def wait_for_reply(orchestrator, session):
    for _ in range(20):
        task = orchestrator._get_runtime(session).reply_task
        if task is not None:
            await task
            return
        await asyncio.sleep(0)
    raise AssertionError("reply task was not started")


async def test_text_runs_full_streaming_pipeline():
    session, control = make_session()
    orchestrator = make_orchestrator()
    await orchestrator.start_session(session)
    await orchestrator.submit_text(session, "介绍一下你自己")
    await wait_for_reply(orchestrator, session)

    types = [message["type"] for message in control.messages]
    assert types == [
        "media.start", "state", "llm.delta", "state", "speak.start", "speak.stop"
    ]
    assert session.fsm.state is State.SPEAKING
    speak_start = next(message for message in control.messages if message["type"] == "speak.start")
    assert speak_start["mediaGeneration"] == 1
    speak_stop = next(message for message in control.messages if message["type"] == "speak.stop")
    assert speak_stop["reason"] == "finished"
    assert speak_stop["finalPtsUs"] == 10_000
    assert [(turn.role, turn.text) for turn in session.history] == [
        ("user", "介绍一下你自己"),
    ]
    media = session.media
    assert any(frame[0] is FrameType.AUDIO for frame in media.frames)  # type: ignore[union-attr]
    assert any(frame[0] is FrameType.VIDEO_KEY for frame in media.frames)  # type: ignore[union-attr]

    await orchestrator.playback_finished(session, speak_stop["utteranceId"])
    assert session.fsm.state is State.LISTENING
    assert control.messages[-1] == {"type": "state", "value": "listening"}
    assert [(turn.role, turn.text) for turn in session.history] == [
        ("user", "介绍一下你自己"),
        ("assistant", "你好，很高兴见到你。"),
    ]


async def test_reply_truncates_at_hard_limit_not_soft_target():
    """软目标只写进提示词，模型跑飞时按硬上限兜底截断。"""
    config = Settings(max_reply_chars=10)
    assert config.reply_hard_limit == 15
    llm = FakeLLM(deltas=("啊" * 40,))
    session, _ = make_session()
    orchestrator = make_orchestrator(llm=llm, config=config)
    await orchestrator.start_session(session)
    await orchestrator.submit_text(session, "说很长的话")
    await wait_for_reply(orchestrator, session)

    current = session.interrupt.current
    assert current is not None
    assert current.full_text == "啊" * 15


async def test_reply_truncates_at_explicit_hard_limit():
    config = Settings(max_reply_chars=10, reply_hard_limit_chars=12)
    llm = FakeLLM(deltas=("啊" * 40,))
    session, _ = make_session()
    orchestrator = make_orchestrator(llm=llm, config=config)
    await orchestrator.start_session(session)
    await orchestrator.submit_text(session, "说很长的话")
    await wait_for_reply(orchestrator, session)

    current = session.interrupt.current
    assert current is not None
    assert current.full_text == "啊" * 12
    await orchestrator.close_session(session)


async def test_multiple_segments_share_one_render_stream_and_keep_order():
    render = FakeRender()
    orchestrator = make_orchestrator(
        llm=FakeLLM(("第一段内容。第二段内容。第三段内容。",)),
        render=render,
    )
    session, control = make_session()

    await orchestrator.start_session(session)
    await orchestrator.submit_text(session, "连续回答")
    await wait_for_reply(orchestrator, session)

    assert render.calls == 1
    assert render.audio_chunks == [b"\x01\x00" * 240] * 3
    audio_pts = [pts for kind, pts, _ in session.media.frames if kind is FrameType.AUDIO]
    assert audio_pts == [0, 10_000, 20_000]  # type: ignore[union-attr]
    stop = next(message for message in control.messages if message["type"] == "speak.stop")
    assert stop["finalPtsUs"] == 30_000
    await orchestrator.close_session(session)


async def test_session_routes_to_avatar_render_backend():
    musetalk = FakeRender()
    flashhead = FakeRender()
    orchestrator = make_orchestrator(
        render=RenderClientRouter({"musetalk": musetalk, "flashhead": flashhead})
    )
    session, _control = make_session()
    session.render_backend = "flashhead"

    await orchestrator.start_session(session)

    assert musetalk.calls == 0
    assert flashhead.calls == 1
    await orchestrator.close_session(session)


async def test_interrupt_while_waiting_for_playback_commits_only_spoken_prefix():
    orchestrator = make_orchestrator()
    session, control = make_session()
    await orchestrator.start_session(session)
    await orchestrator.submit_text(session, "开始回答")
    await wait_for_reply(orchestrator, session)
    utterance = session.interrupt.current
    assert utterance is not None
    utterance.spoken_chars = 2

    await orchestrator.interrupt(session, reason="manual")

    assert session.fsm.state is State.LISTENING
    assert session.history[-1].text == "你好……（被用户打断）"
    stops = [message for message in control.messages if message["type"] == "speak.stop"]
    assert [message["reason"] for message in stops] == ["finished", "interrupted"]
    assert control.messages[-2]["type"] == "media.start"
    await orchestrator.close_session(session)


async def test_pcm_reaches_asr_and_final_starts_reply():
    events = [ASREvent("partial", "你"), ASREvent("final", "你好")]
    orchestrator = make_orchestrator(asr=FakeASR(events))
    session, control = make_session()
    await orchestrator.start_session(session)
    await orchestrator.push_audio(session, b"\x00\x00" * 320, 0)
    await wait_for_reply(orchestrator, session)

    assert "asr.partial" in [message["type"] for message in control.messages]
    assert "asr.final" in [message["type"] for message in control.messages]
    assert session.history[0].text == "你好"
    await orchestrator.close_session(session)


async def test_interrupt_cancels_reply_and_aborts_downstream():
    llm = SlowLLM()
    orchestrator = make_orchestrator(llm=llm)
    session, _ = make_session()
    await orchestrator.start_session(session)
    await orchestrator.submit_text(session, "开始回答")
    for _ in range(20):
        if session.fsm.state is State.SPEAKING:
            break
        await asyncio.sleep(0)

    await orchestrator.interrupt(session, reason="manual")
    for _ in range(10):
        if llm.aborted:
            break
        await asyncio.sleep(0)
    assert session.fsm.state is State.LISTENING
    assert session.interrupt.current is not None and session.interrupt.current.interrupted
    assert session.media.cleared == 1  # type: ignore[union-attr]
    assert llm.aborted
    await orchestrator.close_session(session)


async def test_downstream_closing_render_stream_reports_fault():
    """渲染服务单方面关流（哪怕是 1000 正常关闭）必须立刻告知前端，而不是留下黑屏。"""
    session, control = make_session()
    render = FakeRender()
    orchestrator = make_orchestrator(render=render)
    await orchestrator.start_session(session)

    runtime = orchestrator._get_runtime(session).render
    await render.stream.events_queue.put(None)  # 下游结束迭代，等价于对端关闭连接
    await asyncio.wait_for(runtime.task, timeout=1)

    assert runtime.error is not None
    errors = [m for m in control.messages if m["type"] == "error"]
    assert errors and errors[-1]["code"] == "RENDER_BUSY"


async def test_deliberate_close_does_not_report_fault():
    """主动结束会话时同一条路径不得误报渲染故障。"""
    session, control = make_session()
    orchestrator = make_orchestrator()
    await orchestrator.start_session(session)
    await orchestrator.close_session(session)

    runtime = orchestrator._get_runtime(session).render
    assert runtime.error is None
    assert not [m for m in control.messages if m["type"] == "error"]


async def test_first_output_marks_are_once_per_round_and_reset_after_playback(monkeypatch):
    from dh_app.pipeline.telemetry import recorder

    records = []
    monkeypatch.setattr(
        recorder, "emit", lambda operation, **payload: records.append((operation, payload))
    )
    session, _ = make_session()
    orchestrator = make_orchestrator(
        llm=FakeLLM(("第一句话足够长，可以朗读。", "第二句话也可以朗读。"))
    )
    await orchestrator.start_session(session)
    try:
        await orchestrator.submit_text(session, "测试多个句子")
        await wait_for_reply(orchestrator, session)
        runtime = orchestrator._get_runtime(session)
        first_id = runtime.awaiting_playback_utterance_id
        marks = [data for op, data in records if op == "event" and data["utterance_id"] == first_id]
        names = [data["event"] for data in marks]
        for name in [
            "input_received",
            "input_final",
            "llm_request_started",
            "llm_first_delta",
            "first_segment_ready",
            "speaking_started",
            "tts_request_started",
            "tts_first_pcm",
            "render_first_audio",
            "render_first_video",
        ]:
            assert names.count(name) == 1
        assert len(orchestrator.render.for_backend("musetalk").audio_chunks) > 1
        assert all("elapsed_ms" in mark and "occurred_at" in mark for mark in marks)
        assert names.index("tts_first_pcm") < names.index("render_first_audio")
        assert names.index("render_first_audio") < names.index("render_first_video")
        assert not runtime.render.first_audio_recorded  # speech.ended clears frame tracking
        await orchestrator.playback_finished(session, first_id)
        assert runtime.telemetry_events == set()
        await orchestrator.submit_text(session, "新的一轮")
        await wait_for_reply(orchestrator, session)
        assert runtime.awaiting_playback_utterance_id != first_id
    finally:
        await orchestrator.close_session(session)
        await session.close()


@pytest.mark.parametrize(
    "vad_events,matched",
    [
        ([ASREvent("vad.start"), ASREvent("vad.end")], True),
        ([], False),
        ([ASREvent("vad.end")], False),
        ([ASREvent("vad.start")], False),
        (
            [
                ASREvent("vad.start"),
                ASREvent("vad.end"),
                ASREvent("vad.start"),
                ASREvent("vad.end"),
            ],
            False,
        ),
    ],
)
async def test_asr_marks_only_bind_an_unambiguous_closed_vad_span(monkeypatch, vad_events, matched):
    from dh_app.pipeline.telemetry import recorder

    records = []
    monkeypatch.setattr(recorder, "emit", lambda op, **data: records.append((op, data)))
    session, _ = make_session()
    orchestrator = make_orchestrator(asr=FakeASR([*vad_events, ASREvent("final", "你好")]))
    await orchestrator.start_session(session)
    try:
        await orchestrator.push_audio(session, b"\x00\x00" * 320, 0)
        await wait_for_reply(orchestrator, session)
        marks = [data for op, data in records if op == "event"]
        assert any(mark["event"] == "asr_final" for mark in marks)
        assert any(mark["event"] == "input_final" and mark["value"] == "voice" for mark in marks)
        assert any(mark["event"] == "vad_end" for mark in marks) == matched
        assert not any(mark["event"] == "input_received" for mark in marks)
    finally:
        await orchestrator.close_session(session)
        await session.close()


def test_render_marks_ignore_idle_config_mismatched_pts_duplicates_and_old_generations(monkeypatch):
    from dh_app.pipeline.render_relay import RenderRelay
    from dh_app.pipeline.runtime import RenderRuntime
    from dh_app.pipeline.telemetry import EventMark, recorder

    records = []
    monkeypatch.setattr(
        recorder, "emit", lambda op, **data: records.append(data) if op == "event" else None
    )
    session, _ = make_session()
    first = session.interrupt.begin("u_first")
    runtime = RenderRuntime(speech_utterance_id=first.id, speech_generation=first.generation)
    mark = EventMark.capture(session)

    def receive(kind, pts=100, payload=b"frame"):
        RenderRelay._record_media(session, runtime, RenderFrame(kind, pts, payload), mark)

    receive(FrameType.VIDEO_KEY)  # continuous idle before any speech audio
    receive(FrameType.VIDEO_CONFIG)
    receive(FrameType.AUDIO, payload=b"")
    assert records == []
    receive(FrameType.AUDIO)
    receive(FrameType.VIDEO_DELTA, pts=99)  # unrelated frame
    assert [item["event"] for item in records] == ["render_first_audio"]
    receive(FrameType.VIDEO_DELTA)
    receive(FrameType.AUDIO)
    receive(FrameType.VIDEO_KEY)
    assert [item["event"] for item in records] == ["render_first_audio", "render_first_video"]
    session.interrupt.interrupt(reason="test")
    runtime.clear_speech_timing()
    receive(FrameType.AUDIO, pts=200)
    receive(FrameType.VIDEO_KEY, pts=200)
    assert len(records) == 2
    session.interrupt.begin("u_new")
    # Even a populated old tracker cannot write into the new generation.
    runtime.speech_utterance_id = first.id
    runtime.speech_generation = first.generation
    receive(FrameType.AUDIO, pts=300)
    assert len(records) == 2


async def test_welcome_marks_skip_llm_and_interruption_clears_temporary_state(monkeypatch):
    from dh_app.pipeline.telemetry import recorder

    records = []
    monkeypatch.setattr(recorder, "emit", lambda op, **data: records.append((op, data)))
    session, _ = make_session()
    orchestrator = make_orchestrator()
    await orchestrator.start_session(session)
    try:
        await orchestrator.welcome(session, "欢迎来到展厅。")
        await wait_for_reply(orchestrator, session)
        names = [data["event"] for op, data in records if op == "event"]
        assert "welcome_started" in names
        assert "first_segment_ready" in names
        assert "llm_request_started" not in names
        assert "llm_first_delta" not in names
        await orchestrator.interrupt(session, reason="manual")
        runtime = orchestrator._get_runtime(session)
        assert runtime.telemetry_events == set()
        assert runtime.render.speech_utterance_id is None
        before = len(records)
        orchestrator.reply_pipeline._record_once(session, runtime, "stale", "tts_first_pcm")
        assert len(records) == before
    finally:
        await orchestrator.close_session(session)
        await session.close()
