from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass
class AudioWithSubtitles:
    audio_path: Path
    ass_path: Path
    duration_sec: float


class TTSProvider(Protocol):
    async def synthesize(
        self, segments: list[str], out_dir: Path, voice: str = "zh-CN-YunxiNeural"
    ) -> AudioWithSubtitles: ...
