from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest

from app.adapters.ffmpeg_editor import FFmpegEditor
from app.adapters.transcriber import TranscriptSegment
from app.agents.clip_selector import ClipSelectorAgent


def _make_sample_segments() -> list[TranscriptSegment]:
    return [
        TranscriptSegment(0.0, 12.0, "1997年，一个26岁的华裔女孩决定写一本书。"),
        TranscriptSegment(12.0, 28.5, "当时几乎没人相信她能把这段历史推向全世界。"),
        TranscriptSegment(28.5, 52.0, "她翻阅了大量档案，也采访了无数幸存者。"),
        TranscriptSegment(52.0, 64.0, "书出版后迅速登上畅销榜，却引来了猛烈攻击。"),
        TranscriptSegment(64.0, 120.0, "她每天收到恐吓信，却依然坚持四处演讲。"),
        TranscriptSegment(120.0, 165.0, "最终这段历史被更多人记住，这就是她的力量。"),
    ]


@pytest.mark.asyncio
async def test_clip_selector_single_highlight_snaps_to_sentences():
    llm = MagicMock()
    llm.generate_text = AsyncMock(
        return_value='{"segments": [{"start_sec": 11.2, "end_sec": 63.1, "summary": "写书与遭遇阻力"}], "reason": "起承转合完整"}'
    )
    agent = ClipSelectorAgent(llm=llm)
    plan = await agent.select(_make_sample_segments(), target_sec=60, mode="single_highlight", video_title="张纯如")
    assert plan.used_ai is True
    assert plan.mode == "single_highlight"
    assert len(plan.segments) == 1
    assert plan.segments[0].start_sec == 12.0
    assert plan.segments[0].end_sec == 64.0


@pytest.mark.asyncio
async def test_clip_selector_multi_highlight_returns_multiple_segments():
    llm = MagicMock()
    llm.generate_text = AsyncMock(
        return_value=(
            '{"segments": ['
            '{"start_sec": 0.0, "end_sec": 28.5, "summary": "起因"},'
            '{"start_sec": 120.0, "end_sec": 165.0, "summary": "结局"}'
            '], "reason": "保留起因与结局形成叙事闭环"}'
        )
    )
    agent = ClipSelectorAgent(llm=llm)
    plan = await agent.select(_make_sample_segments(), target_sec=60, mode="multi_highlight")
    assert plan.used_ai is True
    assert len(plan.segments) == 2
    assert plan.segments[0].start_sec == 0.0
    assert plan.segments[1].end_sec == 165.0


@pytest.mark.asyncio
async def test_clip_selector_opening_complete_always_starts_at_zero_and_fallback():
    llm = MagicMock()
    llm.generate_text = AsyncMock(side_effect=RuntimeError("LLM unavailable"))
    agent = ClipSelectorAgent(llm=llm)
    plan = await agent.select(_make_sample_segments(), target_sec=60, mode="opening_complete")
    assert plan.used_ai is False
    assert len(plan.segments) == 1
    assert plan.segments[0].start_sec == 0.0
    # 吸附到最接近 60s 的句末 64.0s
    assert plan.segments[0].end_sec == 64.0


def test_ffmpeg_segment_cut_cmd_adds_fade_out():
    ed = FFmpegEditor()
    cmd = ed._build_segment_cut_cmd(Path("raw.mp4"), 12.0, 64.0, Path("seg.mp4"), fade_in=0.15, fade_out=0.45)
    joined = " ".join(cmd)
    assert "-ss 12.00" in joined
    assert "-t 52.00" in joined
    assert "fade=t=out" in joined
    assert "afade=t=out" in joined


def test_ffmpeg_segment_cut_omits_audio_fade_when_no_audio_and_skips_video_fade_mid():
    ed = FFmpegEditor()
    no_audio_cmd = ed._build_segment_cut_cmd(
        Path("raw.mp4"), 0.0, 20.0, Path("seg.mp4"), fade_in=0.15, fade_out=0.45, has_audio=False
    )
    assert "-af" not in no_audio_cmd
    assert "fade=t=out" in " ".join(no_audio_cmd)

    mid_cmd = ed._build_segment_cut_cmd(
        Path("raw.mp4"),
        10.0,
        30.0,
        Path("mid.mp4"),
        fade_in=0.0,
        fade_out=0.0,
        audio_fade_in=0.08,
        audio_fade_out=0.08,
        has_audio=True,
    )
    assert "-vf" not in mid_cmd
    assert "-af" in mid_cmd


def test_ffmpeg_single_pass_render_cmd_includes_trim_and_fade():
    ed = FFmpegEditor()
    cmd = ed._build_render_cmd(
        Path("raw.mp4"),
        None,
        None,
        Path("out.mp4"),
        "h264_nvenc",
        start_sec=12.0,
        end_sec=64.0,
        has_audio=True,
        fade_in=0.15,
        fade_out=0.45,
    )
    joined = " ".join(cmd)
    assert "-ss 12.00" in joined
    assert "-t 52.00" in joined
    assert "fade=t=out" in joined
    assert "-af" in cmd
    assert "atempo=1.0309" in joined
    assert "afade=t=out" in joined
