from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class PublishResult:
    ok: bool
    platform: str
    mode: str
    detail: str
    url: str = ""


class PublishAdapter(Protocol):
    async def open_login_browser(self, profile_dir: Path, timeout_sec: int = 180) -> bool: ...
    async def check_login_status(self, profile_dir: Path) -> bool: ...
    async def publish_video(
        self,
        profile_dir: Path,
        video_path: Path,
        title: str,
        tags: list[str],
        cover_path: Path | None = None,
        mode: str = "draft",
    ) -> PublishResult: ...
