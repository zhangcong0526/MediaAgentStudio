import os
from pathlib import Path
import pytest
from httpx import AsyncClient, ASGITransport

from app.core.config import AppSettings
from app.models.db import init_db, get_session_factory
from app.models.entities import SourceChannel, SourceVideo, CreationTask, TaskStatus, PublishAccount
from app.main import create_app


def test_apply_cache_env_redirects_all_large_caches_to_d_drive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    root = tmp_path / "MediaAgentStudio"
    settings = AppSettings(root_dir=root)
    settings.ensure_dirs()
    settings.apply_cache_env()

    assert Path(os.environ["HF_HOME"]) == root / "cache" / "huggingface"
    assert Path(os.environ["TORCH_HOME"]) == root / "cache" / "torch"
    assert Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"]) == root / "cache" / "playwright"
    assert Path(os.environ["UV_CACHE_DIR"]) == root / "cache" / "uv"
    assert Path(os.environ["TEMP"]) == root / "cache" / "tmp"
    assert Path(os.environ["TMP"]) == root / "cache" / "tmp"
    assert settings.proxy_url == "http://127.0.0.1:7897"
    assert settings.llm_provider == "gemini_cli"


@pytest.mark.asyncio
async def test_db_init_and_task_lifecycle(tmp_path: Path):
    settings = AppSettings(root_dir=tmp_path / "studio")
    settings.ensure_dirs()
    await init_db(settings.db_url)
    session_factory = get_session_factory(settings.db_url)

    async with session_factory() as session:
        ch = SourceChannel(platform="youtube", name="TestAI", url="https://youtube.com/@testai")
        session.add(ch)
        await session.flush()

        video = SourceVideo(
            channel_id=ch.id,
            platform="youtube",
            external_id="abc123",
            url="https://www.youtube.com/watch?v=abc123",
            title="Test Video",
            heat_score=88.5,
        )
        session.add(video)
        await session.flush()

        task = CreationTask(video_id=video.id, status=TaskStatus.PENDING)
        session.add(task)
        await session.commit()
        await session.refresh(task)

        assert task.id is not None
        assert task.status == TaskStatus.PENDING


@pytest.mark.asyncio
async def test_health_and_settings_api(tmp_path: Path):
    settings = AppSettings(root_dir=tmp_path / "studio")
    app = create_app(settings=settings, start_scheduler=False)
    await init_db(settings.db_url)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/health")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert "tools" in body
        assert "yt-dlp" in body["tools"]

        s_resp = await client.get("/api/settings")
        assert s_resp.status_code == 200
        assert s_resp.json()["proxy_url"] == "http://127.0.0.1:7897"

        u_resp = await client.put("/api/settings", json={"proxy_url": "http://127.0.0.1:7890", "llm_provider": "deepseek"})
        assert u_resp.status_code == 200
        assert u_resp.json()["proxy_url"] == "http://127.0.0.1:7890"
        assert u_resp.json()["llm_provider"] == "deepseek"
