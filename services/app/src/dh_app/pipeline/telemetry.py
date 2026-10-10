"""Occurrence-time marks; persistence never sits in the media critical path."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ..admin.models import utcnow
from ..admin.service import recorder

if TYPE_CHECKING:
    from ..session import Session


@dataclass(frozen=True, slots=True)
class EventMark:
    occurred_at: datetime
    elapsed_ms: float

    @classmethod
    def capture(cls, session: Session) -> EventMark:
        return cls(utcnow(), (time.monotonic() - session.created_at) * 1000)


@dataclass(frozen=True, slots=True)
class InputTiming:
    final: EventMark
    vad_end: EventMark | None = None


def record_event(
    session: Session,
    utterance_id: str | None,
    event: str,
    *,
    value: str | None = None,
    mark: EventMark | None = None,
) -> None:
    mark = mark or EventMark.capture(session)
    recorder.emit(
        "event",
        session_id=session.id,
        utterance_id=utterance_id,
        event=event,
        value=value,
        occurred_at=mark.occurred_at,
        elapsed_ms=mark.elapsed_ms,
    )
