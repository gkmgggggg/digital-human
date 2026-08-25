from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import ws
from .config import settings
from .session import registry

logging.basicConfig(
    level=settings.log_level.upper(),
    format="%(asctime)s %(levelname)-5s %(name)s: %(message)s",
)
log = logging.getLogger("dh_app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("dh-app 启动于 %s:%d", settings.host, settings.port)
    yield
    for s in registry.all:
        await ws.orchestrator.close_session(s)
        await registry.drop(s.id)
    await ws.orchestrator.close()
    log.info("dh-app 已停止")


app = FastAPI(title="数字人实时对话 · app", version="0.1.0", lifespan=lifespan)

# 开发期前端跑在 Vite dev server，需跨域
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(ws.router)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "sessions": len(registry)}
