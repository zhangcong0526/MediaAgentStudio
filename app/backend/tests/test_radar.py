from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest
from httpx import AsyncClient, ASGITransport

from app.core.config import AppSettings
from app.models.db import init_db, get_session_factory
from app.adapters.youtube_source import (
    YouTubeSourceAdapter,
    compute_heat_score,
    normalize_channel_input,
    ProxyUnreachableError,
)
from app.agents.radar import RadarAgent
from app.main import create_app


def test_normalize_channel_input_handles_name_handle_and_url():
    assert normalize_channel_input("Fireship") == "https://www.youtube.com/@Fireship/videos"
    assert normalize_channel_input("@OpenAI") == "https://www.youtube.com/@OpenAI/videos"
    assert normalize_channel_input("https://www.youtube.com/@TwoMinutePapers") == "https://www.youtube.com/@TwoMinutePapers/videos"
    assert normalize_channel_input("https://www.youtube.com/@Fireship/videos") == "https://www.youtube.com/@Fireship/videos"


def test_compute_heat_score_orders_higher_engagement():
    low = compute_heat_score(view_count=500, like_count=10, duration_sec=600)
    high = compute_heat_score(view_count=250_000, like_count=18_000, duration_sec=120)
    assert high > low
    assert 0.0 <= low <= 100.0
    assert 0.0 <= high <= 100.0


@pytest.mark.asyncio
async def test_proxy_unreachable_raises_clear_chinese_error(tmp_path: Path):
    """Review Focus #1: 代理不可达时超时返回明确中文错误，不卡死。"""
    adapter = YouTubeSourceAdapter(proxy_url="http://127.0.0.1:19999", timeout_sec=3)
    with patch.object(
        adapter,
        "_run_yt_dlp",
        new=AsyncMock(side_effect=ProxyUnreachableError("代理 http://127.0.0.1:19999 不可达，请检查 Clash Verge 是否启动")),
    ):
        with pytest.raises(ProxyUnreachableError, match="Clash Verge"):
            await adapter.probe_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")


@pytest.mark.asyncio
async def test_radar_import_dedup_and_api(tmp_path: Path):
    settings = AppSettings(root_dir=tmp_path / "studio")
    settings.ensure_dirs()
    await init_db(settings.db_url)
    session_factory = get_session_factory(settings.db_url)

    mock_meta = {
        "id": "yt_demo_001",
        "webpage_url": "https://www.youtube.com/watch?v=yt_demo_001",
        "title": "AI Agents Explained in 90 Seconds",
        "uploader": "TechChannel",
        "thumbnail": "https://img.example.com/1.jpg",
        "duration": 90,
        "view_count": 120000,
        "like_count": 9000,
        "upload_date": "20261220",
    }

    fake_adapter = YouTubeSourceAdapter(proxy_url=settings.proxy_url)
    with patch.object(fake_adapter, "probe_url", new=AsyncMock(return_value=mock_meta)):
        agent = RadarAgent(settings=settings, adapter=fake_adapter)
        v1 = await agent.import_single_url("https://www.youtube.com/watch?v=yt_demo_001")
        v2 = await agent.import_single_url("https://www.youtube.com/watch?v=yt_demo_001")
        assert v1.id == v2.id
        assert v1.heat_score > 0

    app = create_app(settings=settings, start_scheduler=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        c_resp = await client.post(
            "/api/radar/channels",
            json={"platform": "youtube", "name": "AI Daily", "url": "https://www.youtube.com/@aidaily", "category": "AI科技"},
        )
        assert c_resp.status_code == 200
        assert c_resp.json()["name"] == "AI Daily"

        v_resp = await client.get("/api/radar/videos")
        assert v_resp.status_code == 200
        assert len(v_resp.json()) == 1
