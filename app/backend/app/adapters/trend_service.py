from __future__ import annotations

import asyncio
import html
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from sqlalchemy import desc, func, select

from app.core.config import AppSettings
from app.core.locks import locks
from app.models.db import get_session_factory
from app.models.entities import TrendKeyword

MAX_TREND_LIMIT = 8
WEIBO_HOT_SEARCH_URL = "https://weibo.com/ajax/side/hotSearch"
DOUYIN_HOT_SEARCH_URLS = (
    "https://www.iesdouyin.com/web/api/v2/hotsearch/billboard/word/",
    "https://www.douyin.com/aweme/v1/web/hot/search/list/",
)
ALLOWED_TREND_PLATFORMS = {"weibo", "douyin", "x"}
_DOUYIN_LABEL_MAP = {1: "热", 2: "新", 3: "爆", 4: "沸", 5: "荐"}


def _format_weibo_num(num: int) -> str:
    if num >= 10_000:
        return f"{num / 10_000:.1f}万"
    return str(num)


async def fetch_and_store_douyin_trends(settings: AppSettings, max_items: int = 36) -> int:
    """直连抖音公开热榜 JSON（不走海外代理），抓取中文实时热门话题与热度。"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
        "Referer": "https://www.douyin.com/",
    }
    raw_list: list[dict[str, Any]] = []
    last_err = ""
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        for url in DOUYIN_HOT_SEARCH_URLS:
            try:
                resp = await client.get(url, headers=headers)
                if resp.status_code != 200:
                    last_err = f"HTTP {resp.status_code}"
                    continue
                payload = resp.json()
                wl = (payload.get("data") or {}).get("word_list") or payload.get("word_list") or []
                if isinstance(wl, list) and wl:
                    raw_list = wl
                    break
            except Exception as exc:
                last_err = str(exc)

    if not raw_list:
        raise RuntimeError(f"抖音热榜拉取失败：{last_err or '返回为空'}")

    entries: list[dict[str, str]] = []
    for item in raw_list:
        word = str(item.get("word") or "").strip()
        if not word:
            continue
        hot_val = int(item.get("hot_value") or 0)
        label_code = int(item.get("label") or 0)
        label_text = _DOUYIN_LABEL_MAP.get(label_code, "")
        entries.append(
            {
                "keyword": word[:100],
                "platform": "douyin",
                "source": "抖音热榜",
                "traffic": _format_weibo_num(hot_val) if hot_val else "",
                "summary": f"{label_text} · 抖音实时热点" if label_text else "抖音实时热点",
            }
        )
        if len(entries) >= max_items:
            break
    if not entries:
        raise RuntimeError("抖音热榜返回为空")
    return await _upsert_trend_entries(settings, entries)


async def fetch_and_store_weibo_trends(settings: AppSettings, max_items: int = 36) -> int:
    """直连微博热搜公开 JSON（不走海外代理），抓取中文实时热门话题短句与热度。"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://weibo.com/",
    }
    async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
        resp = await client.get(WEIBO_HOT_SEARCH_URL, headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"微博热搜接口返回 HTTP {resp.status_code}")
        raw_list = resp.json().get("data", {}).get("realtime", [])

    entries: list[dict[str, str]] = []
    for item in raw_list:
        if item.get("is_ad"):
            continue
        word = str(item.get("word") or item.get("note") or "").strip()
        if not word:
            continue
        num = int(item.get("num") or 0)
        label = str(item.get("label_name") or "").strip()
        category = str(item.get("category") or "").strip()
        summary_parts = [p for p in (label, category) if p]
        entries.append(
            {
                "keyword": word[:100],
                "platform": "weibo",
                "source": "微博热搜",
                "traffic": _format_weibo_num(num) if num else "",
                "summary": " · ".join(summary_parts) if summary_parts else "微博实时热搜",
            }
        )
        if len(entries) >= max_items:
            break
    if not entries:
        raise RuntimeError("微博热搜返回为空")
    return await _upsert_trend_entries(settings, entries)


def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _parse_traffic_num(traffic: str) -> int:
    if not traffic:
        return 0
    s = traffic.upper().replace(",", "").replace("+", "").strip()
    if "万" in s:
        m_w = re.search(r"([\d.]+)", s)
        return int(float(m_w.group(1)) * 10_000) if m_w else 0
    m = re.search(r"([\d.]+)\s*([KMB]?)", s)
    if not m:
        return 0
    num = float(m.group(1))
    unit = m.group(2)
    if unit == "K":
        return int(num * 1_000)
    if unit == "M":
        return int(num * 1_000_000)
    if unit == "B":
        return int(num * 1_000_000_000)
    return int(num)


def _parse_google_trends_rss(xml_text: str, geo: str = "US") -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    root = ET.fromstring(xml_text)
    ns = {"ht": "https://trends.google.com/trending/rss"}
    for item in root.findall("./channel/item"):
        title_el = item.find("title")
        traffic_el = item.find("ht:approx_traffic", ns)
        news_title_el = item.find(".//ht:news_item_title", ns)
        kw = (title_el.text or "").strip() if title_el is not None else ""
        if not kw:
            continue
        traffic = (traffic_el.text or "").strip() if traffic_el is not None else ""
        raw_summary = (news_title_el.text or "").strip() if news_title_el is not None else ""
        summary = html.unescape(raw_summary)[:160]
        items.append(
            {
                "keyword": kw[:100],
                "platform": "youtube",
                "source": f"Google Trends ({geo})",
                "traffic": traffic[:28],
                "summary": summary,
            }
        )
    return items


async def _upsert_trend_entries(settings: AppSettings, entries: list[dict[str, str]]) -> int:
    today = _today_str()
    sf = get_session_factory(settings.db_url)
    saved = 0
    async with sf() as session:
        for e in entries:
            existing = (
                await session.execute(
                    select(TrendKeyword).where(
                        TrendKeyword.keyword == e["keyword"],
                        TrendKeyword.platform == e["platform"],
                        TrendKeyword.period_date == today,
                        TrendKeyword.source == e["source"],
                    )
                )
            ).scalar_one_or_none()
            if existing:
                if e.get("traffic"):
                    existing.traffic = e["traffic"]
                if e.get("summary"):
                    existing.summary = e["summary"]
            else:
                session.add(
                    TrendKeyword(
                        keyword=e["keyword"],
                        platform=e["platform"],
                        source=e["source"],
                        traffic=e.get("traffic", ""),
                        summary=e.get("summary", ""),
                        period_date=today,
                        hit_count=1,
                    )
                )
                saved += 1
        await session.commit()
    return saved


async def fetch_and_store_daily_trends(
    settings: AppSettings, geo: str = "US", max_items: int = 24
) -> int:
    # 已下线 Google Trends / YouTube 热点订阅，仅保留微博、抖音、X
    return 0


async def _translate_x_topics_to_zh(settings: AppSettings, topics: list[str]) -> list[str]:
    """批量调用当前 LLM 将 X 英文热点标题翻译为自然简练的中文话题描述（12~26 字）。"""
    if not topics:
        return []
    try:
        from app.adapters.llm_providers import build_llm_provider

        llm = build_llm_provider(settings)
        numbered = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(topics))
        out = await llm.generate_text(
            "你是中文科技与国际热点编辑。请把下面的英文 X 热点标题逐条翻译成简短、自然、信息明确的中文话题描述（每条 10~26 字）。严格按相同编号每行一条输出，格式：`1. 中文描述`，不要任何多余解释。",
            numbered,
        )
        mapping: dict[int, str] = {}
        for line in out.splitlines():
            m = re.match(r"^\s*(\d+)[.、:：\)]\s*(.+?)\s*$", line)
            if m:
                mapping[int(m.group(1))] = m.group(2).strip()[:120]
        return [mapping.get(i + 1, "") for i in range(len(topics))]
    except Exception:
        return [""] * len(topics)


async def fetch_and_store_x_trends(settings: AppSettings, max_items: int = 24) -> int:
    """优先使用 twscrape 直连合并 X news/entertainment/sport 三大频道完整事件标题（支持多批轮换），并批量翻译为中文具体话题描述。"""
    entries: list[dict[str, str]] = []
    seen_kw: set[str] = set()

    # 1. 主路径：twscrape 并行/顺序拉取 news + entertainment + sport（均为完整新闻事件标题）
    try:
        from app.adapters.social_search import build_twscrape_api

        api = await build_twscrape_api(settings)
        if api is not None:
            for tid in ("news", "entertainment", "sport"):
                try:
                    async for t in api.trends(tid, limit=12):
                        topic = str(getattr(t, "name", "") or "").strip()
                        key = topic.lower()
                        if not topic or key in seen_kw:
                            continue
                        seen_kw.add(key)
                        meta_desc = str(getattr(t, "meta_description", "") or "").strip()
                        entries.append(
                            {
                                "keyword": topic[:100],
                                "platform": "x",
                                "source": "X News",
                                "traffic": meta_desc[:28],
                                "summary": "",
                            }
                        )
                        if len(entries) >= max_items:
                            break
                except Exception:
                    continue
                if len(entries) >= max_items:
                    break
            # 若三个完整事件频道全空，才兜底 trending
            if not entries:
                async for t in api.trends("trending", limit=min(12, max_items)):
                    topic = str(getattr(t, "name", "") or "").strip()
                    if not topic or topic.lower() in seen_kw:
                        continue
                    seen_kw.add(topic.lower())
                    entries.append(
                        {
                            "keyword": topic[:100],
                            "platform": "x",
                            "source": "X Trending",
                            "traffic": "",
                            "summary": "",
                        }
                    )
    except Exception:
        entries = []

    # 2. 兜底路径：Patchright 打开已登录 Profile
    if not entries:
        profile_dir = settings.profiles_dir / "source_x"
        if not profile_dir.exists():
            raise RuntimeError("请先在「账号矩阵」登录 X 账号后再刷新 X 热榜")

        from patchright.async_api import async_playwright

        async with locks.browser_lock:
            async with async_playwright() as pw:
                kwargs: dict[str, Any] = {
                    "user_data_dir": str(profile_dir),
                    "headless": True,
                    "viewport": {"width": 1280, "height": 900},
                    "args": ["--disable-blink-features=AutomationControlled"],
                }
                if settings.proxy_url.strip():
                    kwargs["proxy"] = {"server": settings.proxy_url.strip()}
                try:
                    ctx = await pw.chromium.launch_persistent_context(channel="chrome", **kwargs)
                except Exception:
                    ctx = await pw.chromium.launch_persistent_context(**kwargs)
                try:
                    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                    await page.goto(
                        "https://x.com/explore/tabs/news",
                        wait_until="domcontentloaded",
                        timeout=30000,
                    )
                    if "/login" in page.url or "/i/flow/login" in page.url:
                        raise RuntimeError("X 登录态已过期，请前往「账号矩阵」重新登录 X")
                    try:
                        await page.wait_for_selector("div[data-testid='trend']", timeout=12000)
                    except Exception:
                        pass
                    await asyncio.sleep(2.0)
                    raw_cells = await page.locator("div[data-testid='trend']").all_inner_texts()
                    for text in raw_cells[: max_items * 2]:
                        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
                        cleaned = [ln for ln in lines if ln not in ("·", "•", "|") and not ln.isdigit()]
                        if not cleaned:
                            continue
                        traffic = next(
                            (ln for ln in cleaned if re.search(r"\bposts?\b|帖", ln, re.IGNORECASE)),
                            "",
                        )
                        category = next(
                            (ln for ln in cleaned if "trending" in ln.lower() or "趋势" in ln),
                            "",
                        )
                        candidates = [ln for ln in cleaned if ln != traffic and ln != category]
                        if not candidates:
                            continue
                        topic = max(candidates, key=len)
                        entries.append(
                            {
                                "keyword": topic[:100],
                                "platform": "x",
                                "source": "X News",
                                "traffic": traffic[:28],
                                "summary": category[:120],
                            }
                        )
                        if len(entries) >= max_items:
                            break
                finally:
                    await ctx.close()

    if not entries:
        raise RuntimeError("未从 X 解析到热点话题（请检查代理或重新登录 X）")

    # 3. 批量翻译为中文具体话题描述存入 summary，keyword 保留原始英文词方便精准搜片
    zh_list = await _translate_x_topics_to_zh(settings, [e["keyword"] for e in entries])
    for e, zh in zip(entries, zh_list):
        if zh:
            e["summary"] = zh

    return await _upsert_trend_entries(settings, entries)


async def record_user_keyword(settings: AppSettings, keyword: str, platform: str = "x") -> None:
    kw = keyword.strip()
    plat = (platform or "").lower()
    # 仅允许微博 / 抖音 / X 参与热点订阅沉淀
    if not kw or plat not in ALLOWED_TREND_PLATFORMS:
        return
    today = _today_str()
    sf = get_session_factory(settings.db_url)
    async with sf() as session:
        existing = (
            await session.execute(
                select(TrendKeyword).where(
                    TrendKeyword.keyword == kw,
                    TrendKeyword.platform == plat,
                    TrendKeyword.period_date == today,
                    TrendKeyword.source == "用户检索",
                )
            )
        ).scalar_one_or_none()
        if existing:
            existing.hit_count += 1
        else:
            session.add(
                TrendKeyword(
                    keyword=kw[:100],
                    platform=plat,
                    source="用户检索",
                    traffic="",
                    summary="来自你的历史检索沉淀",
                    period_date=today,
                    hit_count=1,
                )
            )
        await session.commit()


async def get_trends(
    settings: AppSettings,
    period: str = "daily",
    region: str = "US",
    limit: int = 6,
    refresh: bool = False,
    platform: str = "weibo",
    offset: int = 0,
) -> dict[str, Any]:
    capped = max(1, min(MAX_TREND_LIMIT, int(limit)))
    p = period if period in ("daily", "weekly", "monthly") else "daily"
    plat = (platform or "weibo").lower()
    today = _today_str()
    error = ""

    if plat not in ALLOWED_TREND_PLATFORMS:
        return {
            "platform": plat,
            "period": p,
            "region": region.upper(),
            "limit": capped,
            "offset": 0,
            "total": 0,
            "items": [],
            "error": f"{plat} 不参与热点订阅（仅支持国内微博/抖音与海外 X）",
        }

    if refresh:
        try:
            if plat == "weibo":
                await fetch_and_store_weibo_trends(settings)
            elif plat == "douyin":
                await fetch_and_store_douyin_trends(settings)
            elif plat == "x":
                await fetch_and_store_x_trends(settings)
        except Exception as exc:
            error = str(exc)

    sf = get_session_factory(settings.db_url)
    if p == "daily":
        async with sf() as session:
            rows = (
                await session.execute(
                    select(TrendKeyword)
                    .where(TrendKeyword.period_date == today, TrendKeyword.platform == plat)
                    .order_by(desc(TrendKeyword.hit_count), TrendKeyword.id)
                    .limit(60)
                )
            ).scalars().all()
        if plat == "x":
            rows = [r for r in rows if r.source == "X News"]
        if not rows and not refresh and plat in ("weibo", "douyin", "x"):
            try:
                if plat == "weibo":
                    await fetch_and_store_weibo_trends(settings)
                elif plat == "douyin":
                    await fetch_and_store_douyin_trends(settings)
                else:
                    await fetch_and_store_x_trends(settings)
            except Exception as exc:
                error = str(exc)
            async with sf() as session:
                rows = (
                    await session.execute(
                        select(TrendKeyword)
                        .where(TrendKeyword.period_date == today, TrendKeyword.platform == plat)
                        .order_by(desc(TrendKeyword.hit_count), TrendKeyword.id)
                        .limit(60)
                    )
                ).scalars().all()
            if plat == "x":
                news_rows = [r for r in rows if r.source == "X News"]
                if news_rows:
                    rows = news_rows
        raw_items = [
            {
                "keyword": r.keyword,
                "platform": r.platform,
                "source": r.source,
                "traffic": r.traffic,
                "summary": r.summary or "",
                "hits": r.hit_count,
                "score_val": _parse_traffic_num(r.traffic) or r.hit_count * 100,
            }
            for r in rows
        ]
    else:
        days = 7 if p == "weekly" else 30
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
        async with sf() as session:
            agg_rows = (
                await session.execute(
                    select(
                        TrendKeyword.keyword,
                        TrendKeyword.platform,
                        TrendKeyword.source,
                        func.max(TrendKeyword.traffic).label("traffic"),
                        func.max(TrendKeyword.summary).label("summary"),
                        func.sum(TrendKeyword.hit_count).label("hits"),
                    )
                    .where(TrendKeyword.period_date >= since, TrendKeyword.platform == plat)
                    .group_by(TrendKeyword.keyword, TrendKeyword.platform, TrendKeyword.source)
                    .order_by(desc("hits"), desc(func.max(TrendKeyword.period_date)))
                    .limit(60)
                )
            ).all()
        raw_items = [
            {
                "keyword": r.keyword,
                "platform": r.platform,
                "source": r.source,
                "traffic": r.traffic or "",
                "summary": r.summary or "",
                "hits": int(r.hits or 1),
                "score_val": _parse_traffic_num(r.traffic or "") or int(r.hits or 1) * 100,
            }
            for r in agg_rows
        ]

    # 按热度值排序并支持分页轮换「换一批」，保留真实全榜排名 rank
    raw_items.sort(key=lambda x: (x["score_val"], x["hits"]), reverse=True)
    total = len(raw_items)
    max_val = max((x["score_val"] for x in raw_items), default=1) or 1
    safe_offset = (max(0, int(offset)) % total) if total > 0 else 0
    if safe_offset >= total:
        safe_offset = 0
    top_items = raw_items[safe_offset : safe_offset + capped]
    for i, x in enumerate(top_items):
        x["rank"] = safe_offset + i + 1
        x["score_pct"] = max(18, min(100, round(x["score_val"] / max_val * 100)))

    return {
        "platform": plat,
        "period": p,
        "region": region.upper(),
        "limit": capped,
        "offset": safe_offset,
        "total": total,
        "items": top_items,
        "error": error,
    }
