from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.adapters.douyin_adapter import DouyinAdapter
from app.adapters.publish_base import PublishAdapter, PublishResult
from app.adapters.weixin_channels import WeixinChannelsAdapter
from app.core.config import AppSettings
from app.core.locks import locks
from app.core.log_bus import LogBus
from app.models.db import get_session_factory
from app.models.entities import AccountStatus, CreationTask, PublishAccount, TaskStatus


class PublisherAgent:
    """发布运营 Agent：负责独占浏览器锁、登录态保活检测、自动上传至微信视频号/抖音。"""

    def __init__(
        self,
        settings: AppSettings,
        log_bus: LogBus,
        adapters: dict[str, PublishAdapter] | None = None,
    ) -> None:
        self.settings = settings
        self.log_bus = log_bus
        self.adapters: dict[str, PublishAdapter] = adapters or {
            "weixin_channels": WeixinChannelsAdapter(),
            "douyin": DouyinAdapter(),
        }

    def _get_adapter(self, platform: str) -> PublishAdapter:
        adapter = self.adapters.get(platform)
        if not adapter:
            raise ValueError(f"不支持的发布平台：{platform}")
        return adapter

    async def _notify_feishu(self, text: str) -> None:
        url = self.settings.feishu_webhook_url.strip()
        if not url:
            return
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                await client.post(url, json={"msg_type": "text", "content": {"text": text}})
        except Exception:
            pass

    async def login_account(self, account_id: int) -> AccountStatus:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            acc = await session.get(PublishAccount, account_id)
            if not acc:
                raise ValueError(f"账号不存在：{account_id}")
            platform, profile_dir, name = acc.platform, Path(acc.profile_dir), acc.name

        adapter = self._get_adapter(platform)
        await self.log_bus.publish(f"打开浏览器等待「{name}」扫码登录...", stage="ACCOUNT")
        async with locks.browser_lock:
            ok = await adapter.open_login_browser(profile_dir)

        new_status = AccountStatus.ACTIVE if ok else AccountStatus.EXPIRED
        async with session_factory() as session:
            acc = await session.get(PublishAccount, account_id)
            if acc:
                acc.status = new_status
                acc.last_checked_at = datetime.now(timezone.utc)
                await session.commit()
        await self.log_bus.publish(
            f"账号「{name}」登录结果：{new_status.value}",
            stage="ACCOUNT",
            level="INFO" if ok else "WARN",
        )
        return new_status

    async def check_account(self, account_id: int) -> AccountStatus:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            acc = await session.get(PublishAccount, account_id)
            if not acc:
                raise ValueError(f"账号不存在：{account_id}")
            platform, profile_dir = acc.platform, Path(acc.profile_dir)

        adapter = self._get_adapter(platform)
        async with locks.browser_lock:
            ok = await adapter.check_login_status(profile_dir)

        new_status = AccountStatus.ACTIVE if ok else AccountStatus.EXPIRED
        async with session_factory() as session:
            acc = await session.get(PublishAccount, account_id)
            if acc:
                acc.status = new_status
                acc.last_checked_at = datetime.now(timezone.utc)
                await session.commit()
        return new_status

    async def publish_task(
        self, task_id: int, account_id: int, mode: str | None = None
    ) -> PublishResult:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            task = await session.get(CreationTask, task_id)
            acc = await session.get(PublishAccount, account_id)
            if not task:
                raise ValueError(f"任务不存在：{task_id}")
            if not acc:
                raise ValueError(f"发布账号不存在：{account_id}")
            if not task.output_video_path:
                raise ValueError("该任务尚未生成最终成片，无法发布")

            task.status = TaskStatus.PUBLISHING
            await session.commit()

            video_path = Path(task.output_video_path)
            cover_path = Path(task.output_cover_path) if task.output_cover_path else None
            title = task.selected_title or "热点速看"
            tags = [t.strip() for t in (task.tags_csv or "").split(",") if t.strip()]
            publish_mode = mode or task.publish_mode or self.settings.default_publish_mode
            platform = acc.platform
            profile_dir = Path(acc.profile_dir)
            acc_name = acc.name

        adapter = self._get_adapter(platform)
        await self.log_bus.publish(
            f"开始通过账号「{acc_name}」发布任务 #{task_id}（模式：{publish_mode}）...",
            stage="PUBLISHING",
            task_id=task_id,
        )

        try:
            async with locks.browser_lock:
                res = await adapter.publish_video(
                    profile_dir=profile_dir,
                    video_path=video_path,
                    title=title,
                    tags=tags,
                    cover_path=cover_path,
                    mode=publish_mode,
                )
            async with session_factory() as session:
                t = await session.get(CreationTask, task_id)
                a = await session.get(PublishAccount, account_id)
                if t:
                    t.status = TaskStatus.PUBLISHED
                    t.published_url = res.url
                    t.error_message = ""
                if a:
                    a.status = AccountStatus.ACTIVE
                    a.last_checked_at = datetime.now(timezone.utc)
                await session.commit()

            await self.log_bus.publish(
                f"发布成功：{res.detail}", stage="PUBLISHING", task_id=task_id
            )
            await self._notify_feishu(f"[MediaAgent] 任务 #{task_id}《{title}》{res.detail}")
            return res
        except PermissionError as exc:
            async with session_factory() as session:
                t = await session.get(CreationTask, task_id)
                a = await session.get(PublishAccount, account_id)
                if a:
                    a.status = AccountStatus.EXPIRED
                    a.last_checked_at = datetime.now(timezone.utc)
                if t:
                    t.status = TaskStatus.FAILED
                    t.failed_stage = TaskStatus.PUBLISHING.value
                    t.error_message = str(exc)
                await session.commit()
            await self.log_bus.publish(str(exc), stage="PUBLISHING", level="ERROR", task_id=task_id)
            await self._notify_feishu(f"[MediaAgent] 账号「{acc_name}」登录态已过期，请尽快扫码续期")
            raise
        except Exception as exc:
            async with session_factory() as session:
                t = await session.get(CreationTask, task_id)
                if t:
                    t.status = TaskStatus.FAILED
                    t.failed_stage = TaskStatus.PUBLISHING.value
                    t.error_message = str(exc)
                await session.commit()
            await self.log_bus.publish(f"发布失败：{exc}", stage="PUBLISHING", level="ERROR", task_id=task_id)
            raise
