from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile

from app.adapters.source_auth import (
    SOURCE_PLATFORMS,
    SourceAuthManager,
    get_source_auth_status,
)
from app.core.log_bus import LogBus
from app.models.db import get_session_factory
from app.models.entities import SystemSetting

router = APIRouter(prefix="/api/source-auth", tags=["source_auth"])


@router.get("")
async def list_source_auth(request: Request) -> list[dict[str, Any]]:
    settings = request.app.state.settings
    return get_source_auth_status(settings.data_dir)


@router.post("/{platform}/login")
async def login_source_platform(platform: str, request: Request) -> dict[str, Any]:
    if platform not in SOURCE_PLATFORMS:
        raise HTTPException(status_code=404, detail=f"不支持的海外采集平台：{platform}")
    settings = request.app.state.settings
    log_bus: LogBus = request.app.state.log_bus
    label = SOURCE_PLATFORMS[platform]["label"]

    async def _run() -> None:
        await log_bus.publish(
            f"正在打开已挂代理 ({settings.proxy_url}) 的 Chrome 窗口，请登录 {label}...",
            stage="SOURCE_AUTH",
        )
        mgr = SourceAuthManager(data_dir=settings.data_dir, proxy_url=settings.proxy_url)
        res = await mgr.open_login_and_capture(platform)
        if res["ok"]:
            if platform == "youtube":
                cookie_path = str(settings.data_dir / "cookies" / "youtube_cookies.txt")
                settings.ytdlp_cookies_file = cookie_path
                sf = get_session_factory(settings.db_url)
                async with sf() as session:
                    existing = await session.get(SystemSetting, "ytdlp_cookies_file")
                    if existing:
                        existing.value = cookie_path
                    else:
                        session.add(SystemSetting(key="ytdlp_cookies_file", value=cookie_path))
                    await session.commit()
            await log_bus.publish(
                f"{label} 登录态已保存并自动导出 {res['cookie_count']} 条 Cookie，后续爬取将自动复用、无需二次登录！",
                stage="SOURCE_AUTH",
            )
        else:
            await log_bus.publish(
                f"{label} 未检测到登录态 Cookie（窗口已关闭或超时），可重试登录",
                stage="SOURCE_AUTH",
                level="WARN",
            )

    asyncio.create_task(_run())
    return {
        "ok": True,
        "message": f"已弹出 {label} 登录窗口（自动走代理 {settings.proxy_url}），登录完成后会自动导出 Cookie 并关闭窗口。",
    }


@router.post("/{platform}/check")
async def check_source_platform(platform: str, request: Request) -> dict[str, Any]:
    if platform not in SOURCE_PLATFORMS:
        raise HTTPException(status_code=404, detail=f"不支持的海外采集平台：{platform}")
    settings = request.app.state.settings
    mgr = SourceAuthManager(data_dir=settings.data_dir, proxy_url=settings.proxy_url)
    res = await mgr.check_and_refresh(platform)
    return res


@router.post("/{platform}/upload-cookies")
async def upload_source_cookies(
    platform: str, request: Request, file: UploadFile = File(...)
) -> dict[str, Any]:
    if platform not in SOURCE_PLATFORMS:
        raise HTTPException(status_code=404, detail=f"不支持的海外采集平台：{platform}")
    settings = request.app.state.settings
    cookies_dir = settings.data_dir / "cookies"
    cookies_dir.mkdir(parents=True, exist_ok=True)
    target = cookies_dir / f"{platform}_cookies.txt"
    content = await file.read()
    target.write_bytes(content)

    if platform == "youtube":
        settings.ytdlp_cookies_file = str(target)
    return {"ok": True, "platform": platform, "path": str(target), "size": len(content)}


@router.delete("/{platform}")
async def clear_source_cookies(platform: str, request: Request) -> dict[str, Any]:
    if platform not in SOURCE_PLATFORMS:
        raise HTTPException(status_code=404, detail=f"不支持的海外采集平台：{platform}")
    settings = request.app.state.settings
    cookie_file = settings.data_dir / "cookies" / f"{platform}_cookies.txt"
    if cookie_file.exists():
        cookie_file.unlink()
    if platform == "youtube":
        settings.ytdlp_cookies_file = ""
    return {"ok": True}
