from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.agents.pipeline import PipelineOrchestrator
from app.agents.publisher import PublisherAgent
from app.api.accounts import router as accounts_router
from app.api.radar import router as radar_router
from app.api.settings import load_settings_overrides, router as settings_router
from app.api.source_auth import router as source_auth_router
from app.api.tasks import router as tasks_router
from app.core.config import AppSettings, get_settings
from app.core.locks import locks
from app.core.log_bus import LogBus
from app.core.scheduler import create_scheduler
from app.models.db import init_db


def create_app(
    settings: AppSettings | None = None,
    start_scheduler: bool = True,
) -> FastAPI:
    cfg = settings or get_settings()
    cfg.apply_cache_env()
    log_bus = LogBus(cfg.db_url)
    orchestrator = PipelineOrchestrator(settings=cfg, log_bus=log_bus)
    publisher = PublisherAgent(settings=cfg, log_bus=log_bus)
    scheduler = create_scheduler(cfg, log_bus) if start_scheduler else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await init_db(cfg.db_url)
        await load_settings_overrides(cfg)
        # 每次启动自动清空未被二创任务引用的历史检索记录，保持选题雷达干净待重新检索
        from sqlalchemy import select
        from app.models.db import get_session_factory
        from app.models.entities import CreationTask, SourceVideo, TaskStatus

        sf = get_session_factory(cfg.db_url)
        async with sf() as session:
            # 清理上次重启时被中断的进行中任务状态，避免界面显示“假卡死转圈”
            inflight_statuses = {
                TaskStatus.DOWNLOADING,
                TaskStatus.TRANSCRIBING,
                TaskStatus.SCRIPTING,
                TaskStatus.TTS,
                TaskStatus.RENDERING,
                TaskStatus.PUBLISHING,
            }
            all_tasks = (await session.execute(select(CreationTask))).scalars().all()
            for t in all_tasks:
                if t.status in inflight_statuses:
                    t.failed_stage = t.status.value
                    t.status = TaskStatus.FAILED
                    t.error_message = "上次客户端重启中断了该阶段，点击「断点重跑」或「跳过 →」即可继续"

            used_ids = {t.video_id for t in all_tasks}
            videos = (await session.execute(select(SourceVideo))).scalars().all()
            for v in videos:
                if v.id not in used_ids:
                    await session.delete(v)
            await session.commit()

        if scheduler is not None:
            scheduler.start()
        yield
        if scheduler is not None and scheduler.running:
            scheduler.shutdown(wait=False)

    app = FastAPI(
        title="MediaAgent Studio API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.log_bus = log_bus
    app.state.orchestrator = orchestrator
    app.state.publisher = publisher
    app.state.start_scheduler = start_scheduler

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "root_dir": str(cfg.root_dir),
            "locks": locks.status(),
            "tools": cfg.detect_local_tools(),
        }

    @app.websocket("/ws/logs")
    async def ws_logs(ws: WebSocket) -> None:
        await log_bus.connect(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            await log_bus.disconnect(ws)

    app.include_router(settings_router)
    app.include_router(radar_router)
    app.include_router(tasks_router)
    app.include_router(accounts_router)
    app.include_router(source_auth_router)

    dist_dir = cfg.app_dir / "frontend" / "dist"
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="frontend")

    return app


app = create_app()
