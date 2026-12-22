from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest

from app.adapters.edge_tts_provider import EdgeTTSProvider, build_ass_subtitles
from app.adapters.ffmpeg_editor import FFmpegEditor


def _make_dummy_media(tmp_path: Path) -> tuple[Path, Path]:
    raw_video = tmp_path / "raw_landscape.mp4"
    audio_file = tmp_path / "voice.mp3"
    # 生成 3 秒无音轨横屏测试视频 (1280x720)
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=1280x720:rate=25",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", str(raw_video),
        ],
        check=True,
        capture_output=True,
    )
    # 生成 3 秒测试配音 mp3
    subprocess.run(
        [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
            "-c:a", "libmp3lame", str(audio_file),
        ],
        check=True,
        capture_output=True,
    )
    return raw_video, audio_file


def test_build_ass_subtitles_creates_valid_vertical_ass(tmp_path: Path):
    ass_path = tmp_path / "subs.ass"
    build_ass_subtitles(
        cues=[(0.0, 1.5, "第一句开场钩子"), (1.5, 3.0, "第二句核心反转")],
        out_path=ass_path,
    )
    content = ass_path.read_text(encoding="utf-8")
    assert "PlayResX: 1080" in content
    assert "PlayResY: 1920" in content
    assert "第一句开场钩子" in content


@pytest.mark.asyncio
async def test_ffmpeg_editor_renders_vertical_and_falls_back_when_nvenc_fails(tmp_path: Path):
    """Review Focus #4: h264_nvenc 失败时自动回退 libx264，且兼容无音轨横屏源片产出 1080x1920 成片与封面。"""
    raw_video, audio_file = _make_dummy_media(tmp_path)
    ass_path = tmp_path / "subs.ass"
    build_ass_subtitles([(0.0, 2.5, "测试竖屏字幕")], ass_path)

    editor = FFmpegEditor()
    real_run = editor._run_ffmpeg
    call_count = {"n": 0}

    async def flaky_nvenc(cmd: list[str], timeout: int = 300):
        call_count["n"] += 1
        if "h264_nvenc" in cmd:
            raise RuntimeError("h264_nvenc unavailable in test")
        return await real_run(cmd, timeout=timeout)

    with patch.object(editor, "_run_ffmpeg", side_effect=flaky_nvenc):
        res = await editor.render_vertical(
            raw_video=raw_video,
            audio_path=audio_file,
            ass_path=ass_path,
            cover_text="测试爆款封面",
            out_dir=tmp_path / "out",
        )

    assert res.encoder_used == "libx264"
    assert res.video_path.exists() and res.video_path.stat().st_size > 1000
    assert res.cover_path.exists() and res.cover_path.stat().st_size > 500
    # 用 ffprobe 验证输出确实为 1080x1920
    probe = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "csv=p=0", str(res.video_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert probe.stdout.strip() == "1080,1920"
