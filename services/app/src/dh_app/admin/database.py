from __future__ import annotations

from pathlib import Path

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from ..config import settings
from .models import Base

engine = create_async_engine(settings.admin_database_url)
session_factory = async_sessionmaker(engine, expire_on_commit=False)


if settings.admin_database_url.startswith("sqlite"):

    @event.listens_for(engine.sync_engine, "connect")
    def _configure_sqlite(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


async def prepare_database() -> None:
    if settings.admin_database_url.startswith("sqlite"):
        database_path = settings.admin_database_url.rsplit("///", 1)[-1]
        Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    Path(settings.admin_asset_dir).mkdir(parents=True, exist_ok=True)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


async def close_database() -> None:
    await engine.dispose()


async def get_db():
    async with session_factory() as db:
        yield db


async def commit(db: AsyncSession) -> None:
    await db.commit()
