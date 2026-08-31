from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import aiofiles
import httpx
from sqlalchemy import select

from ..clients.common import endpoint
from ..config import settings
from .database import session_factory
from .models import ProcessingJob, Resource, utcnow

log = logging.getLogger(__name__)


async def submit_avatar_to_renderer(
    resource_id: str, source: Path, render_backend: str
) -> None:
    async def chunks():
        async with aiofiles.open(source, "rb") as asset:
            while chunk := await asset.read(1024 * 1024):
                yield chunk

    timeout = httpx.Timeout(
        settings.admin_avatar_processing_timeout_s,
        connect=min(10.0, settings.downstream_timeout_s),
    )
    async with httpx.AsyncClient(timeout=timeout, trust_env=False) as client:
        response = await client.post(
            endpoint(
                settings.render_endpoint_for(render_backend),
                f"/v1/avatars/{resource_id}/prepare",
            ),
            params={"extension": source.suffix.lower()},
            content=chunks(),
            headers={"Content-Type": "application/octet-stream"},
        )
        if response.is_error:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = response.text
            raise RuntimeError(
                str(detail or f"render-svc returned HTTP {response.status_code}")[-2000:]
            )


class AvatarProcessor:
    def __init__(self) -> None:
        self._queue: asyncio.Queue[str | None] = asyncio.Queue()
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
                        Resource.kind == "avatar",
                        Resource.deleted_at.is_(None),
                        Resource.processing_status == "processing",
                    )
                )
            ).all()
        for resource_id in resource_ids:
            self._queued.add(resource_id)
            self._queue.put_nowait(resource_id)
        self._task = asyncio.create_task(self._run(), name="avatar-processor")

    async def enqueue(self, resource_id: str) -> None:
        if resource_id in self._queued:
            return
        self._queued.add(resource_id)
        await self._queue.put(resource_id)

    async def close(self) -> None:
        task = self._task
        if task is None:
            return
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self._task = None
        self._queue = asyncio.Queue()
        self._queued = set()

    async def _run(self) -> None:
        while True:
            resource_id = await self._queue.get()
            try:
                if resource_id is None:
                    return
                await self._process(resource_id)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("avatar processing worker failed for %s", resource_id)
            finally:
                if resource_id is not None:
                    self._queued.discard(resource_id)
                self._queue.task_done()

    async def _process(self, resource_id: str) -> None:
        async with session_factory() as db:
            resource = await db.get(Resource, resource_id)
            job = await db.scalar(
                select(ProcessingJob)
                .where(ProcessingJob.resource_id == resource_id)
                .order_by(ProcessingJob.created_at.desc())
                .limit(1)
            )
            if resource is None or resource.deleted_at is not None or not resource.file_path:
                if job is not None:
                    job.status = "failed"
                    job.code = "RESOURCE_UNAVAILABLE"
                    job.message = "形象源文件不存在或资源已删除。"
                    job.updated_at = utcnow()
                    await db.commit()
                return
            resource.processing_status = "processing"
            resource.processing_code = None
            resource.updated_at = utcnow()
            if job is not None:
                job.status = "processing"
                job.code = None
                job.message = f"正在准备 {resource.render_backend} 形象素材。"
                job.updated_at = utcnow()
            source = Path(resource.file_path).resolve()
            await db.commit()

        try:
            await submit_avatar_to_renderer(resource_id, source, resource.render_backend)
        except asyncio.CancelledError:
            raise
        except (OSError, RuntimeError, httpx.HTTPError) as exc:
            await self._finish(
                resource_id,
                status="failed",
                code="AVATAR_PREPROCESSING_FAILED",
                message=str(exc)[-2000:] or "形象预处理失败。",
            )
            return
        await self._finish(
            resource_id,
            status="ready",
            code=None,
            message=f"{resource.render_backend} 形象预处理完成，可用于新会话。",
        )

    async def _finish(
        self,
        resource_id: str,
        *,
        status: str,
        code: str | None,
        message: str,
    ) -> None:
        async with session_factory() as db:
            resource = await db.get(Resource, resource_id)
            job = await db.scalar(
                select(ProcessingJob)
                .where(ProcessingJob.resource_id == resource_id)
                .order_by(ProcessingJob.created_at.desc())
                .limit(1)
            )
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


avatar_processor = AvatarProcessor()
