from __future__ import annotations

from pathlib import Path
from httpx import AsyncClient, ASGITransport
import pytest

from app.core.config import AppSettings
from app.models.db import init_db
from app.adapters.source_auth import cookies_to_netscape, count_netscape_cookies
from app.adapters.youtube_source import YouTubeSourceAdapter
from app.main import create_app


def test_cookies_to_netscape_and_auto_resolve(tmp_path: Path):
    cookies = [
        {"domain": ".youtube.com", "path": "/", "secure": True, "expires": 1900000000, "name": "SID", "value": "abc"},
        {"domain": ".tiktok.com", "path": "/", "secure": True, "expires": 1900000000, "name": "sessionid", "value": "xyz"},
    ]
    txt = cookies_to_netscape(cookies)
    assert "# Netscape HTTP Cookie File" in txt
    assert ".youtube.com\tTRUE\t/\tTRUE\t1900000000\tSID\tabc" in txt

    cdir = tmp_path / "cookies"
    cdir.mkdir()
    yt_file = cdir / "youtube_cookies.txt"
    yt_file.write_text(txt, encoding="utf-8")
    assert count_netscape_cookies(yt_file) == 2

    adapter = YouTubeSourceAdapter(cookies_dir=cdir)
    assert adapter._resolve_cookie_file(["--dump-json", "https://www.youtube.com/watch?v=123"]) == str(yt_file)
    assert adapter._resolve_cookie_file(["--flat-playlist", "ytsearch5:AI"]) == str(yt_file)


@pytest.mark.asyncio
async def test_source_auth_api_lists_all_four_platforms(tmp_path: Path):
    settings = AppSettings(root_dir=tmp_path / "studio")
    app = create_app(settings=settings, start_scheduler=False)
    await init_db(settings.db_url)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.get("/api/source-auth")
        assert r.status_code == 200
        platforms = [item["platform"] for item in r.json()]
        assert platforms == ["youtube", "tiktok", "x"]
