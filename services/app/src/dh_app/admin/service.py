from __future__ import annotations

import asyncio
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from sqlalchemy import delete, select, update

from ..config import settings
from .database import session_factory
from .models import (
    AdminSession,
    AuditLog,
    ConversationEvent,
    ConversationRecord,
    ConversationTurn,
    DefaultBinding,
    PersonaVersion,
    ProcessingJob,
    Resource,
    utcnow,
)

log = logging.getLogger(__name__)
LEGACY_DEFAULTS = {"avatar": "default", "voice": "voice_default", "knowledge": "kb_default"}


@dataclass(frozen=True)
class SessionProfile:
    avatar_id: str
    render_backend: str
    voice_id: str
    kb_id: str
    persona_version: int | None
    system_prompt: str
    welcome_message: str


async def seed_admin_data() -> None:
    async with session_factory() as db:
        for kind, resource_id in LEGACY_DEFAULTS.items():
            if await db.get(Resource, resource_id) is None:
                db.add(
                    Resource(
                        id=resource_id,
                        kind=kind,
                        name={
                            "avatar": "默认形象",
                            "voice": "默认音色",
                            "knowledge": "默认知识库",
                        }[kind],
                        external=True,
                        processing_status="ready",
                        authorized=True,
                    )
                )
            if await db.get(DefaultBinding, kind) is None:
                db.add(DefaultBinding(kind=kind, resource_id=resource_id))
        persona = await db.scalar(select(PersonaVersion).limit(1))
        if persona is None:
            db.add(
                PersonaVersion(
                    id=f"pv_{uuid.uuid4().hex[:12]}",
                    version=1,
                    name="默认人设",
                    system_prompt=settings.system_prompt,
                    published=True,
                    published_at=utcnow(),
                )
            )
        await db.commit()


async def resolve_session_profile(
    avatar_id: str | None,
    voice_id: str | None,
    kb_id: str | None,
) -> SessionProfile:
    async with session_factory() as db:
        bindings = {
            row.kind: row.resource_id for row in (await db.scalars(select(DefaultBinding))).all()
        }
        resolved_avatar_id = avatar_id or bindings.get("avatar", LEGACY_DEFAULTS["avatar"])
        avatar = await db.get(Resource, resolved_avatar_id)
        persona = await db.scalar(
            select(PersonaVersion)
            .where(PersonaVersion.published.is_(True))
            .order_by(PersonaVersion.version.desc())
            .limit(1)
        )
    return SessionProfile(
        avatar_id=resolved_avatar_id,
        render_backend=avatar.render_backend if avatar is not None else "musetalk",
        voice_id=voice_id or bindings.get("voice", LEGACY_DEFAULTS["voice"]),
        kb_id=kb_id or bindings.get("knowledge", LEGACY_DEFAULTS["knowledge"]),
        persona_version=persona.version if persona else None,
        system_prompt=persona.system_prompt if persona else settings.system_prompt,
        welcome_message=persona.welcome_message if persona else "",
    )


class AdminRecorder:
    """Non-blocking persistence sink for the realtime pipeline."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue(maxsize=2048)
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name="admin-recorder")

    async def close(self) -> None:
        if self._task is None:
            return
        await self._queue.put(None)
        await self._task
        self._task = None
        # TestClient and reload servers may start the app on a new event loop.
        self._queue = asyncio.Queue(maxsize=2048)

    def emit(self, operation: str, **payload) -> None:
        if operation == "event":
            payload.setdefault("occurred_at", utcnow())
        try:
            self._queue.put_nowait((operation, payload))
        except asyncio.QueueFull:
            log.warning("admin recorder queue full; dropping %s", operation)

    async def flush(self) -> None:
        await self._queue.join()

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                if item is None:
                    return
                operation, payload = item
                await self._apply(operation, payload)
            except Exception:
                log.exception("admin recorder operation failed")
            finally:
                self._queue.task_done()

    async def _apply(self, operation: str, payload: dict) -> None:
        async with session_factory() as db:
            if operation == "session.created":
                db.add(ConversationRecord(id=payload["session_id"]))
            elif operation == "session.profile":
                await db.execute(
                    update(ConversationRecord)
                    .where(ConversationRecord.id == payload["session_id"])
                    .values(
                        avatar_id=payload["avatar_id"],
                        render_backend=payload["render_backend"],
                        voice_id=payload["voice_id"],
                        kb_id=payload["kb_id"],
                        persona_version=payload["persona_version"],
                    )
                )
            elif operation == "session.state":
                await db.execute(
                    update(ConversationRecord)
                    .where(ConversationRecord.id == payload["session_id"])
                    .values(state=payload["state"])
                )
            elif operation == "session.ended":
                await db.execute(
                    update(ConversationRecord)
                    .where(ConversationRecord.id == payload["session_id"])
                    .values(
                        state="ended",
                        ended_at=utcnow(),
                        end_reason=payload.get("reason", "closed"),
                    )
                )
            elif operation == "turn":
                db.add(ConversationTurn(**payload))
            elif operation == "event":
                db.add(ConversationEvent(**payload))
                if payload["event"] == "error":
                    await db.execute(
                        update(ConversationRecord)
                        .where(ConversationRecord.id == payload["session_id"])
                        .values(error_count=ConversationRecord.error_count + 1)
                    )
            await db.commit()


recorder = AdminRecorder()


async def mark_abandoned_and_cleanup() -> None:
    now = utcnow()
    session_cutoff = now - timedelta(days=settings.admin_session_retention_days)
    audit_cutoff = now - timedelta(days=settings.admin_audit_retention_days)
    expired_files: list[str] = []
    async with session_factory() as db:
        await db.execute(
            update(ConversationRecord)
            .where(ConversationRecord.ended_at.is_(None))
            .values(state="abandoned", ended_at=now, end_reason="app.restart")
        )
        old_sessions = select(ConversationRecord.id).where(
            ConversationRecord.started_at < session_cutoff
        )
        await db.execute(
            delete(ConversationEvent).where(ConversationEvent.session_id.in_(old_sessions))
        )
        await db.execute(
            delete(ConversationTurn).where(ConversationTurn.session_id.in_(old_sessions))
        )
        await db.execute(
            delete(ConversationRecord).where(ConversationRecord.started_at < session_cutoff)
        )
        await db.execute(delete(AuditLog).where(AuditLog.created_at < audit_cutoff))
        await db.execute(delete(AdminSession).where(AdminSession.expires_at < now))
        expired_resources = (
            await db.scalars(
                select(Resource).where(
                    Resource.deleted_at.is_not(None),
                    Resource.deleted_at < session_cutoff,
                )
            )
        ).all()
        expired_ids = [resource.id for resource in expired_resources]
        expired_files = [resource.file_path for resource in expired_resources if resource.file_path]
        if expired_ids:
            await db.execute(
                delete(ProcessingJob).where(ProcessingJob.resource_id.in_(expired_ids))
            )
            await db.execute(delete(Resource).where(Resource.id.in_(expired_ids)))
        await db.commit()
    root = Path(settings.admin_asset_dir).resolve()
    for raw_path in expired_files:
        path = Path(raw_path).resolve()
        if root in path.parents:
            await asyncio.to_thread(path.unlink, missing_ok=True)


async def cleanup_loop() -> None:
    while True:
        await asyncio.sleep(3600)
        await mark_abandoned_and_cleanup()


async def create_blocked_job(resource_id: str, kind: str) -> None:
    async with session_factory() as db:
        db.add(
            ProcessingJob(
                id=f"job_{uuid.uuid4().hex[:12]}",
                resource_id=resource_id,
                kind=kind,
                status="blocked",
                code="PROCESSOR_NOT_CONFIGURED",
                message="处理器尚未接入，资源已安全保存但不能发布到推理链路。",
            )
        )
        await db.commit()
