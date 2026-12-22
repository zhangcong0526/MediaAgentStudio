from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest

from app.core.config import AppSettings
from app.core.log_bus import LogBus
from app.models.db import init_db, get_session_factory
from app.models.entities import SourceVideo, TaskStatus
from app.adapters.transcriber import TranscriptResult, TranscriptSegment
from app.adapters.tts_base import AudioWithSubtitles
from app.adapters.editor_base import RenderResult
from app.agents.scriptwriter import ScriptResult
from app.agents.critic import CriticResult
from app.agents.pipeline import PipelineOrchestrator


@pytest.mark.asyncio
async def test_langgraph_critic_loop_rewrites_and_then_passes(tmp_path: Path):
    settings = AppSettings(
        root_dir=tmp_path / "studio_lg",
        enable_critic_loop=True,
        critic_min_score=80,
        critic_max_rounds=2,
        pause_after_script=False,
        pause_before_render=False,
    )
    settings.ensure_dirs()
    await init_db(settings.db_url)
    sf = get_session_factory(settings.db_url)

    async with sf() as session:
        v = SourceVideo(
            platform="youtube",
            external_id="lg_1",
            url="https://youtube.com/watch?v=lg_1",
            title="AI Demo",
        )
        session.add(v)
        await session.commit()
        await session.refresh(v)
        vid = v.id

    raw_file = settings.raw_dir / "lg_1.mp4"
    raw_file.write_bytes(b"raw")
    audio_file = settings.work_dir / "a.mp3"
    audio_file.write_bytes(b"mp3")
    ass_file = settings.work_dir / "s.ass"
    ass_file.write_text("ass", encoding="utf-8")
    out_video = settings.output_dir / "final.mp4"
    out_video.write_bytes(b"mp4")
    out_cover = settings.output_dir / "cover.jpg"
    out_cover.write_bytes(b"jpg")

    radar = MagicMock()
    radar.download_source = AsyncMock(return_value=raw_file)
    transcriber = MagicMock()
    transcriber.transcribe = AsyncMock(
        return_value=TranscriptResult("en", "hello world", [TranscriptSegment(0.0, 1.0, "hello world")], "cuda")
    )
    scriptwriter = MagicMock()
    scriptwriter.generate = AsyncMock(
        side_effect=[
            ScriptResult("普通开头", ["第一版平淡稿"], ["标题1"], ["AI"], "封面1"),
            ScriptResult("震撼反常识开头！", ["第二版爆款稿"], ["爆款标题2"], ["AI"], "封面2"),
        ]
    )
    critic = MagicMock()
    critic.review = AsyncMock(
        side_effect=[
            CriticResult(score=62, passed=False, feedback="前3秒太弱，请加入冲突悬念"),
            CriticResult(score=89, passed=True, feedback="节奏紧凑，钩子有力"),
        ]
    )
    tts = MagicMock()
    tts.synthesize = AsyncMock(return_value=AudioWithSubtitles(audio_file, ass_file, 3.0))
    editor = MagicMock()
    editor.render_vertical = AsyncMock(return_value=RenderResult(out_video, out_cover, "libx264"))

    orch = PipelineOrchestrator(
        settings=settings,
        log_bus=LogBus(settings.db_url),
        radar=radar,
        transcriber=transcriber,
        scriptwriter=scriptwriter,
        critic=critic,
        tts=tts,
        editor=editor,
    )
    task = await orch.create_task(video_id=vid)
    done = await orch.run_task(task.id)

    assert done is not None
    assert done.status == TaskStatus.READY_FOR_REVIEW
    assert done.critic_score == 89
    assert done.rewrite_rounds == 1
    assert scriptwriter.generate.call_count == 2
    assert critic.review.call_count == 2
    assert done.selected_title == "爆款标题2"

    # 验证 TraceSpan 完整链路记录（下载、转写、编导x2、评审x2、配音、渲染）
    from httpx import ASGITransport, AsyncClient
    from app.main import create_app

    app = create_app(settings=settings, start_scheduler=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        tr = await client.get(f"/api/tasks/{task.id}/traces")
        assert tr.status_code == 200
        body = tr.json()
        assert body["run_id"]
        assert body["llm_calls"] == 4  # 编导 2 次 + 评审 2 次
        nodes = [s["node"] for s in body["spans"]]
        for expected in ("download", "transcribe", "scriptwriter", "critic", "tts", "render"):
            assert expected in nodes, f"missing span {expected} in {nodes}"


@pytest.mark.asyncio
async def test_langgraph_critic_loop_stops_at_max_rounds_without_infinite_loop(tmp_path: Path):
    """脚本始终不及格时，应严格只重写 critic_max_rounds 次后放行，而不是无限回流。"""
    settings = AppSettings(
        root_dir=tmp_path / "studio_lg_max",
        enable_critic_loop=True,
        critic_min_score=80,
        critic_max_rounds=2,
        pause_after_script=False,
        pause_before_render=False,
    )
    settings.ensure_dirs()
    await init_db(settings.db_url)
    sf = get_session_factory(settings.db_url)

    async with sf() as session:
        v = SourceVideo(
            platform="youtube",
            external_id="lg_max",
            url="https://youtube.com/watch?v=lg_max",
            title="Max Rounds Demo",
        )
        session.add(v)
        await session.commit()
        await session.refresh(v)
        vid = v.id

    raw_file = settings.raw_dir / "lg_max.mp4"
    raw_file.write_bytes(b"raw")
    audio_file = settings.work_dir / "a.mp3"
    audio_file.write_bytes(b"mp3")
    ass_file = settings.work_dir / "s.ass"
    ass_file.write_text("ass", encoding="utf-8")
    out_video = settings.output_dir / "final.mp4"
    out_video.write_bytes(b"mp4")
    out_cover = settings.output_dir / "cover.jpg"
    out_cover.write_bytes(b"jpg")

    radar = MagicMock()
    radar.download_source = AsyncMock(return_value=raw_file)
    transcriber = MagicMock()
    transcriber.transcribe = AsyncMock(
        return_value=TranscriptResult("en", "hello", [TranscriptSegment(0.0, 1.0, "hello")], "cuda")
    )
    scriptwriter = MagicMock()
    scriptwriter.generate = AsyncMock(
        return_value=ScriptResult("平淡开头", ["平淡稿"], ["标题"], ["AI"], "封面")
    )
    critic = MagicMock()
    critic.review = AsyncMock(return_value=CriticResult(score=50, passed=False, feedback="仍然太平"))
    tts = MagicMock()
    tts.synthesize = AsyncMock(return_value=AudioWithSubtitles(audio_file, ass_file, 3.0))
    editor = MagicMock()
    editor.render_vertical = AsyncMock(return_value=RenderResult(out_video, out_cover, "libx264"))

    orch = PipelineOrchestrator(
        settings=settings,
        log_bus=LogBus(settings.db_url),
        radar=radar,
        transcriber=transcriber,
        scriptwriter=scriptwriter,
        critic=critic,
        tts=tts,
        editor=editor,
    )
    task = await orch.create_task(video_id=vid)
    done = await orch.run_task(task.id)

    assert done is not None
    assert done.status == TaskStatus.READY_FOR_REVIEW, done.error_message
    assert done.rewrite_rounds == 2
    # 初稿 1 次 + 重写 2 次 = 3 次编导、3 次评审
    assert scriptwriter.generate.call_count == 3
    assert critic.review.call_count == 3
    tts.synthesize.assert_called_once()


@pytest.mark.asyncio
async def test_task_logs_api_filters_by_task_id(tmp_path: Path):
    from httpx import ASGITransport, AsyncClient
    from app.main import create_app

    settings = AppSettings(root_dir=tmp_path / "studio_logs")
    app = create_app(settings=settings, start_scheduler=False)
    await init_db(settings.db_url)
    bus = LogBus(settings.db_url)
    await bus.publish("任务A-编导", stage="SCRIPTING", task_id=101)
    await bus.publish("任务A-评审", stage="CRITIC", level="WARN", task_id=101)
    await bus.publish("任务B-下载", stage="DOWNLOADING", task_id=202)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/tasks/101/logs")
        assert resp.status_code == 200
        body = resp.json()
        assert [r["message"] for r in body] == ["任务A-编导", "任务A-评审"]
        assert body[1]["stage"] == "CRITIC"
        assert all(r["task_id"] == 101 for r in body)


@pytest.mark.asyncio
async def test_langgraph_human_gates_pause_after_script_and_before_render(tmp_path: Path):
    settings = AppSettings(
        root_dir=tmp_path / "studio_gate",
        enable_critic_loop=True,
        critic_min_score=80,
        pause_after_script=True,
        pause_before_render=True,
    )
    settings.ensure_dirs()
    await init_db(settings.db_url)
    sf = get_session_factory(settings.db_url)

    async with sf() as session:
        v = SourceVideo(
            platform="youtube",
            external_id="lg_gate",
            url="https://youtube.com/watch?v=lg_gate",
            title="Gate Demo",
        )
        session.add(v)
        await session.commit()
        await session.refresh(v)
        vid = v.id

    raw_file = settings.raw_dir / "lg_gate.mp4"
    raw_file.write_bytes(b"raw")
    audio_file = settings.work_dir / "a.mp3"
    audio_file.write_bytes(b"mp3")
    ass_file = settings.work_dir / "s.ass"
    ass_file.write_text("ass", encoding="utf-8")
    out_video = settings.output_dir / "final.mp4"
    out_video.write_bytes(b"mp4")
    out_cover = settings.output_dir / "cover.jpg"
    out_cover.write_bytes(b"jpg")

    radar = MagicMock()
    radar.download_source = AsyncMock(return_value=raw_file)
    transcriber = MagicMock()
    transcriber.transcribe = AsyncMock(
        return_value=TranscriptResult("en", "hello", [TranscriptSegment(0.0, 1.0, "hello")], "cuda")
    )
    scriptwriter = MagicMock()
    scriptwriter.generate = AsyncMock(
        return_value=ScriptResult("钩子", ["钩子", "内容"], ["标题"], ["AI"], "封面")
    )
    critic = MagicMock()
    critic.review = AsyncMock(return_value=CriticResult(score=90, passed=True, feedback="优秀"))
    tts = MagicMock()
    tts.synthesize = AsyncMock(return_value=AudioWithSubtitles(audio_file, ass_file, 3.0))
    editor = MagicMock()
    editor.render_vertical = AsyncMock(return_value=RenderResult(out_video, out_cover, "libx264"))

    orch = PipelineOrchestrator(
        settings=settings,
        log_bus=LogBus(settings.db_url),
        radar=radar,
        transcriber=transcriber,
        scriptwriter=scriptwriter,
        critic=critic,
        tts=tts,
        editor=editor,
    )
    task = await orch.create_task(video_id=vid)

    # 1. 应停在 WAITING_SCRIPT
    t1 = await orch.run_task(task.id)
    assert t1 is not None and t1.status == TaskStatus.WAITING_SCRIPT
    tts.synthesize.assert_not_called()

    # 2. 通过脚本闸门后，应停在 WAITING_RENDER
    t2 = await orch.run_task(task.id, start_from=TaskStatus.TTS, skip_script_gate=True)
    assert t2 is not None and t2.status == TaskStatus.WAITING_RENDER
    editor.render_vertical.assert_not_called()

    # 3. 通过精剪闸门后，完成出片
    t3 = await orch.run_task(task.id, start_from=TaskStatus.RENDERING, skip_render_gate=True)
    assert t3 is not None and t3.status == TaskStatus.READY_FOR_REVIEW
    editor.render_vertical.assert_called_once()
