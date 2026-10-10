"""One monotonic clock domain per session; never infer timings from old UTC records."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC

from .models import ConversationEvent, ConversationRecord, ConversationTurn

STAGES = (
    ("asr_final", "vad_end", "asr_final"),
    ("llm_first_delta", "llm_request_started", "llm_first_delta"),
    ("first_segment_ready", "llm_first_delta", "first_segment_ready"),
    ("tts_request_started", "first_segment_ready", "tts_request_started"),
    ("tts_first_pcm", "tts_request_started", "tts_first_pcm"),
    ("render_first_audio", "tts_first_pcm", "render_first_audio"),
    ("render_first_video", "tts_first_pcm", "render_first_video"),
)


def timed(event: ConversationEvent | None) -> bool:
    return (
        event is not None
        and event.elapsed_ms is not None
        and math.isfinite(event.elapsed_ms)
        and event.elapsed_ms >= 0
    )


def difference(start: ConversationEvent | None, end: ConversationEvent | None) -> int | None:
    if not timed(start) or not timed(end):
        return None
    assert start is not None and end is not None
    assert start.elapsed_ms is not None and end.elapsed_ms is not None
    value = end.elapsed_ms - start.elapsed_ms
    return round(value) if value >= 0 else None


def first_events(events: Iterable[ConversationEvent]) -> dict[str, ConversationEvent]:
    result: dict[str, ConversationEvent] = {}
    for event in events:
        previous = result.get(event.event)
        if previous is None or (
            timed(event) and (not timed(previous) or event.elapsed_ms < previous.elapsed_ms)
        ):
            result[event.event] = event
    return result


def build_rounds(
    session: ConversationRecord, turns: list[ConversationTurn], events: list[ConversationEvent]
) -> list[dict]:
    texts: dict[str, list[ConversationTurn]] = defaultdict(list)
    marks: dict[str, list[ConversationEvent]] = defaultdict(list)
    for turn in turns:
        if turn.utterance_id:
            texts[turn.utterance_id].append(turn)
    for event in events:
        if event.utterance_id:
            marks[event.utterance_id].append(event)
    ids = texts.keys() | marks.keys()

    def order(uid: str) -> tuple[int, float]:
        elapsed = [item.elapsed_ms for item in marks[uid] if timed(item)]
        if elapsed:
            return (1, min(elapsed))
        dates = [item.created_at for item in texts[uid]]
        dates.extend(item.occurred_at for item in marks[uid])
        return (0, min(date.replace(tzinfo=UTC).timestamp() for date in dates))

    ordered = sorted(ids, key=lambda uid: (order(uid), uid))
    result = []
    for uid in ordered:
        points = first_events(marks[uid])
        final = points.get("input_final")
        source = final.value if final else None
        source = source if source in {"voice", "text", "welcome"} else "unknown"
        baseline_name = {
            "voice": "vad_end",
            "text": "input_received",
            "welcome": "welcome_started",
        }.get(source)
        baseline = points.get(baseline_name) if baseline_name else None
        if "error" in points:
            status = "error"
        elif "interrupted" in points or any(turn.interrupted for turn in texts[uid]):
            status = "interrupted"
        elif (
            "playback_finished" in points
            or "reply_empty" in points
            or any(turn.role == "assistant" for turn in texts[uid])
        ):
            status = "completed"
        elif session.state in {"ended", "abandoned"} or uid != ordered[-1]:
            status = "ended"
        else:
            status = "in_progress"
        metrics = []
        for stage, start_name, end_name in STAGES:
            not_applicable = (stage == "asr_final" and source in {"text", "welcome"}) or (
                stage in {"llm_first_delta", "first_segment_ready"} and source == "welcome"
            )
            duration = difference(points.get(start_name), points.get(end_name))
            cumulative = difference(baseline, points.get(end_name))
            if not_applicable:
                state, duration, cumulative = "not_applicable", None, None
            elif duration is not None:
                state = "measured"
            elif (
                status == "in_progress"
                and timed(final)
                and stage != "asr_final"
                and end_name not in points
            ):
                state = "pending"
            else:
                state = "not_collected"
            metrics.append(
                {
                    "stage": stage,
                    "durationMs": duration,
                    "cumulativeMs": cumulative,
                    "state": state,
                }
            )
        result.append(
            {
                "utteranceId": uid,
                "inputType": source,
                "turnIds": [turn.id for turn in texts[uid]],
                "status": status,
                "baseline": {
                    "event": baseline_name,
                    "occurredAt": baseline.occurred_at.replace(tzinfo=UTC).isoformat(),
                }
                if timed(baseline)
                else None,
                "metrics": metrics,
            }
        )
    return result
