from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class SourceAdapter(Protocol):
    async def fetch_channel_videos(self, channel_url: str, limit: int = 8) -> list[dict[str, Any]]: ...
    async def probe_url(self, url: str) -> dict[str, Any]: ...
    async def download_video(self, url: str, output_dir: Path, external_id: str) -> Path: ...
