from __future__ import annotations

# FastAPI dependency markers are intentionally evaluated in parameter defaults.
# ruff: noqa: B008
import hashlib
import hmac
import secrets
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import settings
from .database import get_db
from .models import AdminSession, utcnow

COOKIE_NAME = "dh_admin_session"
_password_hasher = PasswordHasher()
_attempts: dict[str, deque[float]] = defaultdict(deque)


@dataclass(frozen=True)
class AdminPrincipal:
    username: str
    session_id: str
    csrf_token: str


def auth_configured() -> bool:
    return bool(
        settings.admin_username and settings.admin_password_hash and settings.admin_session_secret
    )


def _token_hash(token: str) -> str:
    return hmac.new(
        settings.admin_session_secret.encode(), token.encode(), hashlib.sha256
    ).hexdigest()


def _rate_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "unknown"
    return f"{host}:{username.casefold()}"


def check_rate_limit(request: Request, username: str) -> str:
    key = _rate_key(request, username)
    now = time.monotonic()
    attempts = _attempts[key]
    while attempts and now - attempts[0] > 900:
        attempts.popleft()
    if len(attempts) >= 5:
        raise HTTPException(status_code=429, detail="登录尝试过多，请稍后再试")
    return key


def verify_password(password: str) -> bool:
    try:
        return _password_hasher.verify(settings.admin_password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def register_failed_attempt(key: str) -> None:
    _attempts[key].append(time.monotonic())


def clear_failed_attempts(key: str) -> None:
    _attempts.pop(key, None)


async def create_session(db: AsyncSession, username: str) -> tuple[str, AdminSession]:
    token = secrets.token_urlsafe(48)
    row = AdminSession(
        id=f"as_{uuid.uuid4().hex}",
        username=username,
        token_hash=_token_hash(token),
        csrf_token=secrets.token_urlsafe(32),
        expires_at=utcnow() + timedelta(hours=settings.admin_session_ttl_hours),
    )
    db.add(row)
    await db.commit()
    return token, row


async def require_admin(
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> AdminPrincipal:
    if not auth_configured():
        raise HTTPException(status_code=503, detail="管理后台鉴权尚未配置")
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="请先登录")
    now = utcnow()
    row = await db.scalar(select(AdminSession).where(AdminSession.token_hash == _token_hash(token)))
    if row is None or _as_utc(row.expires_at) <= now:
        if row is not None:
            await db.delete(row)
            await db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="登录已过期")
    return AdminPrincipal(row.username, row.id, row.csrf_token)


async def require_csrf(
    request: Request,
    principal: AdminPrincipal = Depends(require_admin),
) -> AdminPrincipal:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        supplied = request.headers.get("x-csrf-token", "")
        if not secrets.compare_digest(supplied, principal.csrf_token):
            raise HTTPException(status_code=403, detail="CSRF 校验失败")
    return principal


async def delete_session(db: AsyncSession, session_id: str) -> None:
    await db.execute(delete(AdminSession).where(AdminSession.id == session_id))
    await db.commit()


def _as_utc(value):
    return value.replace(tzinfo=value.tzinfo or utcnow().tzinfo)
