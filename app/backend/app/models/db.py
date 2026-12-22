from __future__ import annotations

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


_engines: dict[str, AsyncEngine] = {}
_session_factories: dict[str, async_sessionmaker[AsyncSession]] = {}


def get_engine(db_url: str) -> AsyncEngine:
    if db_url not in _engines:
        _engines[db_url] = create_async_engine(db_url, echo=False, future=True)
    return _engines[db_url]


def get_session_factory(db_url: str) -> async_sessionmaker[AsyncSession]:
    if db_url not in _session_factories:
        engine = get_engine(db_url)
        _session_factories[db_url] = async_sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )
    return _session_factories[db_url]


async def init_db(db_url: str) -> None:
    from sqlalchemy import text
    from app.models import entities  # noqa: F401

    engine = get_engine(db_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # 幂等补列：为旧版 SQLite trend_keywords 表安全添加 summary 字段
        cols = (await conn.execute(text("PRAGMA table_info(trend_keywords)"))).fetchall()
        col_names = {row[1] for row in cols}
        if col_names and "summary" not in col_names:
            await conn.execute(
                text("ALTER TABLE trend_keywords ADD COLUMN summary VARCHAR(240) DEFAULT ''")
            )
        task_cols = {row[1] for row in (await conn.execute(text("PRAGMA table_info(creation_tasks)"))).fetchall()}
        if task_cols:
            if "stage_progress" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN stage_progress INTEGER DEFAULT 0"))
            if "source_language" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN source_language VARCHAR(32) DEFAULT ''"))
            if "tts_skipped" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN tts_skipped BOOLEAN DEFAULT 0"))
            if "critic_score" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN critic_score INTEGER DEFAULT 0"))
            if "critic_feedback" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN critic_feedback TEXT DEFAULT ''"))
            if "rewrite_rounds" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN rewrite_rounds INTEGER DEFAULT 0"))
            if "max_duration_sec" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN max_duration_sec INTEGER DEFAULT 60"))
            if "transcript_segments_json" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN transcript_segments_json TEXT DEFAULT ''"))
            if "clip_mode" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN clip_mode VARCHAR(32) DEFAULT 'single_highlight'"))
            if "clip_plan_json" not in task_cols:
                await conn.execute(text("ALTER TABLE creation_tasks ADD COLUMN clip_plan_json TEXT DEFAULT ''"))
