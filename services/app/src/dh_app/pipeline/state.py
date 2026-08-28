"""Session state transitions and their control-channel notification."""
from __future__ import annotations

from ..models.messages import StateChanged
from ..session import Session
from .fsm import State


async def set_session_state(session: Session, target: State, *, reason: str) -> None:
    if session.fsm.state is target:
        return
    if session.fsm.can(target):
        session.fsm.to(target, reason=reason)
    else:
        session.fsm.force(target, reason=reason)
    pending = session.take_pending_state()
    if pending is not None:
        await session.send(StateChanged(value=pending))
