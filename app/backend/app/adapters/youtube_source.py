from __future__ import annotations

import asyncio
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


class ProxyUnreachableError(RuntimeError):
    """代理不可达或海外站点连接超时。"""


def compute_heat_score(view_count: int, like_count: int, duration_sec: int) -> float:
    """根据播放量、互动率和短视频友好度计算 0-100 热度分。"""
    views = max(0, int(view_count or 0))
    likes = max(0, int(like_count or 0))
    dur = max(0, int(duration_sec or 0))

    view_score = min(65.0, math.log10(views + 1) * 11.5)
    like_ratio = (likes / views) if views > 0 else 0.0
    engage_score = min(25.0, like_ratio * 350.0)
    # 30s - 600s 最适合二次创作解说
    dur_bonus = 10.0 if 25 <= dur <= 600 else (5.0 if 0 < dur <= 1200 else 2.0)
    return round(min(100.0, view_score + engage_score + dur_bonus), 1)


def detect_platform(url: str) -> str:
    low = url.lower()
    if "youtube.com" in low or "youtu.be" in low:
        return "youtube"
    if "tiktok.com" in low:
        return "tiktok"
    if "x.com" in low or "twitter.com" in low:
        return "x"
    return "other"


def normalize_channel_input(raw: str, platform: str = "youtube") -> str:
    """支持输入博主名（Fireship）、@handle（@OpenAI）或完整频道 URL，按所选平台规范化为可抓取地址。"""
    s = raw.strip()
    if not s:
        raise ValueError("账号名或频道地址不能为空")
    if s.startswith("http://") or s.startswith("https://"):
        if "youtube.com/@" in s and not any(
            s.rstrip("/").endswith(suf) for suf in ("/videos", "/shorts", "/streams")
        ):
            return s.rstrip("/") + "/videos"
        return s
    handle = s.lstrip("@").strip().replace(" ", "")
    plat = (platform or "youtube").lower()
    if plat == "tiktok":
        return f"https://www.tiktok.com/@{handle}"
    if plat in ("x", "twitter"):
        return f"https://x.com/{handle}"
    return f"https://www.youtube.com/@{handle}/videos"


def _pick_thumbnail(item: dict[str, Any], ext_id: str, platform: str) -> str:
    thumb = str(item.get("thumbnail") or "").strip()
    if thumb:
        return thumb
    thumbs = item.get("thumbnails")
    if isinstance(thumbs, list) and thumbs:
        last = thumbs[-1]
        if isinstance(last, dict) and last.get("url"):
            return str(last["url"])
    if platform == "youtube" and ext_id:
        return f"https://i.ytimg.com/vi/{ext_id}/hqdefault.jpg"
    return ""


class YouTubeSourceAdapter:
    """基于 yt-dlp 的多平台海外视频探测与下载适配器（支持 YouTube/TikTok/X/Ins，按平台自动挂载已登录 Cookie）。"""

    def __init__(
        self,
        proxy_url: str = "http://127.0.0.1:7897",
        timeout_sec: int = 45,
        cookies_browser: str = "",
        cookies_file: str = "",
        cookies_dir: Path | None = None,
    ) -> None:
        self.proxy_url = proxy_url.strip()
        self.timeout_sec = timeout_sec
        self.cookies_browser = cookies_browser.strip()
        self.cookies_file = cookies_file.strip()
        self.cookies_dir = cookies_dir

    def _resolve_cookie_file(self, args: list[str]) -> str:
        """按目标 URL 所属平台自动匹配 D 盘已保存的 <platform>_cookies.txt。"""
        if self.cookies_dir and self.cookies_dir.exists():
            joined = " ".join(args).lower()
            platform = "youtube"
            if "tiktok.com" in joined:
                platform = "tiktok"
            elif "x.com" in joined or "twitter.com" in joined:
                platform = "x"
            plat_file = self.cookies_dir / f"{platform}_cookies.txt"
            if plat_file.exists() and plat_file.stat().st_size > 40:
                return str(plat_file)
        if self.cookies_file and Path(self.cookies_file).exists():
            return self.cookies_file
        return ""

    @staticmethod
    def _decode_bytes(data: bytes) -> str:
        for enc in ("utf-8", "gbk", "cp936"):
            try:
                return data.decode(enc).strip()
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace").strip()

    async def _run_yt_dlp(self, args: list[str], timeout: int | None = None) -> str:
        venv_ytdlp = Path(sys.executable).parent / "yt-dlp.exe"
        exe = str(venv_ytdlp) if venv_ytdlp.exists() else (shutil.which("yt-dlp") or "yt-dlp")
        cmd = [exe, "--no-warnings", "--remote-components", "ejs:github"]
        if self.proxy_url:
            cmd.extend(["--proxy", self.proxy_url])
        cookie_path = self._resolve_cookie_file(args)
        if cookie_path:
            cmd.extend(["--cookies", cookie_path])
        elif self.cookies_browser:
            cmd.extend(["--cookies-from-browser", self.cookies_browser])
        cmd.extend(args)

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=creationflags,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=timeout or self.timeout_sec
            )
        except asyncio.TimeoutError:
            proc.kill()
            raise ProxyUnreachableError(
                f"yt-dlp 请求超时（{timeout or self.timeout_sec}s），请检查代理 {self.proxy_url} 或 Clash Verge 是否正常启动"
            )

        err_text = self._decode_bytes(stderr)
        out_text = self._decode_bytes(stdout)
        if proc.returncode != 0:
            low_err = err_text.lower()
            if "not a bot" in low_err or "sign in to confirm" in low_err:
                raise RuntimeError(
                    "YouTube 要求验证登录态：请前往「账号矩阵 → 海外采集渠道」点击 YouTube「登录」一次（后续自动复用免二次登录），或在 Clash Verge 更换其他节点后点「断点重跑」。"
                )
            if any(k in low_err for k in ("proxy", "unable to connect", "timed out", "connection refused", "10061")):
                raise ProxyUnreachableError(
                    f"代理 {self.proxy_url} 不可达，请检查 Clash Verge 是否启动（详情：{err_text[:200]}）"
                )
            raise RuntimeError(f"yt-dlp 执行失败：{err_text[:300]}")
        return out_text

    async def probe_url(self, url: str) -> dict[str, Any]:
        out = await self._run_yt_dlp(["--dump-json", "--no-playlist", url])
        first_line = next((line for line in out.splitlines() if line.strip().startswith("{")), "")
        if not first_line:
            raise RuntimeError(f"无法解析视频元数据：{url}")
        return json.loads(first_line)

    async def fetch_channel_videos(self, channel_url: str, limit: int = 8) -> list[dict[str, Any]]:
        out = await self._run_yt_dlp(
            ["--flat-playlist", "--dump-json", "--playlist-end", str(limit), channel_url],
            timeout=max(self.timeout_sec, 60),
        )
        return self._parse_json_lines(out)

    async def search_videos(
        self, keyword: str, limit: int = 10, sort_by: str = "relevance"
    ) -> list[dict[str, Any]]:
        kw = keyword.strip()
        if not kw:
            raise ValueError("搜索关键词不能为空")
        capped = max(1, min(30, int(limit)))
        prefix = "ytsearchdate" if sort_by == "date" else "ytsearch"
        query = f"{prefix}{capped}:{kw}"
        out = await self._run_yt_dlp(
            ["--flat-playlist", "--dump-json", query],
            timeout=max(self.timeout_sec, 60),
        )
        return self._parse_json_lines(out)

    @staticmethod
    def _parse_json_lines(out: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for line in out.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return items

    async def download_video(
        self,
        url: str,
        output_dir: Path,
        external_id: str,
        max_height: int = 1080,
        timeout: int = 300,
        preview_seconds: int = 0,
    ) -> Path:
        output_dir.mkdir(parents=True, exist_ok=True)
        out_tpl = str(output_dir / f"{external_id}.%(ext)s")
        h = max(240, min(2160, int(max_height)))
        is_yt = detect_platform(url) == "youtube"
        section_args = ["--download-sections", f"*0-{int(preview_seconds)}"] if preview_seconds > 0 else []

        if is_yt and preview_seconds > 0:
            # 预览场景：优先 mweb,web_embedded 避开 VISIONOS 403，只拉前 N 秒；若被风控拦截则再试一次 default client
            for extra in (
                ["--extractor-args", "youtube:player_client=mweb,web_embedded", "-f", f"b[height<={h}]/bv*[height<={h}]+ba/b"],
                ["-f", f"bv*[height<={h}]+ba/b[height<={h}]/b"],
            ):
                try:
                    await self._run_yt_dlp(
                        [
                            *extra,
                            "--merge-output-format",
                            "mp4",
                            "--no-playlist",
                            *section_args,
                            "-o",
                            out_tpl,
                            url,
                        ],
                        timeout=timeout,
                    )
                    break
                except RuntimeError as exc:
                    last_exc = exc
            else:
                raise last_exc  # type: ignore[misc]
        else:
            base_args = [
                "-f",
                f"bv*[height<={h}]+ba/b[height<={h}]/bv*+ba/b",
                "--merge-output-format",
                "mp4",
                "--no-playlist",
                *section_args,
                "-o",
                out_tpl,
                url,
            ]
            try:
                await self._run_yt_dlp(base_args, timeout=timeout)
            except RuntimeError as exc:
                # YouTube 部分视频在默认 VISIONOS/default client 下会返回 403，自动切换 mweb/web_embedded 重试一次
                if is_yt and "403" in str(exc):
                    fallback_args = [
                        "--extractor-args",
                        "youtube:player_client=mweb,web_embedded",
                        "-f",
                        f"b[height<={h}]/bv*[height<={h}]+ba/b",
                        "--merge-output-format",
                        "mp4",
                        "--no-playlist",
                        *section_args,
                        "-o",
                        out_tpl,
                        url,
                    ]
                    await self._run_yt_dlp(fallback_args, timeout=timeout)
                else:
                    raise
        mp4 = output_dir / f"{external_id}.mp4"
        if mp4.exists():
            return mp4
        matches = sorted(output_dir.glob(f"{external_id}.*"))
        if not matches:
            raise FileNotFoundError(f"下载完成但未找到视频文件：{external_id}")
        return matches[0]
