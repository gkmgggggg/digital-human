from __future__ import annotations

import asyncio
import math
import os
import sqlite3
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select

from dh_app.admin.database import prepare_database, session_factory
from dh_app.admin.latency import build_rounds, difference
from dh_app.admin.models import Base, ConversationEvent, ConversationRecord, ConversationTurn
from dh_app.admin.service import AdminRecorder
from dh_app.pipeline import telemetry

NOW = datetime(2026, 10, 10, tzinfo=UTC)


def event(name, ms, *, uid="u1", value=None, id=1):
    return ConversationEvent(
        id=id,
        session_id="s_timing",
        utterance_id=uid,
        event=name,
        value=value,
        elapsed_ms=ms,
        occurred_at=NOW + timedelta(milliseconds=ms if ms is not None and math.isfinite(ms) else 0),
    )


def rounds(events, *, state="ended", turns=None):
    return build_rounds(ConversationRecord(id="s_timing", state=state), turns or [], events)


def metrics(round_):
    return {item["stage"]: item for item in round_["metrics"]}


def test_voice_stage_durations_and_cumulative_are_independent():
    events = [
        event("vad_end", 100),
        event("asr_final", 140),
        event("input_final", 145, value="voice"),
        event("llm_request_started", 150),
        event("llm_first_delta", 200),
        event("first_segment_ready", 240),
        event("tts_request_started", 260),
        event("tts_first_pcm", 330),
        event("render_first_audio", 380),
        event("render_first_video", 390),
        event("playback_finished", 500),
    ]
    # UTC jumps and insertion order must not enter duration calculation.
    for item in events[3:]:
        item.occurred_at -= timedelta(hours=1)
    result = rounds(list(reversed(events)))[0]
    assert result["baseline"]["event"] == "vad_end"
    assert result["status"] == "completed"
    actual = metrics(result)
    for stage, duration, cumulative in [
        ("asr_final", 40, 40),
        ("llm_first_delta", 50, 100),
        ("first_segment_ready", 40, 140),
        ("tts_request_started", 20, 160),
        ("tts_first_pcm", 70, 230),
        ("render_first_audio", 50, 280),
        ("render_first_video", 60, 290),
    ]:
        assert actual[stage] == {
            "stage": stage,
            "durationMs": duration,
            "cumulativeMs": cumulative,
            "state": "measured",
        }


@pytest.mark.parametrize(
    "source,baseline", [("text", "input_received"), ("welcome", "welcome_started")]
)
def test_skipped_stages_and_first_segment_queue_for_welcome(source, baseline):
    result = rounds(
        [
            event(baseline, 100),
            event("input_final", 110, value=source),
            event("first_segment_ready", 120),
            event("tts_request_started", 125),
        ]
    )[0]
    actual = metrics(result)
    assert actual["asr_final"]["state"] == "not_applicable"
    if source == "welcome":
        assert actual["llm_first_delta"]["state"] == "not_applicable"
        assert actual["first_segment_ready"]["state"] == "not_applicable"
    assert actual["tts_request_started"]["durationMs"] == 5
    assert actual["tts_request_started"]["cumulativeMs"] == 25


def test_missing_vad_keeps_stage_duration_without_inventing_cumulative():
    actual = metrics(
        rounds(
            [
                event("input_final", 100, value="voice"),
                event("asr_final", 90),
                event("llm_request_started", 120),
                event("llm_first_delta", 150),
            ],
            state="thinking",
        )[0]
    )
    assert actual["asr_final"]["state"] == "not_collected"
    assert actual["llm_first_delta"]["durationMs"] == 30
    assert actual["llm_first_delta"]["cumulativeMs"] is None
    assert actual["render_first_video"]["state"] == "pending"


def test_legacy_and_invalid_order_never_use_wall_time():
    result = rounds([event("input_final", None), event("tts_first_pcm", None)])[0]
    assert result["inputType"] == "unknown"
    assert result["baseline"] is None
    assert all(item["state"] == "not_collected" for item in result["metrics"])
    for bad in [None, float("nan"), float("inf"), -1]:
        assert difference(event("start", bad), event("end", 100)) is None
    assert difference(event("start", 100), event("end", 99)) is None
    assert difference(event("start", 100), event("end", 100)) == 0


def test_duplicate_and_multi_round_marks_are_isolated_and_monotonically_ordered():
    user = ConversationTurn(
        id=17,
        session_id="s_timing",
        utterance_id="u1",
        role="user",
        text="hello",
        interrupted=False,
        created_at=NOW,
    )
    events = [
        event("input_final", 100, value="text"),
        event("input_received", 90),
        event("llm_request_started", 120),
        event("llm_first_delta", 180, id=4),
        event("llm_first_delta", 160, id=3),
        event("interrupted", 200),
        event("input_final", 300, uid="u2", value="text"),
    ]
    events[-1].occurred_at -= timedelta(days=1)
    result = rounds(events, state="thinking", turns=[user])
    assert [item["utteranceId"] for item in result] == ["u1", "u2"]
    assert result[0]["turnIds"] == [17]
    assert result[0]["status"] == "interrupted"
    assert metrics(result[0])["llm_first_delta"]["durationMs"] == 40
    assert result[1]["status"] == "in_progress"
    assert metrics(result[0])["render_first_video"]["state"] == "not_collected"


@pytest.mark.parametrize("name,status", [("error", "error"), ("reply_empty", "completed")])
def test_terminal_round_does_not_keep_waiting(name, status):
    result = rounds([event("input_final", 100, value="text"), event(name, 110)], state="listening")[
        0
    ]
    assert result["status"] == status
    assert metrics(result)["llm_first_delta"]["state"] == "not_collected"


async def test_recorder_persists_occurrence_before_delayed_database_write(monkeypatch):
    await prepare_database()
    sink = AdminRecorder()
    await sink._apply("session.created", {"session_id": "s_occurrence"})
    monkeypatch.setattr(telemetry, "recorder", sink)
    monkeypatch.setattr(telemetry, "time", SimpleNamespace(monotonic=lambda: 10.125))
    monkeypatch.setattr(telemetry, "utcnow", lambda: NOW)
    session = SimpleNamespace(id="s_occurrence", created_at=10)
    telemetry.record_event(session, "u_occurrence", "input_final", value="text")
    monkeypatch.setattr(telemetry, "utcnow", lambda: NOW + timedelta(hours=1))
    operation, payload = sink._queue.get_nowait()
    await sink._apply(operation, payload)
    async with session_factory() as db:
        saved = await db.scalar(
            select(ConversationEvent).where(ConversationEvent.session_id == "s_occurrence")
        )
        assert saved.elapsed_ms == 125
        assert saved.occurred_at.replace(tzinfo=UTC) == NOW


async def test_recorder_overflow_and_write_failure_do_not_block_pipeline(monkeypatch, caplog):
    sink = AdminRecorder()
    sink._queue = asyncio.Queue(maxsize=1)
    monkeypatch.setattr(telemetry, "recorder", sink)
    session = SimpleNamespace(id="s_full", created_at=0)
    telemetry.record_event(session, "u1", "input_final")
    telemetry.record_event(session, "u1", "llm_first_delta")
    assert sink._queue.qsize() == 1
    assert "dropping event" in caplog.text
    applied = []

    async def apply(operation, payload):
        applied.append(operation)
        if operation == "event":
            raise RuntimeError("database unavailable")

    monkeypatch.setattr(sink, "_apply", apply)
    sink.start()
    await sink.flush()
    sink.emit("after.failure")
    await sink.flush()
    await sink.close()
    assert applied == ["event", "after.failure"]


async def test_migration_preserves_old_rows_and_round_trips(tmp_path):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from dh_app.api.admin import overview

    database = tmp_path / "legacy.sqlite3"
    engine = create_engine(f"sqlite:///{database}")
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            ConversationRecord.__table__.insert().values(id="s_legacy", state="ended")
        )
        connection.execute(
            ConversationEvent.__table__.insert().values(
                session_id="s_legacy",
                event="input_final",
                value="kept",
                occurred_at=NOW,
            )
        )
        connection.execute(
            ConversationTurn.__table__.insert().values(
                session_id="s_legacy",
                role="user",
                text="历史文本",
                created_at=NOW,
            )
        )
    engine.dispose()
    with sqlite3.connect(database) as db:
        db.execute("ALTER TABLE admin_conversation_events DROP COLUMN elapsed_ms")
    env = {**os.environ, "DH_ADMIN_DATABASE_URL": f"sqlite+aiosqlite:///{database}"}

    def migrate(*args):
        subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            env=env,
            cwd=Path(__file__).parents[1],
            check=True,
            capture_output=True,
        )

    # Match an existing installation at the revision preceding event timing.
    migrate("stamp", "0002_render_backends")
    migrate("upgrade", "head")
    with sqlite3.connect(database) as db:
        assert db.execute("SELECT value, elapsed_ms FROM admin_conversation_events").fetchone() == (
            "kept",
            None,
        )
        assert db.execute("SELECT text FROM admin_conversation_turns").fetchone() == ("历史文本",)
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0003_event_timing",
        )
    async_engine = create_async_engine(env["DH_ADMIN_DATABASE_URL"])
    try:
        async with async_sessionmaker(async_engine)() as db:
            # The overview selects the new field even when historical samples
            # have no timing. It must load successfully after the upgrade.
            result = await overview(_principal=None, db=db)
            assert result["latency"] == []
    finally:
        await async_engine.dispose()
    migrate("downgrade", "0002_render_backends")
    migrate("upgrade", "head")


async def test_overview_uses_monotonic_marks_and_counts_each_utterance_once():
    from dh_app.admin.models import utcnow
    from dh_app.api.admin import _latency_summary

    await prepare_database()
    since = utcnow() + timedelta(days=3650)
    async with session_factory() as db:
        for sid in ["s_summary_1", "s_summary_2", "s_summary_legacy"]:
            db.add(ConversationRecord(id=sid, state="ended"))
        await db.flush()
        for sid, samples in [
            (
                "s_summary_1",
                [("input_final", 10), ("llm_first_delta", 30), ("llm_first_delta", 20)],
            ),
            ("s_summary_2", [("input_final", 10), ("llm_first_delta", 30)]),
            ("s_summary_legacy", [("input_final", None), ("llm_first_delta", None)]),
        ]:
            for index, (name, elapsed) in enumerate(samples):
                db.add(
                    ConversationEvent(
                        session_id=sid,
                        utterance_id="same_id",
                        event=name,
                        elapsed_ms=elapsed,
                        occurred_at=since + timedelta(seconds=index + 1),
                    )
                )
        await db.commit()
        assert await _latency_summary(db, since) == [
            {"stage": "llm_first_delta", "p50Ms": 20, "p95Ms": 20, "samples": 2},
        ]
