from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import desc, select

from app.agents.pipeline import PipelineOrchestrator
from app.models.db import get_session_factory
from app.models.entities import CreationTask, SourceVideo, TaskLog, TaskStatus, TraceSpan

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


class CreateTaskRequest(BaseModel):
    video_id: int
    target_platform: str = "weixin_channels"
    publish_mode: str = "draft"
    auto_run: bool = True


class UpdateScriptRequest(BaseModel):
    selected_title: str | None = None
    tags_csv: str | None = None
    cover_text: str | None = None
    narration_segments: list[str] | None = None


class RetryTaskRequest(BaseModel):
    start_from: str | None = None


class RenderOptionsRequest(BaseModel):
    max_duration_sec: int | None = None
    clip_mode: str | None = None


def _serialize_task(t: CreationTask, video: SourceVideo | None = None) -> dict[str, Any]:
    script_data: dict[str, Any] = {}
    if t.script_json:
        try:
            script_data = json.loads(t.script_json)
        except json.JSONDecodeError:
            script_data = {}
    clip_plan: dict[str, Any] | None = None
    raw_plan = getattr(t, "clip_plan_json", "") or ""
    if raw_plan:
        try:
            clip_plan = json.loads(raw_plan)
        except json.JSONDecodeError:
            clip_plan = None
    return {
        "id": t.id,
        "video_id": t.video_id,
        "video_title": video.title if video else "",
        "video_url": video.url if video else "",
        "platform": video.platform if video else "",
        "has_raw_file": bool(video and video.raw_video_path and Path(video.raw_video_path).exists()),
        "raw_video_path": video.raw_video_path if video else "",
        "status": t.status.value,
        "stage_progress": int(getattr(t, "stage_progress", 0) or 0),
        "source_language": getattr(t, "source_language", "") or "",
        "tts_skipped": bool(getattr(t, "tts_skipped", False)),
        "critic_score": int(getattr(t, "critic_score", 0) or 0),
        "critic_feedback": getattr(t, "critic_feedback", "") or "",
        "rewrite_rounds": int(getattr(t, "rewrite_rounds", 0) or 0),
        "failed_stage": t.failed_stage,
        "error_message": t.error_message,
        "transcript_text": t.transcript_text,
        "hook_line": t.hook_line,
        "script": script_data,
        "selected_title": t.selected_title,
        "tags_csv": t.tags_csv,
        "cover_text": t.cover_text,
        "output_video_url": f"/api/tasks/{t.id}/media/final_vertical.mp4" if t.output_video_path else "",
        "output_cover_url": f"/api/tasks/{t.id}/media/cover.jpg" if t.output_cover_path else "",
        "target_platform": t.target_platform,
        "publish_mode": t.publish_mode,
        "max_duration_sec": int(getattr(t, "max_duration_sec", 60) if getattr(t, "max_duration_sec", None) is not None else 60),
        "clip_mode": str(getattr(t, "clip_mode", "") or "single_highlight"),
        "clip_plan": clip_plan,
        "published_url": t.published_url,
        "created_at": t.created_at.isoformat() if t.created_at else None,
        "updated_at": t.updated_at.isoformat() if t.updated_at else None,
    }


@router.get("")
async def list_tasks(request: Request, limit: int = 50) -> list[dict[str, Any]]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        tasks = (
            await session.execute(select(CreationTask).order_by(desc(CreationTask.id)).limit(limit))
        ).scalars().all()
        result: list[dict[str, Any]] = []
        for t in tasks:
            v = await session.get(SourceVideo, t.video_id)
            result.append(_serialize_task(t, v))
        return result


@router.post("")
async def create_and_start_task(payload: CreateTaskRequest, request: Request) -> dict[str, Any]:
    orch: PipelineOrchestrator = request.app.state.orchestrator
    try:
        task = await orch.create_task(
            video_id=payload.video_id,
            target_platform=payload.target_platform,
            publish_mode=payload.publish_mode,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    if payload.auto_run:
        asyncio.create_task(orch.run_task(task.id))

    return _serialize_task(task)


@router.get("/{task_id}")
async def get_task(task_id: int, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        v = await session.get(SourceVideo, t.video_id)
        return _serialize_task(t, v)


@router.patch("/{task_id}/script")
async def update_task_script(task_id: int, payload: UpdateScriptRequest, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        if payload.selected_title is not None:
            t.selected_title = payload.selected_title
        if payload.tags_csv is not None:
            t.tags_csv = payload.tags_csv
        if payload.cover_text is not None:
            t.cover_text = payload.cover_text
        if payload.narration_segments is not None:
            parsed = json.loads(t.script_json) if t.script_json else {}
            parsed["narration_segments"] = payload.narration_segments
            if payload.narration_segments:
                t.hook_line = payload.narration_segments[0]
            t.script_json = json.dumps(parsed, ensure_ascii=False)
        await session.commit()
        await session.refresh(t)
        v = await session.get(SourceVideo, t.video_id)
        return _serialize_task(t, v)


@router.patch("/{task_id}/render-options")
async def update_render_options(task_id: int, payload: RenderOptionsRequest, request: Request) -> dict[str, Any]:
    """更新单条任务的 9:16 精剪目标时长与剪辑风格。"""
    from app.agents.clip_selector import CLIP_MODES

    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        if payload.max_duration_sec is not None:
            t.max_duration_sec = max(0, min(3600, int(payload.max_duration_sec)))
        if payload.clip_mode is not None and payload.clip_mode in CLIP_MODES:
            t.clip_mode = payload.clip_mode
        await session.commit()
        await session.refresh(t)
        v = await session.get(SourceVideo, t.video_id)
        return _serialize_task(t, v)


@router.post("/{task_id}/retry")
async def retry_task(task_id: int, payload: RetryTaskRequest, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    orch: PipelineOrchestrator = request.app.state.orchestrator
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        stage_str = payload.start_from or t.failed_stage or TaskStatus.DOWNLOADING.value

    try:
        start_from = TaskStatus(stage_str)
    except ValueError:
        start_from = TaskStatus.DOWNLOADING

    asyncio.create_task(orch.run_task(task_id, start_from=start_from))
    return {"ok": True, "task_id": task_id, "start_from": start_from.value}


@router.post("/{task_id}/skip-tts")
async def skip_tts_and_render(task_id: int, request: Request) -> dict[str, Any]:
    """手动跳过中文配音，保留原视频原声并直接进入 9:16 竖屏精剪阶段。"""
    settings = request.app.state.settings
    orch: PipelineOrchestrator = request.app.state.orchestrator
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        t.tts_skipped = True
        t.audio_path = ""
        t.subtitle_path = ""
        t.error_message = ""
        t.failed_stage = ""
        t.status = TaskStatus.RENDERING
        t.stage_progress = 10
        await session.commit()

    asyncio.create_task(orch.run_task(task_id, start_from=TaskStatus.RENDERING, skip_render_gate=True))
    return {"ok": True, "task_id": task_id, "tts_skipped": True, "start_from": TaskStatus.RENDERING.value}


@router.post("/{task_id}/confirm-script")
async def confirm_script_gate(task_id: int, request: Request) -> dict[str, Any]:
    """通过 STEP 03 人工确认脚本闸门，继续执行配音/跳过配音与精剪。"""
    orch: PipelineOrchestrator = request.app.state.orchestrator
    asyncio.create_task(orch.run_task(task_id, start_from=TaskStatus.TTS, skip_script_gate=True))
    return {"ok": True, "task_id": task_id, "next_stage": TaskStatus.TTS.value}


@router.post("/{task_id}/confirm-render")
async def confirm_render_gate(task_id: int, request: Request) -> dict[str, Any]:
    """通过 STEP 05 人工确认精剪闸门，立即开始 9:16 渲染。"""
    orch: PipelineOrchestrator = request.app.state.orchestrator
    asyncio.create_task(orch.run_task(task_id, start_from=TaskStatus.RENDERING, skip_render_gate=True))
    return {"ok": True, "task_id": task_id, "next_stage": TaskStatus.RENDERING.value}


@router.post("/{task_id}/approve")
async def approve_task(task_id: int, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        t.status = TaskStatus.APPROVED
        await session.commit()
        await session.refresh(t)
        return _serialize_task(t)


async def _purge_task(session: Any, settings: Any, t: CreationTask) -> None:
    """彻底硬删除任务、关联日志、中间产物；若源视频不被其他任务引用，则同步删除其已下载原片文件。"""
    for d in (settings.work_dir / f"task_{t.id}", settings.output_dir / f"task_{t.id}"):
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
    logs = (await session.execute(select(TaskLog).where(TaskLog.task_id == t.id))).scalars().all()
    for lg in logs:
        await session.delete(lg)
    spans = (await session.execute(select(TraceSpan).where(TraceSpan.task_id == t.id))).scalars().all()
    for sp in spans:
        await session.delete(sp)

    video_id = t.video_id
    await session.delete(t)
    await session.flush()

    remaining = (
        await session.execute(select(CreationTask).where(CreationTask.video_id == video_id))
    ).scalars().first()
    if remaining is None:
        v = await session.get(SourceVideo, video_id)
        if v and v.raw_video_path:
            raw_p = Path(v.raw_video_path)
            if raw_p.exists():
                try:
                    raw_p.unlink()
                except OSError:
                    pass
            v.raw_video_path = ""


@router.delete("/failed/clear")
async def clear_failed_tasks(request: Request) -> dict[str, Any]:
    """一键硬删除所有 FAILED 任务记录及无引用的原片/中间文件。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    removed = 0
    async with session_factory() as session:
        failed_tasks = (
            await session.execute(select(CreationTask).where(CreationTask.status == TaskStatus.FAILED))
        ).scalars().all()
        for t in failed_tasks:
            await _purge_task(session, settings, t)
            removed += 1
        await session.commit()
    return {"ok": True, "removed": removed}


@router.delete("/{task_id}")
async def delete_task(task_id: int, request: Request) -> dict[str, Any]:
    """硬删除单条任务记录、关联日志及无引用的原片/中间产物。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        await _purge_task(session, settings, t)
        await session.commit()
    return {"ok": True, "deleted_id": task_id}


@router.get("/{task_id}/media/{filename}")
async def serve_task_media(task_id: int, filename: str, request: Request, download: int = 0) -> FileResponse:
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="非法文件名")
    settings = request.app.state.settings
    file_path = settings.output_dir / f"task_{task_id}" / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="媒体文件不存在")
    if download:
        return FileResponse(path=str(file_path), filename=f"task_{task_id}_{filename}")
    return FileResponse(path=str(file_path))


class PublishMetaRequest(BaseModel):
    selected_title: str | None = None
    tags_csv: str | None = None
    cover_text: str | None = None


class SelectCoverRequest(BaseModel):
    filename: str


@router.patch("/{task_id}/publish-meta")
async def update_publish_meta(
    task_id: int, payload: PublishMetaRequest, request: Request
) -> dict[str, Any]:
    """实时保存审片页微调后的标题、话题标签与封面大字，确保发布内容与预览严格一致。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        if payload.selected_title is not None:
            t.selected_title = payload.selected_title.strip()[:80]
        if payload.tags_csv is not None:
            cleaned = ",".join(
                seg.strip().lstrip("#") for seg in payload.tags_csv.replace("，", ",").split(",") if seg.strip()
            )
            t.tags_csv = cleaned
        if payload.cover_text is not None:
            t.cover_text = payload.cover_text.strip()[:24]
        await session.commit()
        await session.refresh(t)
        return _serialize_task(t)


@router.post("/{task_id}/cover")
async def upload_task_cover(
    task_id: int, request: Request, file: UploadFile = File(...)
) -> dict[str, Any]:
    """上传自定义封面图并标准化为 RGB JPEG 覆盖 cover.jpg。"""
    from io import BytesIO
    from PIL import Image

    settings = request.app.state.settings
    out_dir = settings.output_dir / f"task_{task_id}"
    if not out_dir.exists():
        raise HTTPException(status_code=404, detail="任务输出目录不存在")
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="上传文件为空")
    cover_path = out_dir / "cover.jpg"
    try:
        img = Image.open(BytesIO(raw_bytes)).convert("RGB")
        img.save(cover_path, format="JPEG", quality=92)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无效的图片文件：{exc}")

    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if t:
            t.output_cover_path = str(cover_path)
            await session.commit()
    return {"ok": True, "cover_url": f"/api/tasks/{task_id}/media/cover.jpg?v={int(__import__('time').time())}"}


@router.post("/{task_id}/cover-candidates")
async def generate_cover_candidates(task_id: int, request: Request) -> dict[str, Any]:
    """从成片 15% / 50% / 80% 位置抽取 3 个候选帧并叠加当前封面大字。"""
    import subprocess
    import sys
    import time
    from app.adapters.ffmpeg_editor import FFmpegEditor, _draw_cover_badge

    settings = request.app.state.settings
    out_dir = settings.output_dir / f"task_{task_id}"
    video_path = out_dir / "final_vertical.mp4"
    if not video_path.exists():
        raise HTTPException(status_code=404, detail="成片视频不存在")

    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if not t:
            raise HTTPException(status_code=404, detail="任务不存在")
        cover_text = t.cover_text or t.selected_title or "热点速看"

    editor = FFmpegEditor()
    dur = await editor._probe_duration_sec(video_path)
    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    ts = int(time.time())
    items: list[dict[str, Any]] = []
    for idx, ratio in enumerate((0.15, 0.50, 0.80)):
        sec = round(max(0.2, min(dur - 0.2, dur * ratio)), 2)
        raw_jpg = out_dir / f"cover_cand_{idx}_raw.jpg"
        cand_name = f"cover_cand_{idx}.jpg"
        cand_jpg = out_dir / cand_name
        cmd = [
            "ffmpeg", "-y", "-ss", str(sec), "-i", str(video_path),
            "-frames:v", "1", "-q:v", "2", str(raw_jpg),
        ]
        res = await asyncio.to_thread(
            subprocess.run, cmd, capture_output=True, check=False, creationflags=no_win
        )
        if res.returncode == 0 and raw_jpg.exists():
            await asyncio.to_thread(_draw_cover_badge, raw_jpg, cover_text, cand_jpg)
            try:
                raw_jpg.unlink()
            except OSError:
                pass
            if cand_jpg.exists():
                items.append({
                    "filename": cand_name,
                    "label": f"{int(ratio * 100)}% · {sec:.1f}s",
                    "url": f"/api/tasks/{task_id}/media/{cand_name}?v={ts}",
                })
    return {"ok": True, "candidates": items}


@router.post("/{task_id}/select-cover")
async def select_task_cover(
    task_id: int, payload: SelectCoverRequest, request: Request
) -> dict[str, Any]:
    """将选中的候选帧复制为正式发布封面 cover.jpg。"""
    import time

    name = payload.filename.strip()
    if "/" in name or "\\" in name or ".." in name or not name.startswith("cover_cand_"):
        raise HTTPException(status_code=400, detail="非法候选封面文件名")
    settings = request.app.state.settings
    out_dir = settings.output_dir / f"task_{task_id}"
    src = out_dir / name
    dst = out_dir / "cover.jpg"
    if not src.exists():
        raise HTTPException(status_code=404, detail="候选封面不存在")
    shutil.copy2(src, dst)
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        t = await session.get(CreationTask, task_id)
        if t:
            t.output_cover_path = str(dst)
            await session.commit()
    return {"ok": True, "cover_url": f"/api/tasks/{task_id}/media/cover.jpg?v={int(time.time())}"}


@router.post("/{task_id}/open-output")
async def open_task_output(task_id: int, request: Request) -> dict[str, Any]:
    """在系统文件管理器中打开成片输出目录并高亮选中 final_vertical.mp4，方便手动上传。"""
    import subprocess
    import sys

    settings = request.app.state.settings
    out_dir = settings.output_dir / f"task_{task_id}"
    video_file = out_dir / "final_vertical.mp4"
    if not out_dir.exists():
        raise HTTPException(status_code=404, detail="成片输出目录不存在")
    if sys.platform == "win32":
        if video_file.exists():
            subprocess.Popen(["explorer", "/select,", str(video_file)])
        else:
            subprocess.Popen(["explorer", str(out_dir)])
    return {"ok": True, "path": str(video_file if video_file.exists() else out_dir)}


@router.get("/{task_id}/traces")
async def task_traces(task_id: int, request: Request, run_id: str = "") -> dict[str, Any]:
    """返回单个任务的 LangGraph 全链路 Trace Span（支持按 run_id 区分重跑批次）。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(TraceSpan).where(TraceSpan.task_id == task_id).order_by(TraceSpan.id)
            )
        ).scalars().all()

    run_order: list[str] = []
    for r in rows:
        rid = r.run_id or "legacy"
        if rid not in run_order:
            run_order.append(rid)

    selected_run = run_id.strip() if run_id and run_id.strip() in run_order else (run_order[-1] if run_order else "")
    selected_rows = [r for r in rows if (r.run_id or "legacy") == selected_run] if selected_run else []

    spans: list[dict[str, Any]] = []
    total_ms = 0
    llm_calls = 0
    for r in selected_rows:
        detail_obj: Any = None
        if r.detail_json:
            try:
                detail_obj = json.loads(r.detail_json)
            except json.JSONDecodeError:
                detail_obj = {"raw": r.detail_json}
        total_ms += int(r.duration_ms or 0)
        if r.kind == "llm":
            llm_calls += 1
        spans.append(
            {
                "id": r.id,
                "task_id": r.task_id,
                "run_id": r.run_id or "legacy",
                "parent_span_id": r.parent_span_id,
                "node": r.node,
                "kind": r.kind,
                "name": r.name,
                "status": r.status,
                "duration_ms": int(r.duration_ms or 0),
                "input_summary": r.input_summary,
                "output_summary": r.output_summary,
                "detail": detail_obj,
                "started_at": r.started_at.isoformat() if r.started_at else None,
                "ended_at": r.ended_at.isoformat() if r.ended_at else None,
            }
        )

    return {
        "task_id": task_id,
        "run_id": selected_run,
        "runs": run_order,
        "total_duration_ms": total_ms,
        "llm_calls": llm_calls,
        "spans": spans,
    }


@router.get("/{task_id}/logs")
async def task_logs(task_id: int, request: Request, limit: int = 120) -> list[dict[str, Any]]:
    """返回单个任务的 LangGraph 节点执行 / Critic 评审 / 人工闸门事件（按时间正序）。"""
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    limit = max(1, min(500, limit))
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(TaskLog)
                .where(TaskLog.task_id == task_id)
                .order_by(desc(TaskLog.id))
                .limit(limit)
            )
        ).scalars().all()
        return [
            {
                "id": r.id,
                "task_id": r.task_id,
                "stage": r.stage,
                "level": r.level,
                "message": r.message,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in reversed(rows)
        ]


@router.get("/logs/recent")
async def recent_logs(request: Request, limit: int = 80) -> list[dict[str, Any]]:
    settings = request.app.state.settings
    session_factory = get_session_factory(settings.db_url)
    async with session_factory() as session:
        rows = (await session.execute(select(TaskLog).order_by(desc(TaskLog.id)).limit(limit))).scalars().all()
        return [
            {
                "id": r.id,
                "task_id": r.task_id,
                "stage": r.stage,
                "level": r.level,
                "message": r.message,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in reversed(rows)
        ]
