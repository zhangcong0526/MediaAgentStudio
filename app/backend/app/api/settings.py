from __future__ import annotations

import asyncio
import os
import shutil
import time
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, File, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import select

from app.models.db import get_session_factory
from app.models.entities import SystemSetting

router = APIRouter(prefix="/api/settings", tags=["settings"])

MUTABLE_SETTING_KEYS = {
    "proxy_url",
    "ytdlp_cookies_browser",
    "ytdlp_cookies_file",
    "llm_provider",
    "gemini_model",
    "gemini_api_key",
    "deepseek_api_key",
    "deepseek_base_url",
    "deepseek_model",
    "tts_provider",
    "tts_voice",
    "doubao_tts_api_key",
    "doubao_tts_resource_id",
    "doubao_tts_voice",
    "whisper_model",
    "auto_approve_publish",
    "default_publish_mode",
    "enable_critic_loop",
    "critic_min_score",
    "critic_max_rounds",
    "pause_after_script",
    "pause_before_render",
    "render_max_duration_sec",
    "render_clip_mode",
    "feishu_webhook_url",
}


class SettingsUpdate(BaseModel):
    proxy_url: str | None = None
    ytdlp_cookies_browser: str | None = None
    ytdlp_cookies_file: str | None = None
    llm_provider: str | None = None
    gemini_model: str | None = None
    gemini_api_key: str | None = None
    deepseek_api_key: str | None = None
    deepseek_base_url: str | None = None
    deepseek_model: str | None = None
    tts_provider: str | None = None
    tts_voice: str | None = None
    doubao_tts_api_key: str | None = None
    doubao_tts_resource_id: str | None = None
    doubao_tts_voice: str | None = None
    whisper_model: str | None = None
    auto_approve_publish: bool | None = None
    default_publish_mode: str | None = None
    enable_critic_loop: bool | None = None
    critic_min_score: int | None = None
    critic_max_rounds: int | None = None
    pause_after_script: bool | None = None
    pause_before_render: bool | None = None
    render_max_duration_sec: int | None = None
    render_clip_mode: str | None = None
    feishu_webhook_url: str | None = None


_storage_cache: dict[str, Any] = {"ts": 0.0, "root": "", "data": None, "refreshing": False}
_STORAGE_CACHE_TTL_SEC = 300.0


def _invalidate_storage_cache() -> None:
    _storage_cache["ts"] = 0.0
    _storage_cache["data"] = None


def _dir_size_mb(path: Path) -> float:
    if not path.exists():
        return 0.0
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return round(total / (1024 * 1024), 2)


def _compute_storage_mb(settings: Any) -> dict[str, float]:
    data = {
        "raw": _dir_size_mb(settings.raw_dir),
        "work": _dir_size_mb(settings.work_dir),
        "output": _dir_size_mb(settings.output_dir),
        "cache": _dir_size_mb(settings.cache_dir),
    }
    _storage_cache["ts"] = time.monotonic()
    _storage_cache["root"] = str(settings.root_dir)
    _storage_cache["data"] = data
    return data


async def _refresh_storage_background(settings: Any) -> None:
    try:
        await asyncio.to_thread(_compute_storage_mb, settings)
    finally:
        _storage_cache["refreshing"] = False


def _get_storage_mb_fast(settings: Any) -> dict[str, float]:
    """SWR 非阻塞策略：立刻返回缓存值，过期后后台异步刷新，避免 4 万+ cache 小文件阻塞设置页 4s。"""
    now = time.monotonic()
    root_str = str(settings.root_dir)
    cached = _storage_cache["data"]
    stale = (
        cached is None
        or _storage_cache["root"] != root_str
        or (now - float(_storage_cache["ts"])) >= _STORAGE_CACHE_TTL_SEC
    )
    if stale and not _storage_cache["refreshing"]:
        _storage_cache["refreshing"] = True
        try:
            asyncio.get_running_loop().create_task(_refresh_storage_background(settings))
        except RuntimeError:
            _storage_cache["refreshing"] = False
    if cached is not None and _storage_cache["root"] == root_str:
        return cached
    return {"raw": 0.0, "work": 0.0, "output": 0.0, "cache": 0.0}


async def load_settings_overrides(settings: Any) -> dict[str, Any]:
    """从 SQLite system_settings 加载已保存的配置覆写并同步回内存 settings 对象。"""
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        rows = (await session.execute(select(SystemSetting))).scalars().all()
        db_overrides = {r.key: r.value for r in rows}

    data: dict[str, Any] = {}
    for k in MUTABLE_SETTING_KEYS:
        val = getattr(settings, k)
        if k in db_overrides:
            raw = db_overrides[k]
            if isinstance(val, bool):
                val = raw.lower() in ("1", "true", "yes")
            elif isinstance(val, int):
                try:
                    val = int(raw)
                except ValueError:
                    pass
            else:
                val = raw
            setattr(settings, k, val)
        data[k] = val
    return data


@router.get("")
async def get_all_settings(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    data = await load_settings_overrides(settings)

    data["root_dir"] = str(settings.root_dir)
    data["storage_mb"] = _get_storage_mb_fast(settings)
    data["env_redirects"] = {
        "HF_HOME": os.environ.get("HF_HOME", ""),
        "PLAYWRIGHT_BROWSERS_PATH": os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""),
        "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR", ""),
        "TEMP": os.environ.get("TEMP", ""),
    }
    return data


@router.put("")
async def update_settings(payload: SettingsUpdate, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    updates = payload.model_dump(exclude_none=True)

    async with session_factory() as session:
        for k, v in updates.items():
            if k not in MUTABLE_SETTING_KEYS:
                continue
            setattr(settings, k, v)
            existing = await session.get(SystemSetting, k)
            str_val = "true" if v is True else "false" if v is False else str(v)
            if existing:
                existing.value = str_val
            else:
                session.add(SystemSetting(key=k, value=str_val))
        await session.commit()

    return await get_all_settings(request)


@router.post("/test-proxy")
async def test_proxy(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    proxy = settings.proxy_url.strip()
    if not proxy:
        return {"ok": False, "message": "未配置代理地址"}
    try:
        async with httpx.AsyncClient(proxy=proxy, timeout=8.0) as client:
            resp = await client.get("https://www.youtube.com/generate_204")
            return {
                "ok": resp.status_code in (200, 204),
                "status_code": resp.status_code,
                "message": f"代理 {proxy} 连通 YouTube 正常 (HTTP {resp.status_code})",
            }
    except Exception as exc:
        return {
            "ok": False,
            "message": f"代理 {proxy} 不可达，请确认 Clash Verge 已启动且端口正确：{exc}",
        }


@router.post("/cleanup-raw")
async def cleanup_raw(request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    removed = 0
    if settings.raw_dir.exists():
        for p in settings.raw_dir.iterdir():
            try:
                if p.is_file():
                    p.unlink()
                    removed += 1
                elif p.is_dir():
                    shutil.rmtree(p)
                    removed += 1
            except OSError:
                pass
    from app.api.radar import cleanup_preview_cache

    removed += cleanup_preview_cache(settings.cache_dir, max_age_days=None)
    _invalidate_storage_cache()
    return {"ok": True, "removed_items": removed}


@router.post("/upload-cookies")
async def upload_cookies(request: Request, file: UploadFile = File(...)) -> dict[str, Any]:
    settings = request.app.state.settings
    cookies_dir = settings.data_dir / "cookies"
    cookies_dir.mkdir(parents=True, exist_ok=True)
    target = cookies_dir / "youtube_cookies.txt"
    content = await file.read()
    target.write_bytes(content)

    settings.ytdlp_cookies_file = str(target)
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        existing = await session.get(SystemSetting, "ytdlp_cookies_file")
        if existing:
            existing.value = str(target)
        else:
            session.add(SystemSetting(key="ytdlp_cookies_file", value=str(target)))
        await session.commit()

    return {"ok": True, "path": str(target), "size": len(content)}
