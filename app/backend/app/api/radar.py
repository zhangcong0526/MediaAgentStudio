from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Any
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import desc, select

from app.adapters.trend_service import get_trends, record_user_keyword
from app.adapters.youtube_source import ProxyUnreachableError, YouTubeSourceAdapter, normalize_channel_input
from app.agents.radar import RadarAgent
from app.models.db import get_session_factory
from app.models.entities import CreationTask, SourceChannel, SourceVideo

router = APIRouter(prefix="/api/radar", tags=["radar"])


class ChannelCreate(BaseModel):
    platform: str = "youtube"
    name: str
    url: str
    category: str = "AI科技"


class ImportUrlRequest(BaseModel):
    url: str


class SearchRequest(BaseModel):
    keyword: str
    limit: int = 10
    sort_by: str = "relevance"  # relevance | date
    platform: str = "youtube"


class TranslateQueryRequest(BaseModel):
    topic: str
    platform: str = "youtube"


class ImportChannelRequest(BaseModel):
    channel: str
    limit: int = 8
    save_to_monitor: bool = False
    platform: str = "youtube"


@router.get("/channels")
async def list_channels(request: Request) -> list[dict[str, Any]]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        rows = (await session.execute(select(SourceChannel).order_by(desc(SourceChannel.id)))).scalars().all()
        return [
            {
                "id": r.id,
                "platform": r.platform,
                "name": r.name,
                "url": r.url,
                "category": r.category,
                "enabled": r.enabled,
                "last_scanned_at": r.last_scanned_at.isoformat() if r.last_scanned_at else None,
            }
            for r in rows
        ]


@router.post("/channels")
async def create_channel(payload: ChannelCreate, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    normalized_url = normalize_channel_input(payload.url)
    async with session_factory() as session:
        existing = (
            await session.execute(select(SourceChannel).where(SourceChannel.url == normalized_url))
        ).scalar_one_or_none()
        if existing:
            raise HTTPException(status_code=409, detail="该监控频道已存在")
        ch = SourceChannel(
            platform=payload.platform,
            name=payload.name.strip() or "频道博主",
            url=normalized_url,
            category=payload.category,
        )
        session.add(ch)
        await session.commit()
        await session.refresh(ch)
        return {
            "id": ch.id,
            "platform": ch.platform,
            "name": ch.name,
            "url": ch.url,
            "category": ch.category,
            "enabled": ch.enabled,
        }


@router.delete("/channels/{channel_id}")
async def delete_channel(channel_id: int, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        ch = await session.get(SourceChannel, channel_id)
        if not ch:
            raise HTTPException(status_code=404, detail="频道不存在")
        await session.delete(ch)
        await session.commit()
    return {"ok": True}


@router.post("/scan")
async def scan_now(request: Request) -> dict[str, Any]:
    agent = RadarAgent(settings=request.app.state.settings)
    return await agent.scan_channels()


@router.get("/trends")
async def list_trends(
    request: Request,
    platform: str = "weibo",
    period: str = "daily",
    region: str = "US",
    limit: int = 6,
    offset: int = 0,
    refresh: bool = False,
) -> dict[str, Any]:
    return await get_trends(
        settings=request.app.state.settings,
        platform=platform,
        period=period,
        region=region,
        limit=limit,
        offset=offset,
        refresh=refresh,
    )


@router.post("/translate-query")
async def translate_topic_to_query(payload: TranslateQueryRequest, request: Request) -> dict[str, Any]:
    """将国内中文热点短句智能提炼成适合去海外社媒（YouTube/X/TikTok）搜索的简短英文关键词。"""
    topic = payload.topic.strip()
    if not topic:
        return {"query": "", "translated": False}
    try:
        from app.adapters.llm_providers import build_llm_provider

        llm = build_llm_provider(request.app.state.settings)
        out = await llm.generate_text(
            "你是一个海外视频检索词提炼器。只输出 2~5 个最适合在 YouTube/X/TikTok 搜索相关一手视频素材的英文关键词（不要引号、不要解释、不要多余文字）。",
            f"中文热门话题：{topic}",
        )
        query = out.splitlines()[0].strip().strip('"').strip("'")[:64]
        if query:
            return {"query": query, "translated": True, "original": topic}
    except Exception:
        pass
    return {"query": topic, "translated": False, "original": topic}


@router.post("/search")
async def search_videos(payload: SearchRequest, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    agent = RadarAgent(settings=settings)
    try:
        res = await agent.search_and_save(
            keyword=payload.keyword.strip(),
            limit=payload.limit,
            sort_by=payload.sort_by,
            platform=payload.platform,
        )
        await record_user_keyword(settings, payload.keyword.strip(), platform=payload.platform)
        return res
    except ProxyUnreachableError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"关键词搜索失败：{exc}")


@router.post("/import-channel")
async def import_channel(payload: ImportChannelRequest, request: Request) -> dict[str, Any]:
    agent = RadarAgent(settings=request.app.state.settings)
    try:
        return await agent.fetch_channel_and_save(
            channel_input=payload.channel.strip(),
            limit=payload.limit,
            save_to_monitor=payload.save_to_monitor,
            platform=payload.platform,
        )
    except ProxyUnreachableError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"账号抓取失败：{exc}")


def cleanup_preview_cache(cache_dir: Path, max_age_days: float | None = None) -> int:
    """清理 cache/tmp 下的 preview_*.mp4 缓存；max_age_days=None 时全部清理。"""
    preview_dir = cache_dir / "tmp"
    if not preview_dir.exists():
        return 0
    cutoff = time.time() - max_age_days * 86400 if max_age_days is not None else None
    removed = 0
    for p in preview_dir.glob("preview_*.mp4"):
        try:
            if cutoff is not None and p.stat().st_mtime > cutoff:
                continue
            p.unlink()
            removed += 1
        except OSError:
            pass
    return removed


@router.delete("/videos/clear")
async def clear_unused_videos(request: Request) -> dict[str, Any]:
    """清空尚未创建二创任务的候选视频，保留已被任务引用的素材，并同步删除对应预览缓存。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    removed = 0
    preview_paths: list[Path] = []
    async with session_factory() as session:
        used_ids = set(
            (await session.execute(select(CreationTask.video_id))).scalars().all()
        )
        videos = (await session.execute(select(SourceVideo))).scalars().all()
        for v in videos:
            if v.id not in used_ids:
                _, p = _preview_cache_path(settings.cache_dir, v.platform, v.external_id, v.url)
                preview_paths.append(p)
                await session.delete(v)
                removed += 1
        await session.commit()
    for p in preview_paths:
        try:
            if p.exists():
                p.unlink()
        except OSError:
            pass
    return {"ok": True, "removed": removed}


@router.post("/import-url")
async def import_url(payload: ImportUrlRequest, request: Request) -> dict[str, Any]:
    agent = RadarAgent(settings=request.app.state.settings)
    try:
        v = await agent.import_single_url(payload.url.strip())
    except ProxyUnreachableError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"导入失败：{exc}")
    return {
        "id": v.id,
        "platform": v.platform,
        "external_id": v.external_id,
        "url": v.url,
        "title": v.title,
        "author": v.author,
        "thumbnail_url": v.thumbnail_url,
        "duration_sec": v.duration_sec,
        "view_count": v.view_count,
        "heat_score": v.heat_score,
    }


@router.get("/videos/{video_id}/raw")
async def stream_raw_video(video_id: int, request: Request) -> FileResponse:
    """流式返回本地已下载缓存的原片（FastAPI FileResponse 原生支持 Range 拖动进度条）。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        v = await session.get(SourceVideo, video_id)
        if not v or not v.raw_video_path:
            raise HTTPException(status_code=404, detail="该视频尚未下载到本地缓存")
        p = Path(v.raw_video_path)
        if not p.exists():
            raise HTTPException(status_code=404, detail="本地缓存文件不存在")
    return FileResponse(path=str(p), media_type="video/mp4")


def _preview_cache_key(platform: str, external_id: str, url: str) -> str:
    """生成与数据库自增 id 无关的唯一预览缓存键，避免清空重搜后 id 复用导致串片。"""
    plat = re.sub(r"[^a-zA-Z0-9_-]+", "_", (platform or "video").strip().lower()).strip("_") or "video"
    ext = (external_id or "").strip()
    if ext and len(ext) <= 64 and re.fullmatch(r"[a-zA-Z0-9_-]+", ext):
        return f"{plat}_{ext}"
    digest = hashlib.sha1(f"{plat}:{ext}:{url}".encode("utf-8")).hexdigest()[:16]
    return f"{plat}_{digest}"


def _preview_cache_path(cache_dir: Path, platform: str, external_id: str, url: str) -> tuple[str, Path]:
    key = _preview_cache_key(platform, external_id, url)
    return key, cache_dir / "tmp" / f"preview_{key}.mp4"


@router.post("/videos/{video_id}/preview")
async def prepare_video_preview(video_id: int, request: Request) -> dict[str, Any]:
    """按需使用代理 + 本地已登录 Cookies 拉取 360p 轻量预览流到 cache/tmp，供小窗 <video> 播放。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        v = await session.get(SourceVideo, video_id)
        if not v:
            raise HTTPException(status_code=404, detail="视频不存在")
        if v.raw_video_path and Path(v.raw_video_path).exists():
            return {
                "ok": True,
                "preview_url": f"/api/radar/videos/{video_id}/raw",
                "cached": True,
                "source": "raw",
            }
        url = v.url
        platform = v.platform
        external_id = v.external_id

    preview_dir = settings.cache_dir / "tmp"
    # 顺手淘汰超过 7 天的过期预览缓存，防止长期堆积占盘
    cleanup_preview_cache(settings.cache_dir, max_age_days=7)
    cache_key, preview_file = _preview_cache_path(settings.cache_dir, platform, external_id, url)
    preview_url = f"/api/radar/videos/{video_id}/preview?k={cache_key}"
    if preview_file.exists() and preview_file.stat().st_size > 1024:
        return {
            "ok": True,
            "preview_url": preview_url,
            "cached": True,
            "source": "preview",
        }

    adapter = YouTubeSourceAdapter(
        proxy_url=settings.proxy_url,
        cookies_browser=settings.ytdlp_cookies_browser,
        cookies_file=settings.ytdlp_cookies_file,
        cookies_dir=settings.data_dir / "cookies",
    )
    try:
        out_path = await adapter.download_video(
            url=url,
            output_dir=preview_dir,
            external_id=f"preview_{cache_key}",
            max_height=360,
            timeout=60,
            preview_seconds=30,
        )
        if out_path != preview_file and out_path.exists():
            out_path.replace(preview_file)
    except ProxyUnreachableError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"带登录态预览拉取失败：{exc}")

    return {
        "ok": True,
        "preview_url": preview_url,
        "cached": False,
        "source": "preview",
    }


@router.get("/videos/{video_id}/preview")
async def stream_video_preview(video_id: int, request: Request) -> FileResponse:
    """流式返回轻量预览缓存文件（原生支持 Range 拖动进度条）。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        v = await session.get(SourceVideo, video_id)
        if not v:
            raise HTTPException(status_code=404, detail="视频不存在")
        _, preview_file = _preview_cache_path(settings.cache_dir, v.platform, v.external_id, v.url)
    if not preview_file.exists():
        raise HTTPException(status_code=404, detail="预览缓存尚未生成，请先点击「带登录态预览」")
    return FileResponse(path=str(preview_file), media_type="video/mp4")


@router.get("/videos")
async def list_videos(request: Request, limit: int = 120) -> list[dict[str, Any]]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(SourceVideo).order_by(desc(SourceVideo.heat_score), desc(SourceVideo.id)).limit(limit)
            )
        ).scalars().all()
        return [
            {
                "id": v.id,
                "platform": v.platform,
                "external_id": v.external_id,
                "url": v.url,
                "title": v.title,
                "author": v.author,
                "thumbnail_url": v.thumbnail_url,
                "duration_sec": v.duration_sec,
                "view_count": v.view_count,
                "like_count": v.like_count,
                "heat_score": v.heat_score,
                "raw_video_path": v.raw_video_path,
                "published_at": v.published_at,
                "created_at": v.created_at.isoformat() if v.created_at else None,
            }
            for v in rows
        ]
