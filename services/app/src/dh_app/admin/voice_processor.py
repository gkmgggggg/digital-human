from __future__ import annotations

import asyncio
import logging
import uuid
from pathlib import Path

import aiofiles
import httpx
from sqlalchemy import select

from ..clients.common import endpoint
from ..config import settings
from .database import session_factory
from .models import ProcessingJob, Resource, utcnow

log = logging.getLogger(__name__)


async def submit_voice_to_tts(
    resource_id: str, source: Path, reference_text: str | None
) -> None:
    async def chunks():
        boundary = request_boundary.encode("ascii")
        prompt = (reference_text or "").encode("utf-8")
        yield (
            b"--"
            + boundary
            + b'\r\nContent-Disposition: form-data; name="promptText"\r\n\r\n'
            + prompt
            + b"\r\n--"
            + boundary
            + (
                f'\r\nContent-Disposition: form-data; name="file"; '
                f'filename="{resource_id}{source.suffix.lower()}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("ascii")
        )
        async with aiofiles.open(source, "rb") as asset:
            while chunk := await asset.read(1024 * 1024):
                yield chunk
        yield b"\r\n--" + boundary + b"--\r\n"

    request_boundary = f"dh-voice-{uuid.uuid4().hex}"
    timeout = httpx.Timeout(
        settings.admin_voice_processing_timeout_s,
        connect=min(10.0, settings.downstream_timeout_s),
    )
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        response = await client.post(
            endpoint(settings.tts_endpoint, f"/v1/voices/{resource_id}/register"),
            params={"extension": source.suffix.lower()},
            content=chunks(),
            headers={"Content-Type": f"multipart/form-data; boundary={request_boundary}"},
        )
        # The worker is at-least-once: app may restart after tts-svc persisted the voice but
        # before the local DB was marked ready. A duplicate ID therefore means this retry is done.
        if response.status_code == 409:
            return
        if response.is_error:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = response.text
            raise RuntimeError(str(detail or f"tts-svc returned HTTP {response.status_code}")[-2000:])


class VoiceProcessor:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._queued: set[str] = set()
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._queue = asyncio.Queue()
        self._queued = set()
        async with session_factory() as db:
            resource_ids = (
                await db.scalars(
                    select(Resource.id).where(
                        Resource.kind == "voice",
                        Resource.deleted_at.is_(None),
                        Resource.processing_status == "processing",
                    )
                )
            ).all()
        for resource_id in resource_ids:
            self._queued.add(resource_id)
            self._queue.put_nowait(resource_id)
        self._task = asyncio.create_task(self._run(), name="voice-processor")

    async def enqueue(self, resource_id: str) -> None:
        if resource_id in self._queued:
            return
        self._queued.add(resource_id)
        await self._queue.put(resource_id)

    async def close(self) -> None:
        if self._task is None:
            return
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)
        self._task = None
        self._queue = asyncio.Queue()
        self._queued = set()

    async def _run(self) -> None:
        while True:
            resource_id = await self._queue.get()
            try:
                await self._process(resource_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("voice processing worker failed for %s", resource_id)
            finally:
                self._queued.discard(resource_id)
                self._queue.task_done()

    async def _process(self, resource_id: str) -> None:
        async with session_factory() as db:
            resource = await db.get(Resource, resource_id)
            job = await self._latest_job(db, resource_id)
            if resource is None or resource.deleted_at is not None or not resource.file_path:
                if job is not None:
                    job.status = "failed"
                    job.code = "RESOURCE_UNAVAILABLE"
                    job.message = "音色参考音频不存在或资源已删除。"
                    job.updated_at = utcnow()
                    await db.commit()
                return
            resource.processing_status = "processing"
            resource.processing_code = None
            resource.updated_at = utcnow()
            if job is not None:
                job.status = "processing"
                job.code = None
                job.message = "正在向 TTS 服务注册音色。"
                job.updated_at = utcnow()
            source = Path(resource.file_path).resolve()
            reference_text = resource.reference_text
            await db.commit()

        try:
            await submit_voice_to_tts(resource_id, source, reference_text)
        except asyncio.CancelledError:
            raise
        except (OSError, RuntimeError, httpx.HTTPError) as exc:
            await self._finish(
                resource_id,
                status="failed",
                code="VOICE_REGISTRATION_FAILED",
                message=str(exc)[-2000:] or "音色注册失败。",
            )
            return
        await self._finish(
            resource_id,
            status="ready",
            code=None,
            message="音色注册完成，可用于新会话。",
        )

    @staticmethod
    async def _latest_job(db, resource_id: str) -> ProcessingJob | None:
        return await db.scalar(
            select(ProcessingJob)
            .where(ProcessingJob.resource_id == resource_id)
            .order_by(ProcessingJob.created_at.desc())
            .limit(1)
        )

    async def _finish(
        self, resource_id: str, *, status: str, code: str | None, message: str
    ) -> None:
        async with session_factory() as db:
            resource = await db.get(Resource, resource_id)
            job = await self._latest_job(db, resource_id)
            if resource is not None and resource.deleted_at is None:
                resource.processing_status = status
                resource.processing_code = code
                resource.updated_at = utcnow()
            if job is not None:
                job.status = status
                job.code = code
                job.message = message
                job.updated_at = utcnow()
            await db.commit()


voice_processor = VoiceProcessor()
