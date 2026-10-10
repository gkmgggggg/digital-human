from __future__ import annotations

# FastAPI dependency markers are intentionally evaluated in parameter defaults.
# ruff: noqa: B008
import asyncio
import hashlib
import mimetypes
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal

import aiofiles
import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..admin.auth import (
    COOKIE_NAME,
    AdminPrincipal,
    auth_configured,
    check_rate_limit,
    clear_failed_attempts,
    create_session,
    delete_session,
    register_failed_attempt,
    require_admin,
    require_csrf,
    verify_password,
)
from ..admin.avatar_processor import avatar_processor
from ..admin.builtin_assets import (
    BUILTIN_PREVIEW_MIME,
    BuiltinPreviewError,
    fetch_builtin_preview,
)
from ..admin.database import get_db
from ..admin.latency import build_rounds, difference, first_events
from ..admin.models import (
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
from ..admin.service import create_blocked_job
from ..admin.voice_processor import voice_processor
from ..config import settings
from ..session import registry

router = APIRouter(prefix="/api/admin", tags=["admin"])
ResourceKind = Literal["avatar", "voice", "knowledge"]
RenderBackend = Literal["musetalk", "flashhead"]
ALLOWED_UPLOADS = {
    "avatar": {".mp4", ".webm", ".mov", ".png", ".jpg", ".jpeg"},
    "voice": {".wav", ".flac", ".mp3", ".m4a"},
    "document": {".pdf", ".docx", ".txt", ".md"},
}
ALLOWED_MIME_PREFIXES = {
    "avatar": ("image/", "video/", "application/octet-stream"),
    "voice": ("audio/", "application/octet-stream"),
    "document": (
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "text/plain",
        "text/markdown",
        "application/octet-stream",
    ),
}
_services_cache: tuple[float, dict] | None = None


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=512)


class ResourcePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    enabled: bool | None = None


class KnowledgeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)


class DefaultsUpdate(BaseModel):
    avatarId: str
    voiceId: str
    kbId: str


class PersonaCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    systemPrompt: str = Field(min_length=1, max_length=12000)
    welcomeMessage: str = Field(default="", max_length=500)


class PersonaPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    systemPrompt: str | None = Field(default=None, min_length=1, max_length=12000)
    welcomeMessage: str | None = Field(default=None, max_length=500)


def _iso(value):
    return value.isoformat() if value else None


def _preview(row: Resource) -> tuple[str | None, str | None]:
    """预览地址与其 MIME 大类。

    上传的资源直接回放本地原文件；内置资源自己不持有文件，素材归推理服务所有，
    只能在取回时才知道确切格式，所以这里先给出大类，由前端据此选择播放控件。
    """
    if row.file_path:
        return f"/api/admin/assets/{row.id}/content", row.mime_type
    if row.external and row.processing_status == "ready" and row.kind in BUILTIN_PREVIEW_MIME:
        return f"/api/admin/assets/{row.id}/content", f"{BUILTIN_PREVIEW_MIME[row.kind]}*"
    return None, None


def _resource(row: Resource) -> dict:
    preview_url, preview_mime = _preview(row)
    return {
        "id": row.id,
        "kind": row.kind,
        "parentId": row.parent_id,
        "name": row.name,
        "description": row.description,
        "enabled": row.enabled,
        "external": row.external,
        "processingStatus": row.processing_status,
        "processingCode": row.processing_code,
        "version": row.version,
        "fileName": row.file_name,
        "mimeType": row.mime_type,
        "fileSize": row.file_size,
        "checksum": row.checksum,
        "referenceText": row.reference_text,
        "authorized": row.authorized,
        "renderBackend": row.render_backend if row.kind == "avatar" else None,
        "previewUrl": preview_url,
        "previewMimeType": preview_mime,
        "createdAt": _iso(row.created_at),
        "updatedAt": _iso(row.updated_at),
    }


async def _audit(
    db: AsyncSession,
    principal: AdminPrincipal,
    request: Request,
    action: str,
    object_type: str,
    object_id: str | None,
) -> None:
    db.add(
        AuditLog(
            username=principal.username,
            action=action,
            object_type=object_type,
            object_id=object_id,
            request_id=request.state.request_id,
        )
    )


@router.post("/auth/login")
async def login(body: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    if not auth_configured():
        raise HTTPException(status_code=503, detail="管理后台鉴权尚未配置")
    key = check_rate_limit(request, body.username)
    valid_user = body.username == settings.admin_username
    if not valid_user or not verify_password(body.password):
        register_failed_attempt(key)
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    clear_failed_attempts(key)
    token, session = await create_session(db, body.username)
    response = JSONResponse(
        {
            "username": session.username,
            "csrfToken": session.csrf_token,
            "expiresAt": _iso(session.expires_at),
        }
    )
    response.set_cookie(
        COOKIE_NAME,
        token,
        httponly=True,
        secure=settings.admin_cookie_secure,
        samesite="strict",
        max_age=settings.admin_session_ttl_hours * 3600,
        path="/",
    )
    return response


@router.get("/auth/session")
async def auth_session(principal: AdminPrincipal = Depends(require_admin)):
    return {"username": principal.username, "csrfToken": principal.csrf_token}


@router.post("/auth/logout")
async def logout(
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    await delete_session(db, principal.session_id)
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME, path="/")
    return response


async def _probe(name: str, url: str) -> dict:
    started = asyncio.get_running_loop().time()
    try:
        async with httpx.AsyncClient(
            timeout=settings.admin_health_timeout_s, trust_env=False
        ) as client:
            response = await client.get(url)
        return {
            "name": name,
            "status": "healthy" if response.is_success else "degraded",
            "latencyMs": round((asyncio.get_running_loop().time() - started) * 1000),
            "detail": None if response.is_success else f"HTTP {response.status_code}",
        }
    except Exception as exc:  # noqa: BLE001 - health aggregation must be partial
        return {
            "name": name,
            "status": "offline",
            "latencyMs": round((asyncio.get_running_loop().time() - started) * 1000),
            "detail": type(exc).__name__,
        }


# 渲染探针名 → 形象记录里的 render_backend 取值
_RENDER_PROBE_BACKENDS = {
    "Render · MuseTalk": "musetalk",
    "Render · FlashHead": "flashhead",
}


async def _ready_avatar_counts(db: AsyncSession) -> dict[str, int]:
    """按渲染后端统计可被选中的形象数。

    两个渲染后端互斥，同一时刻只有一个在跑。未运行的那个探测为 offline 是正常状态，
    真正要让运维看见的是影响面：有多少个已启用且就绪的形象绑定在这个后端上——
    它们一旦被会话选中，就会连到没有监听的端口。
    """
    rows = await db.execute(
        select(Resource.render_backend, func.count())
        .where(
            Resource.kind == "avatar",
            Resource.enabled.is_(True),
            Resource.processing_status == "ready",
        )
        .group_by(Resource.render_backend)
    )
    return {backend: count for backend, count in rows.all()}


def _annotate_render_probes(probes: list[dict], counts: dict[str, int]) -> None:
    for item in probes:
        backend = _RENDER_PROBE_BACKENDS.get(item["name"])
        if backend is None or item["status"] == "healthy":
            continue
        used = counts.get(backend, 0)
        suffix = (
            f"{used} 个已就绪形象绑定该后端，选中后无法建流"
            if used
            else "当前没有形象绑定该后端"
        )
        item["detail"] = f"{item['detail']} · {suffix}" if item["detail"] else suffix


@router.get("/services")
async def services(
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    global _services_cache
    now = asyncio.get_running_loop().time()
    if _services_cache is not None and _services_cache[0] > now:
        return _services_cache[1]
    probes = await asyncio.gather(
        _probe("ASR", f"{settings.asr_endpoint.rstrip('/')}/health"),
        _probe("LLM", f"{settings.llm_endpoint.rstrip('/')}/models"),
        _probe("TTS", f"{settings.tts_endpoint.rstrip('/')}/health"),
        _probe("Render · MuseTalk", f"{settings.render_endpoint.rstrip('/')}/health"),
        _probe(
            "Render · FlashHead",
            f"{settings.flashhead_render_endpoint.rstrip('/')}/health",
        ),
        _probe("RAG", f"{settings.rag_endpoint.rstrip('/')}/health"),
    )
    probes = list(probes)
    _annotate_render_probes(probes, await _ready_avatar_counts(db))
    result = {
        "items": [{"name": "App", "status": "healthy", "latencyMs": 0, "detail": None}, *probes]
    }
    _services_cache = (now + settings.admin_health_cache_seconds, result)
    return result


@router.get("/overview")
async def overview(
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    since = utcnow() - timedelta(hours=24)
    conversations = await db.scalar(
        select(func.count())
        .select_from(ConversationRecord)
        .where(ConversationRecord.started_at >= since)
    )
    errors = await db.scalar(
        select(func.coalesce(func.sum(ConversationRecord.error_count), 0)).where(
            ConversationRecord.started_at >= since
        )
    )
    blocked = await db.scalar(
        select(func.count()).select_from(ProcessingJob).where(ProcessingJob.status == "blocked")
    )
    rows = await db.execute(
        select(Resource.kind, func.count())
        .where(Resource.deleted_at.is_(None))
        .group_by(Resource.kind)
    )
    return {
        "activeSessions": len(registry),
        "sessions24h": conversations or 0,
        "errors24h": errors or 0,
        "blockedJobs": blocked or 0,
        "resources": {kind: count for kind, count in rows.all()},
        "latency": await _latency_summary(db, since),
    }


async def _latency_summary(db: AsyncSession, since) -> list[dict]:
    events = (
        await db.scalars(
            select(ConversationEvent)
            .where(ConversationEvent.occurred_at >= since)
            .order_by(ConversationEvent.occurred_at, ConversationEvent.id)
        )
    ).all()
    grouped: dict[tuple[str, str], list[ConversationEvent]] = {}
    for event in events:
        if event.utterance_id:
            grouped.setdefault((event.session_id, event.utterance_id), []).append(event)
    buckets: dict[str, list[float]] = {
        "llm_first_delta": [],
        "tts_first_pcm": [],
        "speaking_started": [],
        "playback_finished": [],
    }
    for group in grouped.values():
        points = first_events(group)
        for name, values in buckets.items():
            value = difference(points.get("input_final"), points.get(name))
            if value is not None:
                values.append(value)
    result = []
    for name, values in buckets.items():
        values.sort()
        if values:
            result.append(
                {
                    "stage": name,
                    "p50Ms": round(values[len(values) // 2]),
                    "p95Ms": round(values[min(len(values) - 1, int(len(values) * 0.95))]),
                    "samples": len(values),
                }
            )
    return result


@router.get("/resources/{kind}")
async def list_resources(
    kind: ResourceKind,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    search: str = "",
    render_backend: RenderBackend | None = Query(None, alias="renderBackend"),
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    where = [Resource.kind == kind, Resource.deleted_at.is_(None)]
    if search:
        where.append(or_(Resource.name.contains(search), Resource.id.contains(search)))
    if render_backend is not None:
        where.append(Resource.render_backend == render_backend)
    total = await db.scalar(select(func.count()).select_from(Resource).where(*where))
    rows = (
        await db.scalars(
            select(Resource)
            .where(*where)
            .order_by(Resource.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return {
        "page": page,
        "pageSize": page_size,
        "total": total or 0,
        "items": [_resource(row) for row in rows],
    }


@router.post("/resources/{kind}")
async def upload_resource(
    kind: Literal["avatar", "voice"],
    request: Request,
    name: Annotated[str, Form(min_length=1, max_length=160)],
    file: Annotated[UploadFile, File()],
    description: Annotated[str, Form(max_length=2000)] = "",
    reference_text: Annotated[str, Form(alias="referenceText", max_length=2000)] = "",
    authorized: Annotated[bool, Form()] = False,
    render_backend: Annotated[RenderBackend, Form(alias="renderBackend")] = "musetalk",
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    if kind == "voice" and not authorized:
        raise HTTPException(status_code=422, detail="必须确认音色授权")
    if kind == "avatar" and render_backend == "flashhead":
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in {".png", ".jpg", ".jpeg"}:
            raise HTTPException(status_code=422, detail="FlashHead 形象必须使用 PNG 或 JPG 参考图")
    resource_id = f"{'av' if kind == 'avatar' else 'vo'}_{uuid.uuid4().hex[:12]}"
    stored = await _store_upload(file, resource_id, kind)
    is_processable = kind in {"avatar", "voice"}
    row = Resource(
        id=resource_id,
        kind=kind,
        name=name,
        description=description,
        processing_status="processing" if is_processable else "blocked",
        processing_code=None if is_processable else "PROCESSOR_NOT_CONFIGURED",
        reference_text=reference_text or None,
        authorized=authorized,
        render_backend=render_backend if kind == "avatar" else "musetalk",
        **stored,
    )
    db.add(row)
    if is_processable:
        await db.flush()
        db.add(
            ProcessingJob(
                id=f"job_{uuid.uuid4().hex[:12]}",
                resource_id=resource_id,
                kind=kind,
                status="pending",
                message=(
                    f"形象已上传，等待 {render_backend} 预处理。"
                    if kind == "avatar"
                    else "音色已上传，等待 TTS 服务注册。"
                ),
            )
        )
    await _audit(db, principal, request, "resource.create", kind, resource_id)
    await db.commit()
    if kind == "avatar":
        await avatar_processor.enqueue(resource_id)
    elif kind == "voice":
        await voice_processor.enqueue(resource_id)
    else:
        await create_blocked_job(resource_id, kind)
    return _resource(row)


@router.patch("/resources/{kind}/{resource_id}")
async def patch_resource(
    kind: ResourceKind,
    resource_id: str,
    body: ResourcePatch,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_resource(db, resource_id, kind)
    if body.enabled is False:
        bound = await db.scalar(
            select(DefaultBinding).where(DefaultBinding.resource_id == resource_id)
        )
        if bound:
            raise HTTPException(status_code=409, detail="默认资源不能停用，请先更换默认绑定")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(row, field, value)
    row.updated_at = utcnow()
    await _audit(db, principal, request, "resource.update", kind, resource_id)
    await db.commit()
    return _resource(row)


@router.delete("/resources/{kind}/{resource_id}")
async def delete_resource(
    kind: ResourceKind,
    resource_id: str,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_resource(db, resource_id, kind)
    bound = await db.scalar(select(DefaultBinding).where(DefaultBinding.resource_id == resource_id))
    if bound:
        raise HTTPException(status_code=409, detail="默认资源不能删除，请先更换默认绑定")
    if row.external:
        raise HTTPException(status_code=409, detail="内置兼容资源不能删除")
    row.deleted_at = utcnow()
    row.enabled = False
    await _audit(db, principal, request, "resource.delete", kind, resource_id)
    await db.commit()
    return {"ok": True}


@router.post("/knowledge-bases")
async def create_knowledge(
    body: KnowledgeCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    resource_id = f"kb_{uuid.uuid4().hex[:12]}"
    row = Resource(
        id=resource_id,
        kind="knowledge",
        name=body.name,
        description=body.description,
        processing_status="blocked",
        processing_code="PROCESSOR_NOT_CONFIGURED",
    )
    db.add(row)
    await _audit(db, principal, request, "knowledge.create", "knowledge", resource_id)
    await db.commit()
    await create_blocked_job(resource_id, "knowledge")
    return _resource(row)


@router.get("/knowledge-bases/{kb_id}/documents")
async def list_documents(
    kb_id: str,
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    await _get_resource(db, kb_id, "knowledge")
    rows = (
        await db.scalars(
            select(Resource)
            .where(
                Resource.kind == "document",
                Resource.parent_id == kb_id,
                Resource.deleted_at.is_(None),
            )
            .order_by(Resource.created_at.desc())
        )
    ).all()
    return {"items": [_resource(row) for row in rows]}


@router.post("/knowledge-bases/{kb_id}/documents")
async def upload_document(
    kb_id: str,
    request: Request,
    file: Annotated[UploadFile, File()],
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    await _get_resource(db, kb_id, "knowledge")
    resource_id = f"doc_{uuid.uuid4().hex[:12]}"
    stored = await _store_upload(file, resource_id, "document")
    row = Resource(
        id=resource_id,
        kind="document",
        parent_id=kb_id,
        name=file.filename or "未命名文档",
        processing_status="blocked",
        processing_code="PROCESSOR_NOT_CONFIGURED",
        **stored,
    )
    db.add(row)
    await _audit(db, principal, request, "document.upload", "document", resource_id)
    await db.commit()
    await create_blocked_job(resource_id, "document")
    return _resource(row)


@router.delete("/knowledge-bases/{kb_id}/documents/{document_id}")
async def delete_document(
    kb_id: str,
    document_id: str,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    row = await _get_resource(db, document_id, "document")
    if row.parent_id != kb_id:
        raise HTTPException(status_code=404, detail="文档不存在")
    row.deleted_at = utcnow()
    row.enabled = False
    await _audit(db, principal, request, "document.delete", "document", document_id)
    await db.commit()
    return {"ok": True}


@router.get("/assets/{resource_id}/content")
async def asset_content(
    resource_id: str,
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(Resource, resource_id)
    if row is None or row.deleted_at is not None:
        raise HTTPException(status_code=404, detail="文件不存在")
    if not row.file_path:
        return await _builtin_asset_content(row)
    path = Path(row.file_path).resolve()
    root = Path(settings.admin_asset_dir).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(
        path,
        media_type=row.mime_type,
        filename=row.file_name,
        headers={"X-Content-Type-Options": "nosniff", "Content-Disposition": "inline"},
    )


async def _builtin_asset_content(row: Resource) -> Response:
    if not row.external or row.processing_status != "ready":
        raise HTTPException(status_code=404, detail="文件不存在")
    try:
        payload, media_type = await fetch_builtin_preview(row.kind, row.id, row.render_backend)
    except BuiltinPreviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return Response(
        payload,
        media_type=media_type,
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
            "Cache-Control": "no-store",
        },
    )


@router.get("/defaults")
async def get_defaults(
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    bindings = {
        row.kind: row.resource_id for row in (await db.scalars(select(DefaultBinding))).all()
    }
    return {
        "avatarId": bindings.get("avatar", "default"),
        "voiceId": bindings.get("voice", "voice_default"),
        "kbId": bindings.get("knowledge", "kb_default"),
    }


@router.put("/defaults")
async def put_defaults(
    body: DefaultsUpdate,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    requested = {"avatar": body.avatarId, "voice": body.voiceId, "knowledge": body.kbId}
    for kind, resource_id in requested.items():
        row = await _get_resource(db, resource_id, kind)
        if not row.enabled or row.processing_status != "ready":
            raise HTTPException(status_code=409, detail=f"{row.name} 尚未就绪或已停用")
        existing = await db.get(DefaultBinding, kind)
        if existing:
            existing.resource_id = resource_id
        else:
            db.add(DefaultBinding(kind=kind, resource_id=resource_id))
    await _audit(db, principal, request, "defaults.update", "settings", None)
    await db.commit()
    return body.model_dump()


@router.get("/personas")
async def list_personas(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    total = await db.scalar(select(func.count()).select_from(PersonaVersion))
    rows = (
        await db.scalars(
            select(PersonaVersion)
            .order_by(PersonaVersion.version.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    published = await db.scalar(select(PersonaVersion).where(PersonaVersion.published.is_(True)))
    return {
        "page": page,
        "pageSize": page_size,
        "total": total or 0,
        "published": _persona(published) if published else None,
        "items": [_persona(row) for row in rows],
    }


@router.post("/personas")
async def create_persona(
    body: PersonaCreate,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    version = (await db.scalar(select(func.max(PersonaVersion.version)))) or 0
    row = PersonaVersion(
        id=f"pv_{uuid.uuid4().hex[:12]}",
        version=version + 1,
        name=body.name,
        system_prompt=body.systemPrompt,
        welcome_message=body.welcomeMessage,
    )
    db.add(row)
    await _audit(db, principal, request, "persona.create", "persona", row.id)
    await db.commit()
    return _persona(row)


@router.patch("/personas/{persona_id}")
async def patch_persona(
    persona_id: str,
    body: PersonaPatch,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(PersonaVersion, persona_id)
    if row is None:
        raise HTTPException(status_code=404, detail="人设版本不存在")
    if row.published:
        raise HTTPException(status_code=409, detail="已发布版本不可编辑，请创建新版本")
    field_names = {"systemPrompt": "system_prompt", "welcomeMessage": "welcome_message"}
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(row, field_names.get(field, field), value)
    await _audit(db, principal, request, "persona.update", "persona", persona_id)
    await db.commit()
    return _persona(row)


@router.delete("/personas/{persona_id}")
async def delete_persona(
    persona_id: str,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(PersonaVersion, persona_id)
    if row is None:
        raise HTTPException(status_code=404, detail="人设版本不存在")
    if row.published:
        raise HTTPException(status_code=409, detail="已发布版本不可删除，请先发布其他版本")
    await _audit(db, principal, request, "persona.delete", "persona", persona_id)
    await db.delete(row)
    await db.commit()
    return {"ok": True}


@router.post("/personas/{persona_id}/publish")
async def publish_persona(
    persona_id: str,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(PersonaVersion, persona_id)
    if row is None:
        raise HTTPException(status_code=404, detail="人设版本不存在")
    await db.execute(update(PersonaVersion).values(published=False, published_at=None))
    row.published = True
    row.published_at = utcnow()
    await _audit(db, principal, request, "persona.publish", "persona", persona_id)
    await db.commit()
    return _persona(row)


def _persona(row: PersonaVersion) -> dict:
    return {
        "id": row.id,
        "version": row.version,
        "name": row.name,
        "systemPrompt": row.system_prompt,
        "welcomeMessage": row.welcome_message,
        "published": row.published,
        "createdAt": _iso(row.created_at),
        "publishedAt": _iso(row.published_at),
    }


@router.get("/sessions")
async def list_sessions(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    search: str = "",
    avatar_id: str = Query("", alias="avatarId"),
    state: str = "",
    errors_only: bool = Query(False, alias="errorsOnly"),
    started_after: datetime | None = Query(None, alias="startedAfter"),
    started_before: datetime | None = Query(None, alias="startedBefore"),
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    where = []
    if search:
        where.append(ConversationRecord.id.contains(search))
    if avatar_id:
        where.append(ConversationRecord.avatar_id == avatar_id)
    if state:
        where.append(ConversationRecord.state == state)
    if errors_only:
        where.append(ConversationRecord.error_count > 0)
    if started_after:
        where.append(ConversationRecord.started_at >= started_after)
    if started_before:
        where.append(ConversationRecord.started_at <= started_before)
    total = await db.scalar(select(func.count()).select_from(ConversationRecord).where(*where))
    rows = (
        await db.scalars(
            select(ConversationRecord)
            .where(*where)
            .order_by(ConversationRecord.started_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return {
        "page": page,
        "pageSize": page_size,
        "total": total or 0,
        "items": [_conversation(row) for row in rows],
    }


@router.get("/sessions/{session_id}")
async def session_detail(
    session_id: str,
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    row = await db.get(ConversationRecord, session_id)
    if row is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    turns = (
        await db.scalars(
            select(ConversationTurn)
            .where(ConversationTurn.session_id == session_id)
            .order_by(ConversationTurn.created_at, ConversationTurn.id)
        )
    ).all()
    events = (
        await db.scalars(
            select(ConversationEvent)
            .where(ConversationEvent.session_id == session_id)
            .order_by(ConversationEvent.occurred_at, ConversationEvent.id)
        )
    ).all()
    return {
        **_conversation(row),
        "rounds": build_rounds(row, list(turns), list(events)),
        "turns": [
            {
                "id": item.id,
                "utteranceId": item.utterance_id,
                "role": item.role,
                "text": item.text,
                "interrupted": item.interrupted,
                "createdAt": _iso(item.created_at),
            }
            for item in turns
        ],
        "events": [
            {
                "id": item.id,
                "utteranceId": item.utterance_id,
                "event": item.event,
                "value": item.value,
                "occurredAt": _iso(item.occurred_at),
            }
            for item in events
        ],
    }


def _conversation(row: ConversationRecord) -> dict:
    return {
        "id": row.id,
        "state": row.state,
        "avatarId": row.avatar_id,
        "renderBackend": row.render_backend,
        "voiceId": row.voice_id,
        "kbId": row.kb_id,
        "personaVersion": row.persona_version,
        "startedAt": _iso(row.started_at),
        "endedAt": _iso(row.ended_at),
        "endReason": row.end_reason,
        "errorCount": row.error_count,
    }


@router.get("/jobs")
async def list_jobs(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    total = await db.scalar(select(func.count()).select_from(ProcessingJob))
    rows = (
        await db.scalars(
            select(ProcessingJob)
            .order_by(ProcessingJob.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return {
        "page": page,
        "pageSize": page_size,
        "total": total or 0,
        "items": [
            {
                "id": row.id,
                "resourceId": row.resource_id,
                "kind": row.kind,
                "status": row.status,
                "code": row.code,
                "message": row.message,
                "createdAt": _iso(row.created_at),
                "updatedAt": _iso(row.updated_at),
            }
            for row in rows
        ],
    }


@router.get("/audit-logs")
async def list_audits(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    _principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    total = await db.scalar(select(func.count()).select_from(AuditLog))
    rows = (
        await db.scalars(
            select(AuditLog)
            .order_by(AuditLog.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).all()
    return {
        "page": page,
        "pageSize": page_size,
        "total": total or 0,
        "items": [
            {
                "id": row.id,
                "username": row.username,
                "action": row.action,
                "objectType": row.object_type,
                "objectId": row.object_id,
                "result": row.result,
                "requestId": row.request_id,
                "createdAt": _iso(row.created_at),
            }
            for row in rows
        ],
    }


@router.get("/settings")
async def safe_settings(_principal: AdminPrincipal = Depends(require_admin)):
    return {
        "runtime": {
            "llmModel": settings.llm_model,
            "micSampleRate": settings.mic_sample_rate,
            "ttsSampleRate": settings.tts_sample_rate,
            "maxReplyChars": settings.max_reply_chars,
            "replyHardLimitChars": settings.reply_hard_limit,
            "historyTurns": settings.history_turns,
            "segmentFirstMinChars": settings.seg_first_min_chars,
            "segmentCommaMinChars": settings.seg_comma_min_chars,
            "segmentForceMaxChars": settings.seg_force_max_chars,
            "vadSilenceMs": settings.vad_silence_ms,
            "bargeInThreshold": settings.barge_in_threshold,
            "bargeInMinMs": settings.barge_in_min_ms,
        },
        "retention": {
            "sessionsDays": settings.admin_session_retention_days,
            "auditDays": settings.admin_audit_retention_days,
        },
        "authConfigured": auth_configured(),
    }


# Stable resource-specific API aliases. The generic routes above keep the frontend
# implementation compact while these names form the public admin contract.
@router.get("/avatars")
async def list_avatars(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    search: str = "",
    render_backend: RenderBackend | None = Query(None, alias="renderBackend"),
    principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    return await list_resources(
        "avatar", page, page_size, search, render_backend, principal, db
    )


@router.get("/voices")
async def list_voices(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    search: str = "",
    principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    return await list_resources("voice", page, page_size, search, None, principal, db)


@router.get("/knowledge-bases")
async def list_knowledge_bases(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    search: str = "",
    principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    return await list_resources("knowledge", page, page_size, search, None, principal, db)


@router.post("/avatars")
async def create_avatar_alias(
    request: Request,
    name: Annotated[str, Form(min_length=1, max_length=160)],
    file: Annotated[UploadFile, File()],
    description: Annotated[str, Form(max_length=2000)] = "",
    render_backend: Annotated[RenderBackend, Form(alias="renderBackend")] = "musetalk",
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    return await upload_resource(
        "avatar", request, name, file, description, "", False, render_backend, principal, db
    )


@router.post("/voices")
async def create_voice_alias(
    request: Request,
    name: Annotated[str, Form(min_length=1, max_length=160)],
    file: Annotated[UploadFile, File()],
    description: Annotated[str, Form(max_length=2000)] = "",
    reference_text: Annotated[str, Form(alias="referenceText", max_length=2000)] = "",
    authorized: Annotated[bool, Form()] = False,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    return await upload_resource(
        "voice",
        request,
        name,
        file,
        description,
        reference_text,
        authorized,
        "musetalk",
        principal,
        db,
    )


@router.patch("/avatars/{resource_id}")
async def patch_avatar_alias(
    resource_id: str,
    body: ResourcePatch,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    return await patch_resource("avatar", resource_id, body, request, principal, db)


@router.patch("/voices/{resource_id}")
async def patch_voice_alias(
    resource_id: str,
    body: ResourcePatch,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    return await patch_resource("voice", resource_id, body, request, principal, db)


@router.delete("/avatars/{resource_id}")
async def delete_avatar_alias(
    resource_id: str,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    return await delete_resource("avatar", resource_id, request, principal, db)


@router.delete("/voices/{resource_id}")
async def delete_voice_alias(
    resource_id: str,
    request: Request,
    principal: AdminPrincipal = Depends(require_csrf),
    db: AsyncSession = Depends(get_db),
):
    return await delete_resource("voice", resource_id, request, principal, db)


@router.get("/personas/versions")
async def list_persona_versions_alias(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, alias="pageSize", ge=1, le=100),
    principal: AdminPrincipal = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    return await list_personas(page, page_size, principal, db)


async def _get_resource(db: AsyncSession, resource_id: str, kind: str) -> Resource:
    row = await db.get(Resource, resource_id)
    if row is None or row.kind != kind or row.deleted_at is not None:
        raise HTTPException(status_code=404, detail="资源不存在")
    return row


async def _store_upload(file: UploadFile, resource_id: str, kind: str) -> dict:
    extension = Path(file.filename or "").suffix.lower()
    if extension not in ALLOWED_UPLOADS[kind]:
        raise HTTPException(status_code=422, detail=f"不支持的文件类型：{extension or '未知'}")
    declared_mime = (file.content_type or "application/octet-stream").lower()
    if not any(
        declared_mime == allowed or declared_mime.startswith(allowed)
        for allowed in ALLOWED_MIME_PREFIXES[kind]
    ):
        raise HTTPException(
            status_code=415,
            detail=f"文件 MIME 类型与资源类型不匹配：{declared_mime}",
        )
    limit_mb = {
        "avatar": settings.admin_avatar_max_mb,
        "voice": settings.admin_voice_max_mb,
        "document": settings.admin_document_max_mb,
    }[kind]
    target_dir = Path(settings.admin_asset_dir).resolve() / kind
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{resource_id}{extension}"
    temporary = target.with_suffix(f"{target.suffix}.upload")
    digest = hashlib.sha256()
    size = 0
    try:
        async with aiofiles.open(temporary, "wb") as destination:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit_mb * 1024 * 1024:
                    raise HTTPException(status_code=413, detail=f"文件不能超过 {limit_mb} MB")
                digest.update(chunk)
                await destination.write(chunk)
        temporary.replace(target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    mime_type = (
        mimetypes.guess_type(file.filename or "")[0]
        if declared_mime == "application/octet-stream"
        else declared_mime
    ) or "application/octet-stream"
    return {
        "file_path": str(target),
        "file_name": Path(file.filename or target.name).name,
        "mime_type": mime_type,
        "file_size": size,
        "checksum": digest.hexdigest(),
    }
