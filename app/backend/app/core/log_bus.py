from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from fastapi import WebSocket

from app.models.db import get_session_factory
from app.models.entities import TaskLog


class LogBus:
    """持久化 TaskLog 并通过 WebSocket 实时广播到前端日志抽屉。"""

    def __init__(self, db_url: str) -> None:
        self.db_url = db_url
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._clients.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    async def publish(
        self,
        message: str,
        stage: str = "SYSTEM",
        level: str = "INFO",
        task_id: int | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        entry = {
            "task_id": task_id,
            "stage": stage,
            "level": level,
            "message": message,
            "created_at": now.isoformat(),
        }
        try:
            session_factory = get_session_factory(self.db_url)
            async with session_factory() as session:
                log = TaskLog(
                    task_id=task_id,
                    stage=stage,
                    level=level,
                    message=message,
                    created_at=now,
                )
                session.add(log)
                await session.commit()
                entry["id"] = log.id
        except Exception:
            pass

        async with self._lock:
            dead: list[WebSocket] = []
            for ws in list(self._clients):
                try:
                    await ws.send_json(entry)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self._clients.discard(ws)
        return entry
