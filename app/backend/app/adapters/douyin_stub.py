from __future__ import annotations

from pathlib import Path
from app.adapters.publish_base import PublishResult


class DouyinStubAdapter:
    """抖音创作者服务平台预留适配器（Phase 2 接入）。"""

    async def open_login_browser(self, profile_dir: Path, timeout_sec: int = 180) -> bool:
        raise NotImplementedError("抖音自动发布适配器将在 Phase 2 接入，当前优先支持微信视频号")

    async def check_login_status(self, profile_dir: Path) -> bool:
        return False

    async def publish_video(
        self,
        profile_dir: Path,
        video_path: Path,
        title: str,
        tags: list[str],
        cover_path: Path | None = None,
        mode: str = "draft",
    ) -> PublishResult:
        raise NotImplementedError("抖音自动发布适配器将在 Phase 2 接入，当前优先支持微信视频号")
