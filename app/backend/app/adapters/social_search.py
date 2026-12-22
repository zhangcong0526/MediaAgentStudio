from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.core.config import AppSettings
from app.core.locks import locks


def load_x_cookie_header(cookie_file: Path) -> str:
    """从 Netscape 格式 cookies.txt 解析出可供 twscrape 使用的 Cookie header 字符串。"""
    if not cookie_file.exists():
        return ""
    pairs: list[str] = []
    names: set[str] = set()
    for line in cookie_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("#") or not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) >= 7:
            k, v = parts[5].strip(), parts[6].strip()
            if k and v:
                pairs.append(f"{k}={v}")
                names.add(k)
    if "auth_token" not in names or "ct0" not in names:
        return ""
    return "; ".join(pairs)


async def build_twscrape_api(settings: AppSettings):
    """基于本地 data/cookies/x_cookies.txt 构建/复用 twscrape API（不启动 Chrome、不占浏览器锁）。"""
    cookie_file = settings.data_dir / "cookies" / "x_cookies.txt"
    cookie_header = load_x_cookie_header(cookie_file)
    if not cookie_header:
        return None

    from twscrape import API, AccountsPool

    tw_db = settings.data_dir / "db" / "twscrape_accounts.db"
    tw_db.parent.mkdir(parents=True, exist_ok=True)
    proxy = settings.proxy_url.strip() or None
    pool = AccountsPool(str(tw_db))
    # 每次刷新 local_x，确保使用最新保存的 cookie 与代理
    try:
        await pool.delete_accounts("local_x")
    except Exception:
        pass
    await pool.add_account(
        "local_x",
        "unused",
        "local_x@media-agent.local",
        "unused",
        cookies=cookie_header,
        proxy=proxy,
    )
    return API(pool, proxy=proxy)


async def _search_x_videos_twscrape(
    settings: AppSettings, keyword: str, limit: int = 10, sort_by: str = "relevance"
) -> list[dict[str, Any]]:
    api = await build_twscrape_api(settings)
    if api is None:
        return []

    product = "Latest" if sort_by == "date" else "Top"
    query = f"{keyword.strip()} filter:videos"
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    # 多拉几条以便过滤掉非视频或重复推文
    fetch_cap = max(limit * 3, 20)
    async for tw in api.search(query, limit=fetch_cap, kv={"product": product}):
        tw_id = str(getattr(tw, "id", "") or "")
        if not tw_id or tw_id in seen:
            continue
        media = getattr(tw, "media", None)
        videos = getattr(media, "videos", None) or []
        if not videos:
            continue
        seen.add(tw_id)
        user = getattr(tw, "user", None)
        username = str(getattr(user, "username", "") or "x")
        display = str(getattr(user, "displayname", "") or username)
        v0 = videos[0]
        dur_raw = getattr(v0, "duration", 0) or 0
        # twscrape 返回的 video.duration 通常是毫秒
        duration_sec = int(round(dur_raw / 1000)) if dur_raw > 1000 else int(dur_raw)
        thumb = str(getattr(v0, "thumbnailUrl", "") or "")
        full_url = f"https://x.com/{username}/status/{tw_id}"
        raw_text = str(getattr(tw, "rawContent", "") or "").replace("\n", " ").strip()
        raw_text = re.sub(r"https?://t\.co/\S+", "", raw_text).strip()
        title = raw_text or f"X Video {tw_id}"
        items.append(
            {
                "id": tw_id,
                "webpage_url": full_url,
                "title": title[:200],
                "uploader": display[:120],
                "thumbnail": thumb,
                "duration": duration_sec,
                "view_count": int(getattr(tw, "viewCount", 0) or 0),
                "like_count": int(getattr(tw, "likeCount", 0) or 0),
            }
        )
        if len(items) >= limit:
            break
    return items


async def _open_profile_context(pw, profile_dir, proxy_url: str, headless: bool = True):
    kwargs: dict[str, Any] = {
        "user_data_dir": str(profile_dir),
        "headless": headless,
        "viewport": {"width": 1320, "height": 900},
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if proxy_url.strip():
        kwargs["proxy"] = {"server": proxy_url.strip()}
    try:
        return await pw.chromium.launch_persistent_context(channel="chrome", **kwargs)
    except Exception:
        return await pw.chromium.launch_persistent_context(**kwargs)


def _parse_compact_count(text: str) -> int:
    if not text:
        return 0
    s = text.upper().replace(",", "").strip()
    m = re.search(r"([\d.]+)\s*([KMB]?)", s)
    if not m:
        return 0
    num = float(m.group(1))
    unit = m.group(2)
    mult = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(unit, 1)
    return int(num * mult)


async def search_x_videos(
    settings: AppSettings, keyword: str, limit: int = 10, sort_by: str = "relevance"
) -> list[dict[str, Any]]:
    """优先使用 twscrape 直连 X GraphQL（补齐播放量/时长，不冷启动 Chrome），失败时平滑回退 Patchright。"""
    try:
        tw_items = await _search_x_videos_twscrape(settings, keyword, limit=limit, sort_by=sort_by)
        if tw_items:
            return tw_items
    except Exception:
        pass

    profile_dir = settings.profiles_dir / "source_x"
    if not profile_dir.exists():
        raise RuntimeError("请先在「账号矩阵 → 海外采集渠道」登录 X 账号后再搜索 X 视频")

    kw = keyword.strip()
    tab = "live" if sort_by == "date" else "top"
    url = f"https://x.com/search?q={quote(kw + ' filter:videos')}&src=typed_query&f={tab}"

    from patchright.async_api import async_playwright

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    async with locks.browser_lock:
        async with async_playwright() as pw:
            ctx = await _open_profile_context(pw, profile_dir, settings.proxy_url, headless=True)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                if "/login" in page.url or "/i/flow/login" in page.url:
                    raise RuntimeError("X 登录态已过期，请前往「账号矩阵 → 海外采集渠道」重新登录 X")
                try:
                    await page.wait_for_selector("article[data-testid='tweet']", timeout=14000)
                except Exception:
                    pass
                await asyncio.sleep(2.5)

                for _ in range(3):
                    extracted = await page.evaluate(
                        """() => {
                            const out = [];
                            for (const art of document.querySelectorAll('article[data-testid="tweet"]')) {
                                const timeEl = art.querySelector('time');
                                const linkEl = timeEl ? timeEl.closest('a') : null;
                                const href = linkEl ? linkEl.getAttribute('href') : '';
                                if (!href || !href.includes('/status/')) continue;
                                const textEl = art.querySelector('div[data-testid="tweetText"]');
                                const text = textEl ? textEl.innerText.trim() : '';
                                const authorEl = art.querySelector('div[data-testid="User-Name"] span');
                                const author = authorEl ? authorEl.innerText.trim() : '';
                                const videoEl = art.querySelector('video');
                                const imgEl = art.querySelector('div[data-testid="videoPlayer"] img, div[data-testid="tweetPhoto"] img');
                                const thumb = (videoEl && videoEl.getAttribute('poster')) || (imgEl && imgEl.getAttribute('src')) || '';
                                const likeBtn = art.querySelector('button[data-testid="like"], div[data-testid="like"]');
                                const likes = likeBtn ? likeBtn.innerText.trim() : '';
                                out.push({
                                    href,
                                    text,
                                    author,
                                    thumb,
                                    likes,
                                    hasVideo: Boolean(videoEl || art.querySelector('div[data-testid="videoPlayer"]')),
                                });
                            }
                            return out;
                        }"""
                    )
                    for row in extracted:
                        href = str(row.get("href") or "")
                        if not href or href in seen:
                            continue
                        if not row.get("hasVideo"):
                            continue
                        seen.add(href)
                        full_url = href if href.startswith("http") else f"https://x.com{href}"
                        m_id = re.search(r"/status/(\d+)", full_url)
                        ext_id = m_id.group(1) if m_id else str(abs(hash(full_url)))
                        title = str(row.get("text") or "").replace("\n", " ").strip() or f"X Video {ext_id}"
                        items.append(
                            {
                                "id": ext_id,
                                "webpage_url": full_url,
                                "title": title[:200],
                                "uploader": str(row.get("author") or "X Creator"),
                                "thumbnail": str(row.get("thumb") or ""),
                                "duration": 0,
                                "view_count": 0,
                                "like_count": _parse_compact_count(str(row.get("likes") or "")),
                            }
                        )
                        if len(items) >= limit:
                            break
                    if len(items) >= limit:
                        break
                    await page.mouse.wheel(0, 1200)
                    await asyncio.sleep(1.8)
            finally:
                await ctx.close()

    return items[:limit]


async def search_tiktok_videos(
    settings: AppSettings, keyword: str, limit: int = 10
) -> list[dict[str, Any]]:
    """复用已登录的 TikTok Chrome Profile 搜索关键词视频，返回统一视频元数据。"""
    profile_dir = settings.profiles_dir / "source_tiktok"
    if not profile_dir.exists():
        raise RuntimeError("请先在「账号矩阵 → 海外采集渠道」登录 TikTok 账号后再搜索 TikTok 视频")

    kw = keyword.strip()
    url = f"https://www.tiktok.com/search/video?q={quote(kw)}"

    from patchright.async_api import async_playwright

    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    async with locks.browser_lock:
        async with async_playwright() as pw:
            ctx = await _open_profile_context(pw, profile_dir, settings.proxy_url, headless=True)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(4.5)
                try:
                    await page.mouse.wheel(0, 900)
                    await asyncio.sleep(1.8)
                except Exception:
                    pass

                extracted = await page.evaluate(
                    """() => {
                        const out = [];
                        for (const a of document.querySelectorAll('a[href*="/video/"]')) {
                            const href = a.getAttribute('href') || '';
                            if (!href.includes('/video/')) continue;
                            const img = a.querySelector('img');
                            const thumb = img ? (img.getAttribute('src') || '') : '';
                            const alt = img ? (img.getAttribute('alt') || '').trim() : '';
                            const text = (a.innerText || '').replace(/\\n+/g, ' ').trim();
                            out.push({ href, thumb, title: alt || text });
                        }
                        return out;
                    }"""
                )
                for row in extracted:
                    href = str(row.get("href") or "").split("?")[0]
                    if not href or href in seen:
                        continue
                    seen.add(href)
                    full_url = href if href.startswith("http") else f"https://www.tiktok.com{href}"
                    m_id = re.search(r"/video/(\d+)", full_url)
                    m_author = re.search(r"/@([^/]+)/video/", full_url)
                    ext_id = m_id.group(1) if m_id else str(abs(hash(full_url)))
                    author = m_author.group(1) if m_author else "TikTok Creator"
                    title = str(row.get("title") or "").strip() or f"{kw} - @{author}"
                    items.append(
                        {
                            "id": ext_id,
                            "webpage_url": full_url,
                            "title": title[:200],
                            "uploader": f"@{author}",
                            "thumbnail": str(row.get("thumb") or ""),
                            "duration": 0,
                            "view_count": 0,
                            "like_count": 0,
                        }
                    )
                    if len(items) >= limit:
                        break
            finally:
                await ctx.close()

    return items[:limit]
