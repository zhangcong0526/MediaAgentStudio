from __future__ import annotations

import asyncio
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import desc, select

from app.agents.publisher import PublisherAgent
from app.models.db import get_session_factory
from app.models.entities import PublishAccount

router = APIRouter(tags=["accounts_and_publish"])


class AccountCreate(BaseModel):
    platform: str = "weixin_channels"
    name: str


class PublishTaskRequest(BaseModel):
    account_id: int
    mode: str = "draft"


class PublishBatchRequest(BaseModel):
    account_ids: list[int]
    mode: str = "draft"


@router.get("/api/accounts")
async def list_accounts(request: Request) -> list[dict[str, Any]]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        rows = (await session.execute(select(PublishAccount).order_by(desc(PublishAccount.id)))).scalars().all()
        return [
            {
                "id": a.id,
                "platform": a.platform,
                "name": a.name,
                "profile_dir": a.profile_dir,
                "status": a.status.value,
                "last_checked_at": a.last_checked_at.isoformat() if a.last_checked_at else None,
            }
            for a in rows
        ]


@router.post("/api/accounts")
async def create_account(payload: AccountCreate, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    safe_slug = re.sub(r"[^a-zA-Z0-9_]+", "_", payload.name)[:24] or "acc"

    async with session_factory() as session:
        acc = PublishAccount(
            platform=payload.platform,
            name=payload.name.strip(),
            profile_dir="",
        )
        session.add(acc)
        await session.flush()
        acc.profile_dir = str(settings.profiles_dir / f"{payload.platform}_{acc.id}_{safe_slug}")
        await session.commit()
        await session.refresh(acc)
        return {
            "id": acc.id,
            "platform": acc.platform,
            "name": acc.name,
            "profile_dir": acc.profile_dir,
            "status": acc.status.value,
        }


@router.delete("/api/accounts/{account_id}")
async def delete_account(account_id: int, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        acc = await session.get(PublishAccount, account_id)
        if not acc:
            raise HTTPException(status_code=404, detail="账号不存在")
        await session.delete(acc)
        await session.commit()
    return {"ok": True}


@router.post("/api/accounts/{account_id}/login")
async def login_account(account_id: int, request: Request) -> dict[str, Any]:
    publisher: PublisherAgent = request.app.state.publisher
    async def _run() -> None:
        try:
            await publisher.login_account(account_id)
        except Exception as exc:
            log_bus = request.app.state.log_bus
            await log_bus.publish(f"账号登录异常：{exc}", stage="ACCOUNT", level="ERROR")

    asyncio.create_task(_run())
    return {"ok": True, "message": "已启动扫码登录浏览器窗口，请在弹出的 Chrome 窗口中扫码登录"}


@router.post("/api/accounts/{account_id}/check")
async def check_account(account_id: int, request: Request) -> dict[str, Any]:
    publisher: PublisherAgent = request.app.state.publisher
    try:
        status = await publisher.check_account(account_id)
        return {"ok": True, "status": status.value}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/tasks/{task_id}/publish")
async def publish_task(task_id: int, payload: PublishTaskRequest, request: Request) -> dict[str, Any]:
    publisher: PublisherAgent = request.app.state.publisher
    asyncio.create_task(publisher.publish_task(task_id=task_id, account_id=payload.account_id, mode=payload.mode))
    return {"ok": True, "message": f"已提交发布任务 #{task_id}（模式：{payload.mode}），请查看实时日志"}


@router.post("/api/tasks/{task_id}/publish-batch")
async def publish_task_batch(task_id: int, payload: PublishBatchRequest, request: Request) -> dict[str, Any]:
    """一键多平台/多账号顺序分发（复用 browser_lock，单个失败不影响后续账号）。"""
    account_ids = list(dict.fromkeys(int(aid) for aid in payload.account_ids if int(aid) > 0))
    if not account_ids:
        raise HTTPException(status_code=400, detail="请至少勾选一个发布账号")

    publisher: PublisherAgent = request.app.state.publisher
    log_bus = request.app.state.log_bus

    async def _run_batch() -> None:
        ok_count = 0
        for idx, aid in enumerate(account_ids, start=1):
            await log_bus.publish(
                f"批量分发进度 {idx}/{len(account_ids)}：正在推送至账号 #{aid}（模式：{payload.mode}）...",
                stage="PUBLISHING",
                task_id=task_id,
            )
            try:
                await publisher.publish_task(task_id=task_id, account_id=aid, mode=payload.mode)
                ok_count += 1
            except Exception as exc:
                await log_bus.publish(
                    f"批量分发账号 #{aid} 失败，已继续后续账号：{exc}",
                    stage="PUBLISHING",
                    level="WARN",
                    task_id=task_id,
                )
        await log_bus.publish(
            f"批量分发完成：成功 {ok_count}/{len(account_ids)} 个账号",
            stage="PUBLISHING",
            task_id=task_id,
        )

    asyncio.create_task(_run_batch())
    return {
        "ok": True,
        "count": len(account_ids),
        "message": f"已提交任务 #{task_id} 一键分发至 {len(account_ids)} 个账号（模式：{payload.mode}），将按顺序依次推送",
    }
