from __future__ import annotations

import asyncio
import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse

from .admin.avatar_processor import avatar_processor
from .admin.database import close_database, prepare_database
from .admin.service import (
    cleanup_loop,
    mark_abandoned_and_cleanup,
    recorder,
    seed_admin_data,
)
from .admin.voice_processor import voice_processor
from .api import admin, admin_debug, ws
from .config import settings
from .session import registry

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)-5s %(name)s: %(message)s",
)
log = logging.getLogger("dh_app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await prepare_database()
    await seed_admin_data()
    await mark_abandoned_and_cleanup()
    recorder.start()
    await avatar_processor.start()
    await voice_processor.start()
    cleanup_task = asyncio.create_task(cleanup_loop(), name="admin-cleanup")
    log.info("dh-app 启动于 %s:%d", settings.host, settings.port)
    yield
    for s in registry.all:
        await ws.orchestrator.close_session(s)
        await registry.drop(s.id)
    await ws.orchestrator.close()
    cleanup_task.cancel()
    await asyncio.gather(cleanup_task, return_exceptions=True)
    await avatar_processor.close()
    await voice_processor.close()
    await recorder.close()
    await close_database()
    log.info("dh-app 已停止")


app = FastAPI(title="数字人实时对话 · app", version="0.2.1", lifespan=lifespan)

# 开发期前端跑在 Vite dev server，需跨域
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ws.router)
app.include_router(admin.router)
app.include_router(admin_debug.router)


@app.middleware("http")
async def request_context(request: Request, call_next):
    request.state.request_id = request.headers.get("x-request-id") or f"req_{uuid.uuid4().hex[:16]}"
    response = await call_next(request)
    response.headers["X-Request-ID"] = request.state.request_id
    return response


@app.exception_handler(HTTPException)
async def admin_http_error(request: Request, exc: HTTPException):
    if not request.url.path.startswith("/api/admin"):
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
        )
    code = {
        400: "BAD_REQUEST",
        401: "UNAUTHORIZED",
        403: "FORBIDDEN",
        404: "NOT_FOUND",
        409: "CONFLICT",
        413: "FILE_TOO_LARGE",
        415: "INVALID_MIME_TYPE",
        422: "VALIDATION_ERROR",
        429: "RATE_LIMITED",
        503: "ADMIN_NOT_CONFIGURED",
    }.get(exc.status_code, "ADMIN_ERROR")
    return JSONResponse(
        {"code": code, "message": str(exc.detail), "requestId": request.state.request_id},
        status_code=exc.status_code,
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def admin_validation_error(request: Request, exc: RequestValidationError):
    if not request.url.path.startswith("/api/admin"):
        return JSONResponse({"detail": exc.errors()}, status_code=422)
    field_errors = {
        ".".join(str(part) for part in error["loc"] if part != "body"): error["msg"]
        for error in exc.errors()
    }
    return JSONResponse(
        {
            "code": "VALIDATION_ERROR",
            "message": "请求字段校验失败",
            "fieldErrors": field_errors,
            "requestId": request.state.request_id,
        },
        status_code=422,
    )


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "sessions": len(registry)}


_admin_dist = Path(__file__).resolve().parents[4] / "web" / "admin" / "dist"


@app.get("/admin", include_in_schema=False)
@app.get("/admin/{path:path}", include_in_schema=False)
async def admin_spa(path: str = ""):
    candidate = (_admin_dist / path).resolve()
    if path and _admin_dist.resolve() in candidate.parents and candidate.is_file():
        return FileResponse(candidate)
    index = _admin_dist / "index.html"
    if index.is_file():
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    raise HTTPException(status_code=404, detail="admin build not found")
