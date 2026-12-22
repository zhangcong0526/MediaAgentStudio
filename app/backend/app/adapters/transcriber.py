from __future__ import annotations

import asyncio
import logging
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
_CUDA_DLL_REGISTERED = False
_MODEL_CACHE: dict[tuple[str, str, str, str | None], Any] = {}


def _ensure_cuda_dll_paths() -> None:
    """将本机 Python/venv 中已安装的 nvidia/*/bin 注册进 Windows DLL 搜索路径。"""
    global _CUDA_DLL_REGISTERED
    if _CUDA_DLL_REGISTERED or sys.platform != "win32":
        return
    _CUDA_DLL_REGISTERED = True
    seen: set[str] = set()
    roots = [
        Path(sys.prefix) / "Lib" / "site-packages" / "nvidia",
        Path(sys.base_prefix) / "Lib" / "site-packages" / "nvidia",
    ]
    for root in roots:
        if not root.exists():
            continue
        for bin_dir in root.glob("*/bin"):
            if not bin_dir.is_dir():
                continue
            key = str(bin_dir.resolve())
            if key in seen:
                continue
            seen.add(key)
            try:
                os.add_dll_directory(key)
            except OSError:
                pass
            if key not in os.environ.get("PATH", ""):
                os.environ["PATH"] = key + os.pathsep + os.environ.get("PATH", "")


@dataclass
class TranscriptSegment:
    start: float
    end: float
    text: str


@dataclass
class TranscriptResult:
    language: str
    full_text: str
    segments: list[TranscriptSegment]
    device_used: str


def _load_whisper_model_cls() -> Any:
    _ensure_cuda_dll_paths()
    from faster_whisper import WhisperModel
    return WhisperModel


def _get_whisper_model(
    whisper_cls: Any,
    model_size: str,
    device: str,
    compute_type: str,
    download_root: str | None,
) -> Any:
    # 仅对真实 faster_whisper.WhisperModel 启用进程内复用，避免单测 mock 互相污染
    use_cache = getattr(whisper_cls, "__module__", "").startswith("faster_whisper")
    cache_key = (model_size, device, compute_type, download_root)
    if use_cache and cache_key in _MODEL_CACHE:
        return _MODEL_CACHE[cache_key]
    model = whisper_cls(
        model_size,
        device=device,
        compute_type=compute_type,
        download_root=download_root,
    )
    if use_cache:
        _MODEL_CACHE[cache_key] = model
    return model


class WhisperTranscriber:
    """基于 faster-whisper 的本地转写器：优先 RTX 4050 CUDA，异常自动降级 CPU int8。"""

    def __init__(self, model_size: str = "small", cache_dir: Path | None = None) -> None:
        self.model_size = model_size
        self.cache_dir = cache_dir

    def transcribe_sync(self, video_path: Path) -> TranscriptResult:
        if not video_path.exists():
            raise FileNotFoundError(f"待转写视频不存在：{video_path}")

        whisper_cls = _load_whisper_model_cls()
        download_root = str(self.cache_dir) if self.cache_dir else None

        device_used = "cuda"
        try:
            model = _get_whisper_model(
                whisper_cls,
                self.model_size,
                device="cuda",
                compute_type="float16",
                download_root=download_root,
            )
            seg_iter, info = model.transcribe(str(video_path), beam_size=3, vad_filter=True)
            raw_segments = list(seg_iter)
        except Exception as exc:
            logger.warning("faster-whisper CUDA 推理失败，降级至 CPU int8：%s", exc)
            device_used = "cpu"
            model = _get_whisper_model(
                whisper_cls,
                self.model_size,
                device="cpu",
                compute_type="int8",
                download_root=download_root,
            )
            seg_iter, info = model.transcribe(str(video_path), beam_size=3, vad_filter=True)
            raw_segments = list(seg_iter)

        segments = [
            TranscriptSegment(start=float(s.start), end=float(s.end), text=str(s.text).strip())
            for s in raw_segments
            if str(s.text).strip()
        ]
        full_text = "\n".join(s.text for s in segments)
        return TranscriptResult(
            language=str(getattr(info, "language", "unknown") or "unknown"),
            full_text=full_text,
            segments=segments,
            device_used=device_used,
        )

    async def transcribe(self, video_path: Path) -> TranscriptResult:
        return await asyncio.to_thread(self.transcribe_sync, video_path)
