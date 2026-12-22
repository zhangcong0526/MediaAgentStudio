from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest
from httpx import AsyncClient, ASGITransport

from app.core.config import AppSettings
from app.core.locks import locks
from app.core.log_bus import LogBus
from app.models.db import init_db, get_session_factory
from app.models.entities import AccountStatus, CreationTask, PublishAccount, SourceVideo, TaskStatus
from app.adapters.weixin_channels import WeixinChannelsAdapter
from app.agents.publisher import PublisherAgent
from app.main import create_app


@pytest.mark.asyncio
async def test_publisher_releases_browser_lock_and_marks_expired_on_cookie_error(tmp_path: Path):
    """Review Focus #5: 视频号 Cookie 过期或窗口被关闭时释放 BROWSER_LOCK 并标记账号 EXPIRED。"""
    settings = AppSettings(root_dir=tmp_path / "studio")
    settings.ensure_dirs()
    await init_db(settings.db_url)
    session_factory = get_session_factory(settings.db_url)

    out_video = settings.output_dir / "task_1" / "final_vertical.mp4"
    out_video.parent.mkdir(parents=True, exist_ok=True)
    out_video.write_bytes(b"mp4")

    async with session_factory() as session:
        v = SourceVideo(platform="youtube", external_id="p1", url="https://youtube.com/watch?v=p1", title="P1")
        session.add(v)
        await session.flush()
        task = CreationTask(
            video_id=v.id,
            status=TaskStatus.APPROVED,
            selected_title="测试发布视频",
            tags_csv="AI,效率",
            output_video_path=str(out_video),
            target_platform="weixin_channels",
        )
        acc = PublishAccount(
            platform="weixin_channels",
            name="主视频号",
            profile_dir=str(settings.profiles_dir / "weixin_channels_1"),
            status=AccountStatus.ACTIVE,
        )
        session.add_all([task, acc])
        await session.commit()
        await session.refresh(task)
        await session.refresh(acc)
        task_id, acc_id = task.id, acc.id

    fake_adapter = MagicMock(spec=WeixinChannelsAdapter)
    fake_adapter.publish_video = AsyncMock(side_effect=PermissionError("视频号登录态已过期，请重新扫码"))

    agent = PublisherAgent(
        settings=settings,
        log_bus=LogBus(settings.db_url),
        adapters={"weixin_channels": fake_adapter},
    )

    with pytest.raises(PermissionError, match="过期"):
        await agent.publish_task(task_id=task_id, account_id=acc_id, mode="draft")

    assert not locks.browser_lock.locked()
    async with session_factory() as session:
        refreshed_acc = await session.get(PublishAccount, acc_id)
        refreshed_task = await session.get(CreationTask, task_id)
        assert refreshed_acc.status == AccountStatus.EXPIRED
        assert refreshed_task.status == TaskStatus.FAILED


@pytest.mark.asyncio
async def test_accounts_crud_api(tmp_path: Path):
    settings = AppSettings(root_dir=tmp_path / "studio")
    app = create_app(settings=settings, start_scheduler=False)
    await init_db(settings.db_url)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post("/api/accounts", json={"platform": "weixin_channels", "name": "科技探索号"})
        assert r.status_code == 200
        body = r.json()
        assert body["name"] == "科技探索号"
        assert "profiles" in body["profile_dir"]

        lst = await client.get("/api/accounts")
        assert lst.status_code == 200
        assert len(lst.json()) == 1
