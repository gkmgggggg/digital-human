import pytest

from dh_app.pipeline.fsm import IllegalTransition, SessionFSM, State


def test_starts_idle():
    assert SessionFSM().state is State.IDLE


def test_happy_path():
    fsm = SessionFSM()
    for s in (State.LISTENING, State.THINKING, State.SPEAKING, State.IDLE):
        fsm.to(s)
    assert fsm.state is State.IDLE


def test_barge_in_speaking_to_listening():
    fsm = SessionFSM()
    fsm.to(State.LISTENING); fsm.to(State.THINKING); fsm.to(State.SPEAKING)
    fsm.to(State.LISTENING, reason="barge-in")
    assert fsm.state is State.LISTENING


def test_idle_cannot_jump_to_speaking():
    """任何发声都必须经过 THINKING，直接跳说明流水线被绕过。"""
    with pytest.raises(IllegalTransition):
        SessionFSM().to(State.SPEAKING)


def test_thinking_can_fallback_to_idle():
    """LLM 超时兜底路径。"""
    fsm = SessionFSM()
    fsm.to(State.LISTENING); fsm.to(State.THINKING)
    fsm.to(State.IDLE, reason="llm timeout")
    assert fsm.state is State.IDLE


def test_same_state_is_noop():
    seen = []
    fsm = SessionFSM(on_change=lambda a, b: seen.append((a, b)))
    fsm.to(State.LISTENING)
    fsm.to(State.LISTENING)
    assert len(seen) == 1


def test_callback_receives_prev_and_next():
    seen = []
    fsm = SessionFSM(on_change=lambda a, b: seen.append((a, b)))
    fsm.to(State.LISTENING)
    assert seen == [(State.IDLE, State.LISTENING)]


def test_force_bypasses_validation():
    fsm = SessionFSM()
    fsm.force(State.SPEAKING, reason="recovery")
    assert fsm.state is State.SPEAKING


def test_can():
    fsm = SessionFSM()
    assert fsm.can(State.LISTENING)
    assert not fsm.can(State.THINKING)
