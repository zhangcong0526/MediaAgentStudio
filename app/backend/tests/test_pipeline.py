from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest
from httpx import AsyncClient, ASGITransport

from app.core.config import AppSettings
from app.core.log_bus import LogBus
from app.models.db import init_db, get_session_factory
from app.models.entities import SourceVideo, TaskStatus
from app.adapters.transcriber import TranscriptResult, TranscriptSegment
from app.adapters.tts_base import AudioWithSubtitles
from app.adapters.editor_base import RenderResult
from app.agents.scriptwriter import ScriptResult
from app.agents.pipeline import PipelineOrchestrator
from app.main import create_app


@pytest.mark.asyncio
async def test_pipeline_full_flow_and_resume_from_step(tmp_path: Path):
    settings = AppSettings(root_dir=tmp_path / "studio", enable_critic_loop=False)
    settings.ensure_dirs()
    await init_db(settings.db_url)
    session_factory = get_session_factory(settings.db_url)

    async with session_factory() as session:
        v = SourceVideo(
            platform="youtube",
            external_id="vid_pipe_1",
            url="https://youtube.com/watch?v=vid_pipe_1",
            title="Pipe Demo",
            author="Author",
        )
        session.add(v)
        await session.commit()
        await session.refresh(v)
        video_id = v.id

    raw_file = settings.raw_dir / "vid_pipe_1.mp4"
    raw_file.write_bytes(b"raw")
    audio_file = settings.work_dir / "audio.mp3"
    audio_file.write_bytes(b"mp3")
    ass_file = settings.work_dir / "subs.ass"
    ass_file.write_text("ass", encoding="utf-8")
    out_video = settings.output_dir / "final.mp4"
    out_video.write_bytes(b"final")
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
        return_value=ScriptResult("开场钩子", ["开场钩子", "内容展开"], ["标题A", "标题B", "标题C"], ["AI"], "封面大字")
    )

    tts = MagicMock()
    tts.synthesize = AsyncMock(return_value=AudioWithSubtitles(audio_file, ass_file, 4.0))

    editor = MagicMock()
    editor.render_vertical = AsyncMock(return_value=RenderResult(out_video, out_cover, "h264_nvenc"))

    bus = LogBus(settings.db_url)
    orch = PipelineOrchestrator(
        settings=settings,
        log_bus=bus,
        radar=radar,
        transcriber=transcriber,
        scriptwriter=scriptwriter,
        tts=tts,
        editor=editor,
    )

    task = await orch.create_task(video_id=video_id)
    finished = await orch.run_task(task.id)
    assert finished.status == TaskStatus.READY_FOR_REVIEW
    assert finished.selected_title == "标题A"
    assert finished.output_video_path == str(out_video)

    # 断点重跑：仅从 RENDERING 开始，不应再调用 download / transcribe / scriptwriter
    radar.download_source.reset_mock()
    transcriber.transcribe.reset_mock()
    scriptwriter.generate.reset_mock()
    editor.render_vertical.reset_mock()

    rerun = await orch.run_task(task.id, start_from=TaskStatus.RENDERING)
    assert rerun.status == TaskStatus.READY_FOR_REVIEW
    radar.download_source.assert_not_called()
    transcriber.transcribe.assert_not_called()
    scriptwriter.generate.assert_not_called()
    editor.render_vertical.assert_called_once()


@pytest.mark.asyncio
async def test_pipeline_skips_tts_for_chinese_source_video(tmp_path: Path):
    settings = AppSettings(root_dir=tmp_path / "studio_zh", enable_critic_loop=False)
    settings.ensure_dirs()
    await init_db(settings.db_url)
    session_factory = get_session_factory(settings.db_url)

    async with session_factory() as session:
        v = SourceVideo(
            platform="youtube",
            external_id="vid_zh_1",
            url="https://youtube.com/watch?v=vid_zh_1",
            title="任贤齐 官方 MV",
            author="滚石唱片",
        )
        session.add(v)
        await session.commit()
        await session.refresh(v)
        video_id = v.id

    raw_file = settings.raw_dir / "vid_zh_1.mp4"
    raw_file.write_bytes(b"raw")
    out_video = settings.output_dir / "final_zh.mp4"
    out_video.write_bytes(b"final")
    out_cover = settings.output_dir / "cover_zh.jpg"
    out_cover.write_bytes(b"jpg")

    radar = MagicMock()
    radar.download_source = AsyncMock(return_value=raw_file)
    transcriber = MagicMock()
    transcriber.transcribe = AsyncMock(
        return_value=TranscriptResult("zh", "只爱你一个人", [TranscriptSegment(0.0, 2.0, "只爱你一个人")], "cuda")
    )
    scriptwriter = MagicMock()
    scriptwriter.generate = AsyncMock(
        return_value=ScriptResult("经典老歌", ["经典老歌", "百听不厌"], ["任贤齐经典情歌"], ["音乐"], "经典重温")
    )
    tts = MagicMock()
    tts.synthesize = AsyncMock()
    editor = MagicMock()
    editor.render_vertical = AsyncMock(return_value=RenderResult(out_video, out_cover, "h264_nvenc"))

    orch = PipelineOrchestrator(
        settings=settings,
        log_bus=LogBus(settings.db_url),
        radar=radar,
        transcriber=transcriber,
        scriptwriter=scriptwriter,
        tts=tts,
        editor=editor,
    )
    task = await orch.create_task(video_id=video_id)
    finished = await orch.run_task(task.id)
    assert finished.status == TaskStatus.READY_FOR_REVIEW
    assert finished.tts_skipped is True
    assert finished.source_language == "zh"
    assert finished.stage_progress == 100
    tts.synthesize.assert_not_called()
    assert editor.render_vertical.call_args.kwargs["audio_path"] is None


@pytest.mark.asyncio
async def test_tasks_api_script_edit_and_approve(tmp_path: Path):
    settings = AppSettings(root_dir=tmp_path / "studio")
    app = create_app(settings=settings, start_scheduler=False)
    await init_db(settings.db_url)
    session_factory = get_session_factory(settings.db_url)

    async with session_factory() as session:
        v = SourceVideo(
            platform="youtube",
            external_id="vid_api_1",
            url="https://youtube.com/watch?v=vid_api_1",
            title="API Demo",
        )
        session.add(v)
        await session.commit()
        await session.refresh(v)
        video_id = v.id

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        r = await client.post("/api/tasks", json={"video_id": video_id, "auto_run": False})
        assert r.status_code == 200
        tid = r.json()["id"]

        p = await client.patch(
            f"/api/tasks/{tid}/script",
            json={"selected_title": "人工修改后的标题", "tags_csv": "AI,科技", "cover_text": "新封面"},
        )
        assert p.status_code == 200
        assert p.json()["selected_title"] == "人工修改后的标题"

        a = await client.post(f"/api/tasks/{tid}/approve")
        assert a.status_code == 200
        assert a.json()["status"] == "APPROVED"

        d = await client.delete(f"/api/tasks/{tid}")
        assert d.status_code == 200
        assert d.json()["deleted_id"] == tid

        g = await client.get(f"/api/tasks/{tid}")
        assert g.status_code == 404
