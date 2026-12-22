from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.locks import locks

SOURCE_PLATFORMS: dict[str, dict[str, Any]] = {
    "youtube": {
        "label": "YouTube",
        "login_url": "https://www.youtube.com/",
        "cookie_domains": ("youtube.com", "google.com"),
        "auth_cookies": ("SID", "SAPISID", "__Secure-3PSID", "LOGIN_INFO"),
    },
    "tiktok": {
        "label": "TikTok",
        "login_url": "https://www.tiktok.com/login",
        "cookie_domains": ("tiktok.com",),
        "auth_cookies": ("sessionid", "sessionid_ss", "sid_tt"),
    },
    "x": {
        "label": "X / Twitter",
        "login_url": "https://x.com/i/flow/login",
        "cookie_domains": ("x.com", "twitter.com"),
        "auth_cookies": ("auth_token", "ct0"),
    },
}


def cookies_to_netscape(cookies: list[dict[str, Any]]) -> str:
    """将 Playwright context.cookies() 转换为标准 Netscape cookies.txt 格式供 yt-dlp 直接读取。"""
    lines = [
        "# Netscape HTTP Cookie File",
        "# Generated automatically by MediaAgent Studio",
        "",
    ]
    for c in cookies:
        domain = str(c.get("domain") or "").strip()
        if not domain:
            continue
        include_sub = "TRUE" if domain.startswith(".") else "FALSE"
        path = str(c.get("path") or "/")
        secure = "TRUE" if c.get("secure") else "FALSE"
        expires = int(float(c.get("expires") or 0))
        if expires < 0:
            expires = 0
        name = str(c.get("name") or "")
        value = str(c.get("value") or "")
        lines.append(f"{domain}\t{include_sub}\t{path}\t{secure}\t{expires}\t{name}\t{value}")
    return "\n".join(lines) + "\n"


def _has_auth_cookie(platform: str, cookies: list[dict[str, Any]]) -> bool:
    meta = SOURCE_PLATFORMS[platform]
    auth_names = set(meta["auth_cookies"])
    for c in cookies:
        if c.get("name") in auth_names and str(c.get("value") or "").strip():
            return True
    return False


def _filter_platform_cookies(platform: str, cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    domains = SOURCE_PLATFORMS[platform]["cookie_domains"]
    return [
        c
        for c in cookies
        if any(str(c.get("domain") or "").lstrip(".").endswith(d) for d in domains)
    ]


def count_netscape_cookies(cookie_file: Path) -> int:
    if not cookie_file.exists():
        return 0
    try:
        lines = cookie_file.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return 0
    return sum(1 for ln in lines if ln.strip() and not ln.strip().startswith("#"))


def get_source_auth_status(data_dir: Path) -> list[dict[str, Any]]:
    cookies_dir = data_dir / "cookies"
    profiles_dir = data_dir / "profiles"
    items: list[dict[str, Any]] = []
    for key, meta in SOURCE_PLATFORMS.items():
        cookie_file = cookies_dir / f"{key}_cookies.txt"
        profile_dir = profiles_dir / f"source_{key}"
        cookie_count = count_netscape_cookies(cookie_file)
        updated_at: str | None = None
        if cookie_file.exists():
            ts = cookie_file.stat().st_mtime
            updated_at = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        items.append(
            {
                "platform": key,
                "label": meta["label"],
                "logged_in": cookie_count > 0,
                "cookie_count": cookie_count,
                "cookie_file": str(cookie_file),
                "profile_dir": str(profile_dir),
                "updated_at": updated_at,
            }
        )
    return items


async def _launch_source_browser(pw, profile_dir: Path, proxy_url: str, headless: bool):
    profile_dir.mkdir(parents=True, exist_ok=True)
    kwargs: dict[str, Any] = {
        "user_data_dir": str(profile_dir),
        "headless": headless,
        "viewport": {"width": 1320, "height": 860},
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if proxy_url.strip():
        kwargs["proxy"] = {"server": proxy_url.strip()}
    try:
        return await pw.chromium.launch_persistent_context(channel="chrome", **kwargs)
    except Exception:
        return await pw.chromium.launch_persistent_context(**kwargs)


class SourceAuthManager:
    """管理 YouTube / TikTok / X / Instagram 持久化登录态，并自动导出供 yt-dlp 免二次登录使用的 cookies.txt。"""

    def __init__(self, data_dir: Path, proxy_url: str) -> None:
        self.data_dir = data_dir
        self.proxy_url = proxy_url
        self.cookies_dir = data_dir / "cookies"
        self.profiles_dir = data_dir / "profiles"
        self.cookies_dir.mkdir(parents=True, exist_ok=True)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)

    def _export_cookies(self, platform: str, cookies: list[dict[str, Any]]) -> Path:
        filtered = _filter_platform_cookies(platform, cookies)
        target = self.cookies_dir / f"{platform}_cookies.txt"
        target.write_text(cookies_to_netscape(filtered), encoding="utf-8")
        return target

    async def open_login_and_capture(self, platform: str, timeout_sec: int = 240) -> dict[str, Any]:
        if platform not in SOURCE_PLATFORMS:
            raise ValueError(f"不支持的采集平台：{platform}")
        meta = SOURCE_PLATFORMS[platform]
        profile_dir = self.profiles_dir / f"source_{platform}"

        from patchright.async_api import async_playwright

        async with locks.browser_lock:
            async with async_playwright() as pw:
                ctx = await _launch_source_browser(pw, profile_dir, self.proxy_url, headless=False)
                captured = False
                cookie_count = 0
                try:
                    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                    await page.goto(meta["login_url"], wait_until="domcontentloaded", timeout=30000)

                    deadline = time.monotonic() + timeout_sec
                    while time.monotonic() < deadline:
                        if page.is_closed():
                            break
                        try:
                            cookies = await ctx.cookies()
                        except Exception:
                            break
                        if _has_auth_cookie(platform, cookies):
                            # 等待 2.5 秒确保子域 Cookie 全部写入
                            await asyncio.sleep(2.5)
                            try:
                                cookies = await ctx.cookies()
                            except Exception:
                                pass
                            path = self._export_cookies(platform, cookies)
                            cookie_count = count_netscape_cookies(path)
                            captured = True
                            break
                        await asyncio.sleep(2.0)

                    if not captured:
                        # 用户手动关闭窗口或超时前，仍尝试导出已有 Cookie（若存在认证 Cookie）
                        try:
                            cookies = await ctx.cookies()
                            if _has_auth_cookie(platform, cookies):
                                path = self._export_cookies(platform, cookies)
                                cookie_count = count_netscape_cookies(path)
                                captured = True
                        except Exception:
                            pass
                finally:
                    try:
                        await ctx.close()
                    except Exception:
                        pass

        return {"ok": captured, "platform": platform, "cookie_count": cookie_count}

    async def check_and_refresh(self, platform: str) -> dict[str, Any]:
        if platform not in SOURCE_PLATFORMS:
            raise ValueError(f"不支持的采集平台：{platform}")
        meta = SOURCE_PLATFORMS[platform]
        profile_dir = self.profiles_dir / f"source_{platform}"
        cookie_file = self.cookies_dir / f"{platform}_cookies.txt"

        if not profile_dir.exists():
            # 若没有 Profile，但用户手动上传过 cookies.txt，仍视为已配置
            cnt = count_netscape_cookies(cookie_file)
            return {"ok": cnt > 0, "platform": platform, "cookie_count": cnt}

        from patchright.async_api import async_playwright

        async with locks.browser_lock:
            async with async_playwright() as pw:
                ctx = await _launch_source_browser(pw, profile_dir, self.proxy_url, headless=True)
                try:
                    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                    await page.goto(meta["login_url"], wait_until="domcontentloaded", timeout=25000)
                    await asyncio.sleep(2.5)
                    cookies = await ctx.cookies()
                    if _has_auth_cookie(platform, cookies):
                        path = self._export_cookies(platform, cookies)
                        return {
                            "ok": True,
                            "platform": platform,
                            "cookie_count": count_netscape_cookies(path),
                        }
                    cnt = count_netscape_cookies(cookie_file)
                    return {"ok": False, "platform": platform, "cookie_count": cnt}
                except Exception:
                    cnt = count_netscape_cookies(cookie_file)
                    return {"ok": cnt > 0, "platform": platform, "cookie_count": cnt}
                finally:
                    try:
                        await ctx.close()
                    except Exception:
                        pass
