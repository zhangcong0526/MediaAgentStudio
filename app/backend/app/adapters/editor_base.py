from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class RenderResult:
    video_path: Path
    cover_path: Path
    encoder_used: str


class VideoEditor(Protocol):
    async def render_vertical(
        self,
        raw_video: Path,
        audio_path: Path | None,
        ass_path: Path | None,
        cover_text: str,
        out_dir: Path,
        max_duration_sec: int = 0,
        clip_segments: list[tuple[float, float]] | None = None,
    ) -> RenderResult: ...
