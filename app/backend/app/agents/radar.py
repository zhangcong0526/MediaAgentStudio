from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.adapters.source_base import SourceAdapter
from app.adapters.youtube_source import (
    YouTubeSourceAdapter,
    _pick_thumbnail,
    compute_heat_score,
    detect_platform,
    normalize_channel_input,
)
from app.core.config import AppSettings
from app.models.db import get_session_factory
from app.models.entities import SourceChannel, SourceVideo


class RadarAgent:
    """选题雷达 Agent：负责监控海外频道、单链导入、热度评分与原片下载。"""

    def __init__(self, settings: AppSettings, adapter: SourceAdapter | None = None) -> None:
        self.settings = settings
        self._custom_adapter = adapter

    @property
    def adapter(self) -> SourceAdapter:
        if self._custom_adapter is not None:
            return self._custom_adapter
        return YouTubeSourceAdapter(
            proxy_url=self.settings.proxy_url,
            cookies_browser=self.settings.ytdlp_cookies_browser,
            cookies_file=self.settings.ytdlp_cookies_file,
            cookies_dir=self.settings.data_dir / "cookies",
        )

    async def import_single_url(self, url: str, channel_id: int | None = None) -> SourceVideo:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            existing = (
                await session.execute(select(SourceVideo).where(SourceVideo.url == url))
            ).scalar_one_or_none()
            if existing:
                return existing

        meta = await self.adapter.probe_url(url)
        canonical_url = meta.get("webpage_url") or url
        ext_id = str(meta.get("id") or abs(hash(canonical_url)))
        platform = detect_platform(canonical_url)
        heat = compute_heat_score(
            meta.get("view_count") or 0,
            meta.get("like_count") or 0,
            meta.get("duration") or 0,
        )

        async with session_factory() as session:
            existing = (
                await session.execute(select(SourceVideo).where(SourceVideo.url == canonical_url))
            ).scalar_one_or_none()
            if existing:
                return existing

            video = SourceVideo(
                channel_id=channel_id,
                platform=platform,
                external_id=ext_id,
                url=canonical_url,
                title=str(meta.get("title") or "Untitled Video")[:500],
                author=str(meta.get("uploader") or meta.get("channel") or "")[:120],
                thumbnail_url=str(meta.get("thumbnail") or "")[:1000],
                duration_sec=int(meta.get("duration") or 0),
                view_count=int(meta.get("view_count") or 0),
                like_count=int(meta.get("like_count") or 0),
                heat_score=heat,
                published_at=str(meta.get("upload_date") or ""),
            )
            session.add(video)
            await session.commit()
            await session.refresh(video)
            return video

    async def _upsert_entries(
        self,
        entries: list[dict[str, Any]],
        default_platform: str = "youtube",
        channel_id: int | None = None,
        fallback_author: str = "",
    ) -> tuple[int, list[int]]:
        session_factory = get_session_factory(self.settings.db_url)
        discovered = 0
        matched_ids: list[int] = []
        async with session_factory() as session:
            for item in entries:
                ext_id = str(item.get("id") or "")
                v_url = str(item.get("webpage_url") or item.get("url") or "").strip()
                if v_url and not v_url.startswith("http") and default_platform == "youtube":
                    v_url = f"https://www.youtube.com/watch?v={v_url}"
                if not v_url and ext_id and default_platform == "youtube":
                    v_url = f"https://www.youtube.com/watch?v={ext_id}"
                if not v_url:
                    continue
                exists = (
                    await session.execute(select(SourceVideo).where(SourceVideo.url == v_url))
                ).scalar_one_or_none()
                if exists:
                    matched_ids.append(exists.id)
                    continue
                platform = detect_platform(v_url) if v_url.startswith("http") else default_platform
                heat = compute_heat_score(
                    item.get("view_count") or 0,
                    item.get("like_count") or 0,
                    item.get("duration") or 0,
                )
                v = SourceVideo(
                    channel_id=channel_id,
                    platform=platform,
                    external_id=ext_id or str(abs(hash(v_url))),
                    url=v_url,
                    title=str(item.get("title") or "Untitled")[:500],
                    author=str(item.get("uploader") or item.get("channel") or fallback_author)[:120],
                    thumbnail_url=_pick_thumbnail(item, ext_id, platform)[:1000],
                    duration_sec=int(item.get("duration") or 0),
                    view_count=int(item.get("view_count") or 0),
                    like_count=int(item.get("like_count") or 0),
                    heat_score=heat,
                    published_at=str(item.get("upload_date") or ""),
                )
                session.add(v)
                await session.flush()
                matched_ids.append(v.id)
                discovered += 1
            await session.commit()
        return discovered, matched_ids

    async def search_and_save(
        self, keyword: str, limit: int = 10, sort_by: str = "relevance", platform: str = "youtube"
    ) -> dict[str, Any]:
        plat = (platform or "youtube").lower()
        if plat == "youtube":
            entries = await self.adapter.search_videos(keyword, limit=limit, sort_by=sort_by)
        elif plat == "x":
            from app.adapters.social_search import search_x_videos

            entries = await search_x_videos(self.settings, keyword, limit=limit, sort_by=sort_by)
        elif plat == "tiktok":
            from app.adapters.social_search import search_tiktok_videos

            entries = await search_tiktok_videos(self.settings, keyword, limit=limit)
        else:
            raise ValueError(
                f"{plat} 暂不支持关键词直搜（请先在「账号矩阵」登录或改用「账号名 / 链接」模式）"
            )
        new_count, matched_ids = await self._upsert_entries(entries, default_platform=plat)
        return {
            "platform": plat,
            "keyword": keyword,
            "total_found": len(entries),
            "new_videos": new_count,
            "video_ids": matched_ids,
        }

    async def fetch_channel_and_save(
        self,
        channel_input: str,
        limit: int = 8,
        save_to_monitor: bool = False,
        platform: str = "youtube",
    ) -> dict[str, Any]:
        normalized_url = normalize_channel_input(channel_input, platform=platform)
        detected = detect_platform(normalized_url)
        entries = await self.adapter.fetch_channel_videos(normalized_url, limit=limit)
        display_name = channel_input.strip().lstrip("@")
        if display_name.startswith("http"):
            parts = [p for p in normalized_url.rstrip("/").split("/") if p]
            display_name = (parts[-2] if parts[-1] in ("videos", "shorts", "streams") and len(parts) >= 2 else parts[-1]).lstrip("@") or "频道博主"

        channel_id: int | None = None
        if save_to_monitor:
            session_factory = get_session_factory(self.settings.db_url)
            async with session_factory() as session:
                existing = (
                    await session.execute(select(SourceChannel).where(SourceChannel.url == normalized_url))
                ).scalar_one_or_none()
                if existing:
                    channel_id = existing.id
                    existing.last_scanned_at = datetime.now(timezone.utc)
                else:
                    ch = SourceChannel(
                        platform=detected,
                        name=display_name[:120],
                        url=normalized_url,
                        last_scanned_at=datetime.now(timezone.utc),
                    )
                    session.add(ch)
                    await session.flush()
                    channel_id = ch.id
                await session.commit()

        new_count, matched_ids = await self._upsert_entries(
            entries,
            default_platform=detected,
            channel_id=channel_id,
            fallback_author=display_name,
        )
        return {
            "platform": detected,
            "channel_url": normalized_url,
            "channel_name": display_name,
            "total_found": len(entries),
            "new_videos": new_count,
            "monitored": save_to_monitor,
            "video_ids": matched_ids,
        }

    async def scan_channels(self, limit_per_channel: int = 6) -> dict[str, Any]:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            channels = (
                await session.execute(select(SourceChannel).where(SourceChannel.enabled.is_(True)))
            ).scalars().all()

        discovered = 0
        errors: list[str] = []
        for ch in channels:
            try:
                entries = await self.adapter.fetch_channel_videos(ch.url, limit=limit_per_channel)
                added, _ = await self._upsert_entries(
                    entries,
                    default_platform=ch.platform,
                    channel_id=ch.id,
                    fallback_author=ch.name,
                )
                discovered += added
                async with session_factory() as session:
                    db_ch = await session.get(SourceChannel, ch.id)
                    if db_ch:
                        db_ch.last_scanned_at = datetime.now(timezone.utc)
                    await session.commit()
            except Exception as exc:
                errors.append(f"{ch.name}: {exc}")

        return {"channels_scanned": len(channels), "new_videos": discovered, "errors": errors}

    async def download_source(self, video_id: int) -> Path:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            video = await session.get(SourceVideo, video_id)
            if not video:
                raise ValueError(f"视频不存在：id={video_id}")
            if video.raw_video_path and Path(video.raw_video_path).exists():
                return Path(video.raw_video_path)
            url, ext_id = video.url, video.external_id

        downloaded = await self.adapter.download_video(url, self.settings.raw_dir, ext_id)
        async with session_factory() as session:
            video = await session.get(SourceVideo, video_id)
            if video:
                video.raw_video_path = str(downloaded)
                await session.commit()
        return downloaded
