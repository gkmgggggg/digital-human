import asyncio
import json

from dh_app.clients import ASREvent, RenderFrame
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

    async def stream(self, audio, **kwargs):
        async for _ in audio:
            pass
        yield RenderFrame(FrameType.VIDEO_CONFIG, 0, b"cfg")
        yield RenderFrame(FrameType.VIDEO_KEY, 0, b"idr")

    async def abort(self, session_id, utterance_id):
        self.aborted.append((session_id, utterance_id))

    async def close(self):
        pass


def make_session():
    control = FakeControl()
    session = Session(id="s_test", control=control)  # type: ignore[arg-type]
    session.fsm.to(State.LISTENING)
    session.take_pending_state()
    session.media = FakeMedia()  # type: ignore[assignment]
    return session, control


def make_orchestrator(*, asr=None, llm=None):
    return PipelineOrchestrator(
        asr or FakeASR(),
        llm or FakeLLM(),
        FakeTTS(),
        FakeRender(),
        config=Settings(max_reply_chars=120),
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
    await orchestrator.submit_text(session, "介绍一下你自己")
    await wait_for_reply(orchestrator, session)

    types = [message["type"] for message in control.messages]
    assert types == ["state", "llm.delta", "state", "speak.start", "speak.stop", "state"]
    assert session.fsm.state is State.LISTENING
    speak_start = next(message for message in control.messages if message["type"] == "speak.start")
    assert speak_start["mediaGeneration"] == 1
    assert [(turn.role, turn.text) for turn in session.history] == [
        ("user", "介绍一下你自己"),
        ("assistant", "你好，很高兴见到你。"),
    ]
    media = session.media
    assert any(frame[0] is FrameType.AUDIO for frame in media.frames)  # type: ignore[union-attr]
    assert any(frame[0] is FrameType.VIDEO_KEY for frame in media.frames)  # type: ignore[union-attr]


async def test_pcm_reaches_asr_and_final_starts_reply():
    events = [ASREvent("partial", "你"), ASREvent("final", "你好")]
    orchestrator = make_orchestrator(asr=FakeASR(events))
    session, control = make_session()
    await orchestrator.start_audio(session)
    await orchestrator.push_audio(session, b"\x00\x00" * 320, 0)
    await wait_for_reply(orchestrator, session)

    assert "asr.partial" in [message["type"] for message in control.messages]
    assert "asr.final" in [message["type"] for message in control.messages]
    assert session.history[0].text == "你好"


async def test_interrupt_cancels_reply_and_aborts_downstream():
    llm = SlowLLM()
    orchestrator = make_orchestrator(llm=llm)
    session, _ = make_session()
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
