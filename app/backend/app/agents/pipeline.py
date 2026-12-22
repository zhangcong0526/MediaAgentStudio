from __future__ import annotations

import json
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypedDict

from app.adapters.editor_base import VideoEditor
from app.adapters.ffmpeg_editor import FFmpegEditor
from app.adapters.llm_providers import build_llm_provider
from app.adapters.transcriber import TranscriptResult, TranscriptSegment, WhisperTranscriber
from app.adapters.tts_base import TTSProvider
from app.agents.clip_selector import CLIP_MODE_LABELS, ClipSelectorAgent, format_mmss
from app.agents.critic import CriticAgent
from app.agents.radar import RadarAgent
from app.agents.scriptwriter import ScriptResult, ScriptwriterAgent
from app.core.config import AppSettings
from app.core.locks import locks
from app.core.log_bus import LogBus
from app.models.db import get_session_factory
from app.models.entities import CreationTask, SourceVideo, TaskStatus, TraceSpan


_MAX_DETAIL_CHARS = 4096


def _clip_detail_json(detail: dict[str, Any] | None) -> str:
    if not detail:
        return ""
    try:
        raw = json.dumps(detail, ensure_ascii=False)
    except Exception:
        return ""
    if len(raw) <= _MAX_DETAIL_CHARS:
        return raw
    return raw[: _MAX_DETAIL_CHARS - 20] + "...(truncated)"


def _is_chinese_source(language: str, title: str = "", transcript: str = "") -> bool:
    """判断源视频本来是否为中文（Whisper 语言码 zh/yue/cmn，文本中文占比 >= 30%，或空转写 MV 标题含 >= 4 个汉字）。"""
    lang = (language or "").lower().strip()
    if lang in ("zh", "zh-cn", "zh-tw", "yue", "cmn", "chinese"):
        return True
    sample = (transcript or "")[:400] or title
    if not sample:
        return False
    cjk = sum(1 for ch in sample if "\u4e00" <= ch <= "\u9fff")
    if (cjk / max(1, len(sample))) >= 0.30:
        return True
    # 中文 MV / 双语标题且 Whisper 未识别出歌词时，按标题汉字数兜底识别
    if not (transcript or "").strip() and title:
        title_cjk = sum(1 for ch in title if "\u4e00" <= ch <= "\u9fff")
        if title_cjk >= 4:
            return True
    return False


class PipelineState(TypedDict, total=False):
    task_id: int
    run_id: str
    video_id: int
    video_meta: dict[str, Any]
    start_from: str
    current_stage: str
    skip_script_gate: bool
    skip_render_gate: bool

    raw_path: str
    transcript_text: str
    transcript_segments: list[dict[str, Any]]
    source_language: str
    script_dict: dict[str, Any]
    critic_score: int
    critic_feedback: str
    rewrite_rounds: int
    should_rewrite: bool
    tts_skipped: bool
    audio_path: str
    ass_path: str
    cover_text: str
    output_video_path: str
    output_cover_path: str
    max_duration_sec: int
    clip_mode: str
    paused_status: str


class PipelineOrchestrator:
    """基于 LangGraph StateGraph 的多 Agent 二创编排引擎（含 Critic 自动审稿循环与人工确认闸门）。"""

    def __init__(
        self,
        settings: AppSettings,
        log_bus: LogBus,
        radar: RadarAgent | None = None,
        transcriber: WhisperTranscriber | None = None,
        scriptwriter: ScriptwriterAgent | None = None,
        critic: CriticAgent | None = None,
        tts: TTSProvider | None = None,
        editor: VideoEditor | None = None,
    ) -> None:
        self.settings = settings
        self.log_bus = log_bus
        self.radar = radar or RadarAgent(settings=settings)
        self.transcriber = transcriber or WhisperTranscriber(
            model_size=settings.whisper_model,
            cache_dir=settings.cache_dir / "huggingface",
        )
        self._custom_scriptwriter = scriptwriter
        self._custom_critic = critic
        self._custom_tts = tts
        self.editor = editor or FFmpegEditor()
        self._graph: Any = None

    def _get_tts(self) -> TTSProvider:
        if self._custom_tts is not None:
            return self._custom_tts
        from app.adapters.doubao_tts_provider import DoubaoTTSProvider, FallbackTTSProvider
        from app.adapters.edge_tts_provider import EdgeTTSProvider

        edge = EdgeTTSProvider()
        doubao_key = (self.settings.doubao_tts_api_key or "").strip()
        provider = (self.settings.tts_provider or "edge_tts").lower()

        if doubao_key:
            doubao = DoubaoTTSProvider(
                api_key=doubao_key,
                resource_id=self.settings.doubao_tts_resource_id,
                default_voice=self.settings.doubao_tts_voice,
            )
            if provider == "doubao":
                # 主力豆包，失败回退 edge-tts（edge-tts 内部还自带 Windows 离线 SAPI 兜底）
                return FallbackTTSProvider(
                    primary=doubao,
                    fallback=edge,
                    fallback_voice=self.settings.tts_voice,
                    fallback_name="edge-tts",
                )
            # 默认：主力 edge-tts → 第一备用 豆包语音 2.0 → 最终兜底 Windows 离线 SAPI
            edge_no_sapi = EdgeTTSProvider(allow_sapi_fallback=False)
            return FallbackTTSProvider(
                primary=edge_no_sapi,
                fallback=FallbackTTSProvider(
                    primary=doubao,
                    fallback=edge,
                    fallback_voice=self.settings.tts_voice,
                    fallback_name="windows-sapi",
                ),
                fallback_voice=self.settings.doubao_tts_voice,
                fallback_name="doubao-tts-2.0",
            )
        return edge

    @property
    def tts(self) -> TTSProvider:
        return self._get_tts()

    def _ensure_graph(self) -> Any:
        if self._graph is None:
            self._graph = self._build_graph()
        return self._graph

    def _get_scriptwriter(self) -> ScriptwriterAgent:
        if self._custom_scriptwriter is not None:
            return self._custom_scriptwriter
        return ScriptwriterAgent(llm=build_llm_provider(self.settings))

    def _get_critic(self) -> CriticAgent:
        if self._custom_critic is not None:
            return self._custom_critic
        return CriticAgent(
            llm=build_llm_provider(self.settings),
            min_score=self.settings.critic_min_score,
        )

    def _get_clip_selector(self) -> ClipSelectorAgent:
        try:
            return ClipSelectorAgent(llm=build_llm_provider(self.settings))
        except Exception:
            return ClipSelectorAgent(llm=None)

    async def create_task(
        self,
        video_id: int,
        target_platform: str = "weixin_channels",
        publish_mode: str | None = None,
    ) -> CreationTask:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            video = await session.get(SourceVideo, video_id)
            if not video:
                raise ValueError(f"源视频不存在：video_id={video_id}")
            task = CreationTask(
                video_id=video_id,
                status=TaskStatus.PENDING,
                target_platform=target_platform,
                publish_mode=publish_mode or self.settings.default_publish_mode,
                max_duration_sec=max(0, int(self.settings.render_max_duration_sec)),
                clip_mode=self.settings.render_clip_mode or "single_highlight",
            )
            session.add(task)
            await session.commit()
            await session.refresh(task)
            await self.log_bus.publish(
                f"创建二创任务 #{task.id}（源视频：{video.title[:40]}）",
                stage="PIPELINE",
                task_id=task.id,
            )
            return task

    async def _set_status(
        self,
        task_id: int,
        status: TaskStatus,
        error_message: str = "",
        failed_stage: str = "",
        stage_progress: int = 0,
    ) -> None:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            t = await session.get(CreationTask, task_id)
            if t:
                t.status = status
                t.stage_progress = max(0, min(100, int(stage_progress)))
                t.error_message = error_message
                if failed_stage:
                    t.failed_stage = failed_stage
                await session.commit()

    def _build_graph(self):
        # 懒加载 langgraph，避免桌面端冷启动白等 ~2s
        from langgraph.graph import END, StateGraph

        graph = StateGraph(PipelineState)
        graph.add_node("download", self._node_download)
        graph.add_node("transcribe", self._node_transcribe)
        graph.add_node("scriptwriter", self._node_scriptwriter)
        graph.add_node("critic", self._node_critic)
        graph.add_node("tts", self._node_tts)
        graph.add_node("render", self._node_render)

        graph.set_conditional_entry_point(
            self._entry_router,
            {
                "download": "download",
                "transcribe": "transcribe",
                "scriptwriter": "scriptwriter",
                "tts": "tts",
                "render": "render",
            },
        )
        graph.add_edge("download", "transcribe")
        graph.add_edge("transcribe", "scriptwriter")
        graph.add_edge("scriptwriter", "critic")
        graph.add_conditional_edges(
            "critic",
            self._after_critic_router,
            {
                "rewrite": "scriptwriter",
                "pause_script": END,
                "tts": "tts",
            },
        )
        graph.add_conditional_edges(
            "tts",
            self._after_tts_router,
            {
                "pause_render": END,
                "render": "render",
            },
        )
        graph.add_edge("render", END)
        return graph.compile()

    def _entry_router(self, state: PipelineState) -> str:
        sf = state.get("start_from") or TaskStatus.DOWNLOADING.value
        mapping = {
            TaskStatus.DOWNLOADING.value: "download",
            TaskStatus.TRANSCRIBING.value: "transcribe",
            TaskStatus.SCRIPTING.value: "scriptwriter",
            TaskStatus.TTS.value: "tts",
            TaskStatus.RENDERING.value: "render",
        }
        return mapping.get(sf, "download")

    def _llm_label(self) -> str:
        prov = (self.settings.llm_provider or "gemini_cli").lower()
        if prov == "deepseek":
            return f"deepseek/{self.settings.deepseek_model}"
        if prov == "gemini_api":
            return f"gemini_api/{self.settings.gemini_model.strip() or 'gemini-2.5-flash'}"
        m = self.settings.gemini_model.strip()
        return f"gemini_cli/{m}" if m else "gemini_cli/default"

    @asynccontextmanager
    async def _trace_span(
        self,
        state: PipelineState,
        node: str,
        kind: str,
        name: str,
        input_summary: str = "",
        detail: dict[str, Any] | None = None,
    ):
        """轻量 SQLite Span 埋点：自动记录运行中/完成/失败耗时与输入输出摘要（detail 截断至 4KB）。"""
        task_id = state["task_id"]
        run_id = state.get("run_id") or ""
        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()
        meta: dict[str, Any] = {
            "status": "ok",
            "output_summary": "",
            "detail": dict(detail or {}),
        }
        span_id: int | None = None
        sf = get_session_factory(self.settings.db_url)
        try:
            async with sf() as session:
                sp = TraceSpan(
                    task_id=task_id,
                    run_id=run_id,
                    node=node,
                    kind=kind,
                    name=name[:64],
                    status="running",
                    input_summary=input_summary[:400],
                    detail_json=_clip_detail_json(meta["detail"]),
                    started_at=started_at,
                )
                session.add(sp)
                await session.commit()
                await session.refresh(sp)
                span_id = sp.id
        except Exception:
            pass

        try:
            yield meta
        except Exception as exc:
            meta["status"] = "error"
            meta["output_summary"] = str(exc)[:380]
            meta["detail"]["error"] = str(exc)[:600]
            raise
        finally:
            dur_ms = int(round((time.perf_counter() - t0) * 1000))
            if span_id is not None:
                try:
                    async with sf() as session:
                        sp = await session.get(TraceSpan, span_id)
                        if sp:
                            sp.status = str(meta.get("status") or "ok")
                            if meta.get("name"):
                                sp.name = str(meta["name"])[:64]
                            sp.duration_ms = max(0, dur_ms)
                            sp.output_summary = str(meta.get("output_summary") or "")[:400]
                            sp.detail_json = _clip_detail_json(meta.get("detail"))
                            sp.ended_at = datetime.now(timezone.utc)
                            await session.commit()
                except Exception:
                    pass

    async def _node_download(self, state: PipelineState) -> dict[str, Any]:
        task_id = state["task_id"]
        video_id = state["video_id"]
        await self._set_status(task_id, TaskStatus.DOWNLOADING, stage_progress=15)
        await self.log_bus.publish("开始通过 yt-dlp 下载海外原片...", stage="DOWNLOADING", task_id=task_id)
        async with self._trace_span(
            state,
            node="download",
            kind="tool",
            name="yt-dlp",
            input_summary=f"video_id={video_id} · {str(state.get('video_meta', {}).get('title') or '')[:80]}",
            detail={"video_id": video_id, "proxy": self.settings.proxy_url},
        ) as sp:
            raw_path = await self.radar.download_source(video_id)
            size_mb = round(raw_path.stat().st_size / (1024 * 1024), 2) if raw_path.exists() else 0.0
            sp["output_summary"] = f"{raw_path.name} ({size_mb} MB)"
            sp["detail"]["raw_path"] = str(raw_path)
            sp["detail"]["size_mb"] = size_mb
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            db_video = await session.get(SourceVideo, video_id)
            if db_video and not db_video.raw_video_path:
                db_video.raw_video_path = str(raw_path)
                await session.commit()
        await self._set_status(task_id, TaskStatus.DOWNLOADING, stage_progress=100)
        await self.log_bus.publish(f"原片下载完成：{raw_path.name}", stage="DOWNLOADING", task_id=task_id)
        return {"raw_path": str(raw_path), "current_stage": TaskStatus.DOWNLOADING.value}

    async def _node_transcribe(self, state: PipelineState) -> dict[str, Any]:
        task_id = state["task_id"]
        raw_path = Path(state["raw_path"]) if state.get("raw_path") else await self.radar.download_source(state["video_id"])
        await self._set_status(task_id, TaskStatus.TRANSCRIBING, stage_progress=20)
        await self.log_bus.publish("等待 GPU 锁并启动 faster-whisper 语音转写...", stage="TRANSCRIBING", task_id=task_id)
        async with self._trace_span(
            state,
            node="transcribe",
            kind="tool",
            name=f"faster-whisper/{self.settings.whisper_model}",
            input_summary=f"file={raw_path.name}",
            detail={"model": self.settings.whisper_model, "file": raw_path.name},
        ) as sp:
            async with locks.acquire_gpu(timeout_sec=120.0):
                await self._set_status(task_id, TaskStatus.TRANSCRIBING, stage_progress=45)
                tr = await self.transcriber.transcribe(raw_path)
            sp["output_summary"] = f"设备={tr.device_used} · 语言={tr.language} · {len(tr.segments)}句 / {len(tr.full_text)}字"
            sp["detail"].update(
                {
                    "device": tr.device_used,
                    "language": tr.language,
                    "segment_count": len(tr.segments),
                    "char_count": len(tr.full_text),
                    "preview": tr.full_text[:300],
                }
            )
        seg_dicts = [
            {"start": round(float(s.start), 2), "end": round(float(s.end), 2), "text": s.text}
            for s in tr.segments
        ]
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            t = await session.get(CreationTask, task_id)
            if t:
                t.transcript_text = tr.full_text
                t.transcript_segments_json = json.dumps(seg_dicts, ensure_ascii=False)
                t.source_language = tr.language
                t.stage_progress = 100
                await session.commit()
        await self.log_bus.publish(
            f"转写完成（设备：{tr.device_used}，语言：{tr.language}，共 {len(tr.segments)} 句）",
            stage="TRANSCRIBING",
            task_id=task_id,
        )
        return {
            "raw_path": str(raw_path),
            "transcript_text": tr.full_text,
            "transcript_segments": seg_dicts,
            "source_language": tr.language,
            "current_stage": TaskStatus.TRANSCRIBING.value,
        }

    async def _node_scriptwriter(self, state: PipelineState) -> dict[str, Any]:
        task_id = state["task_id"]
        feedback = state.get("critic_feedback") or ""
        rounds = int(state.get("rewrite_rounds") or 0)
        await self._set_status(task_id, TaskStatus.SCRIPTING, stage_progress=25)
        if feedback:
            await self.log_bus.publish(
                f"Critic 打回重写（第 {rounds} 轮）：根据评审意见优化口播脚本...",
                stage="SCRIPTING",
                task_id=task_id,
            )
        else:
            await self.log_bus.publish(
                f"调用二创编导 Agent（引擎：{self.settings.llm_provider}）重写高完播口播稿...",
                stage="SCRIPTING",
                task_id=task_id,
            )

        txt = state.get("transcript_text") or ""
        lang = state.get("source_language") or "unknown"
        tr = TranscriptResult(lang, txt, [TranscriptSegment(0.0, 1.0, txt)], "cached")
        sw = self._get_scriptwriter()
        async with self._trace_span(
            state,
            node="scriptwriter",
            kind="llm",
            name=self._llm_label(),
            input_summary=f"转写 {len(txt)}字 · 语言={lang}" + (f" · 打回第{rounds}轮重写" if feedback else " · 初稿"),
            detail={"provider": self.settings.llm_provider, "rewrite_round": rounds, "feedback_in": feedback[:300]},
        ) as sp:
            try:
                script_res = await sw.generate(tr, state["video_meta"], feedback=feedback)
            except TypeError:
                # 兼容测试中未接收 feedback 参数的旧 mock
                script_res = await sw.generate(tr, state["video_meta"])
            sp["output_summary"] = f"主标题：{script_res.titles[0]} · {len(script_res.narration_segments)}句"
            sp["detail"].update(
                {
                    "hook_line": script_res.hook_line,
                    "titles": script_res.titles,
                    "cover_text": script_res.cover_text,
                    "tags": script_res.tags,
                    "segment_count": len(script_res.narration_segments),
                }
            )

        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            t = await session.get(CreationTask, task_id)
            if t:
                t.hook_line = script_res.hook_line
                t.script_json = json.dumps(script_res.to_dict(), ensure_ascii=False)
                t.selected_title = script_res.titles[0]
                t.tags_csv = ",".join(script_res.tags)
                t.cover_text = script_res.cover_text
                t.stage_progress = 85
                await session.commit()
        await self.log_bus.publish(
            f"二创脚本已生成，主标题：{script_res.titles[0]}",
            stage="SCRIPTING",
            task_id=task_id,
        )
        return {
            "script_dict": script_res.to_dict(),
            "cover_text": script_res.cover_text,
            "current_stage": TaskStatus.SCRIPTING.value,
        }

    async def _node_critic(self, state: PipelineState) -> dict[str, Any]:
        task_id = state["task_id"]
        if not self.settings.enable_critic_loop and self._custom_critic is None:
            await self._set_status(task_id, TaskStatus.SCRIPTING, stage_progress=100)
            return {
                "critic_score": self.settings.critic_min_score,
                "critic_feedback": "",
                "should_rewrite": False,
                "current_stage": TaskStatus.SCRIPTING.value,
            }

        sd = state.get("script_dict") or {}
        script_res = ScriptResult(
            hook_line=str(sd.get("hook_line") or ""),
            narration_segments=list(sd.get("narration_segments") or []),
            titles=list(sd.get("titles") or []),
            tags=list(sd.get("tags") or []),
            cover_text=str(sd.get("cover_text") or ""),
        )
        async with self._trace_span(
            state,
            node="critic",
            kind="llm",
            name=self._llm_label(),
            input_summary=f"评审 {len(script_res.narration_segments)}句脚本 · 及格线 {self.settings.critic_min_score}",
            detail={"title": (script_res.titles or [""])[0], "hook_line": script_res.hook_line, "min_score": self.settings.critic_min_score},
        ) as sp:
            review = await self._get_critic().review(script_res, state["video_meta"])
            sp["output_summary"] = f"{review.score}/100 · {'通过' if review.passed else '打回'} · {review.feedback[:120]}"
            sp["detail"].update({"score": review.score, "passed": review.passed, "feedback": review.feedback})
        rounds = int(state.get("rewrite_rounds") or 0)
        will_rewrite = (
            not review.passed
            and self.settings.enable_critic_loop
            and rounds < self.settings.critic_max_rounds
        )
        new_rounds = rounds + 1 if will_rewrite else rounds

        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            t = await session.get(CreationTask, task_id)
            if t:
                t.critic_score = review.score
                t.critic_feedback = review.feedback
                t.rewrite_rounds = new_rounds
                t.stage_progress = 100
                await session.commit()

        await self.log_bus.publish(
            f"Critic 爆款评审：{review.score}/100（{'通过' if review.passed else '打回重写' if will_rewrite else '达到上限放行'}）· {review.feedback}",
            stage="CRITIC",
            level="INFO" if review.passed else "WARN",
            task_id=task_id,
        )
        return {
            "critic_score": review.score,
            "critic_feedback": review.feedback,
            "rewrite_rounds": new_rounds,
            "should_rewrite": will_rewrite,
            "current_stage": TaskStatus.SCRIPTING.value,
        }

    def _after_critic_router(self, state: PipelineState) -> str:
        # 是否打回重写完全由 _node_critic 本轮显式决定，避免达到 critic_max_rounds 上限后仍无限回流
        if state.get("should_rewrite"):
            return "rewrite"
        if self.settings.pause_after_script and not state.get("skip_script_gate"):
            return "pause_script"
        return "tts"

    async def _node_tts(self, state: PipelineState) -> dict[str, Any]:
        task_id = state["task_id"]
        work_dir = self.settings.work_dir / f"task_{task_id}"
        work_dir.mkdir(parents=True, exist_ok=True)
        detected_lang = state.get("source_language") or ""
        cached_txt = state.get("transcript_text") or ""
        skip_tts = _is_chinese_source(detected_lang, state["video_meta"].get("title", ""), cached_txt)

        session_factory = get_session_factory(self.settings.db_url)
        if skip_tts:
            async with session_factory() as session:
                t = await session.get(CreationTask, task_id)
                if t:
                    t.tts_skipped = True
                    t.audio_path = ""
                    t.subtitle_path = ""
                    t.stage_progress = 100
                    await session.commit()
            await self.log_bus.publish(
                f"检测到原视频已是中文（{detected_lang or 'zh'}），自动跳过中文配音并保留原声进入 9:16 精剪",
                stage="TTS",
                task_id=task_id,
            )
            return {
                "tts_skipped": True,
                "audio_path": "",
                "ass_path": "",
                "current_stage": TaskStatus.TTS.value,
            }

        active_tts_provider = (self.settings.tts_provider or "edge_tts").lower()
        use_doubao = active_tts_provider == "doubao" and bool((self.settings.doubao_tts_api_key or "").strip())
        active_voice = self.settings.doubao_tts_voice if use_doubao else self.settings.tts_voice
        active_label = "doubao-tts" if use_doubao else "edge-tts"
        await self._set_status(task_id, TaskStatus.TTS, stage_progress=20)
        await self.log_bus.publish(
            f"合成中文配音与动态字幕（引擎：{active_label} · 音色：{active_voice}）...",
            stage="TTS",
            task_id=task_id,
        )
        sd = state.get("script_dict") or {}
        segments = list(sd.get("narration_segments") or [])
        async with self._trace_span(
            state,
            node="tts",
            kind="tool",
            name=f"{active_label}/{active_voice}",
            input_summary=f"{len(segments)}句口播脚本",
            detail={"provider": active_label, "voice": active_voice, "segment_count": len(segments)},
        ) as sp:
            await self._set_status(task_id, TaskStatus.TTS, stage_progress=55)
            tts_out = await self.tts.synthesize(segments, work_dir, voice=active_voice)
            sp["output_summary"] = f"时长 {tts_out.duration_sec}s · 音轨+ASS字幕就绪"
            sp["detail"].update({"duration_sec": tts_out.duration_sec, "audio_path": str(tts_out.audio_path)})
        async with session_factory() as session:
            t = await session.get(CreationTask, task_id)
            if t:
                t.tts_skipped = False
                t.audio_path = str(tts_out.audio_path)
                t.subtitle_path = str(tts_out.ass_path)
                t.stage_progress = 100
                await session.commit()
        await self.log_bus.publish(f"配音与字幕就绪（时长 {tts_out.duration_sec}s）", stage="TTS", task_id=task_id)
        return {
            "tts_skipped": False,
            "audio_path": str(tts_out.audio_path),
            "ass_path": str(tts_out.ass_path),
            "current_stage": TaskStatus.TTS.value,
        }

    def _after_tts_router(self, state: PipelineState) -> str:
        if self.settings.pause_before_render and not state.get("skip_render_gate"):
            return "pause_render"
        return "render"

    async def _node_render(self, state: PipelineState) -> dict[str, Any]:
        task_id = state["task_id"]
        out_dir = self.settings.output_dir / f"task_{task_id}"
        out_dir.mkdir(parents=True, exist_ok=True)
        raw_path = Path(state["raw_path"]) if state.get("raw_path") else await self.radar.download_source(state["video_id"])
        audio_path = Path(state["audio_path"]) if (state.get("audio_path") and not state.get("tts_skipped")) else None
        ass_path = Path(state["ass_path"]) if (state.get("ass_path") and not state.get("tts_skipped")) else None
        cover_text = state.get("cover_text") or "热点速看"

        max_dur = max(0, int(state.get("max_duration_sec", self.settings.render_max_duration_sec) or 0))
        clip_mode = str(state.get("clip_mode") or self.settings.render_clip_mode or "single_highlight")
        clip_tuples: list[tuple[float, float]] | None = None
        session_factory = get_session_factory(self.settings.db_url)

        if audio_path is None and clip_mode != "full" and max_dur > 0:
            raw_segs = state.get("transcript_segments") or []
            ts_segs = [
                TranscriptSegment(
                    start=float(s.get("start", 0.0)),
                    end=float(s.get("end", 0.0)),
                    text=str(s.get("text") or ""),
                )
                for s in raw_segs
                if isinstance(s, dict)
            ]
            selector = self._get_clip_selector()
            async with self._trace_span(
                state,
                node="clip_selector",
                kind="llm",
                name=self._llm_label(),
                input_summary=f"风格={clip_mode} · 目标={max_dur}s · 字幕 {len(ts_segs)}句",
                detail={"mode": clip_mode, "target_sec": max_dur, "transcript_segments": len(ts_segs)},
            ) as sp:
                plan = await selector.select(
                    segments=ts_segs,
                    target_sec=max_dur,
                    mode=clip_mode,
                    video_title=str(state.get("video_meta", {}).get("title") or ""),
                )
                sp["output_summary"] = (
                    f"{'AI' if plan.used_ai else '兜底'} · {len(plan.segments)}段 / {plan.total_duration:.0f}s · {plan.reason[:120]}"
                )
                sp["detail"].update(plan.to_dict())
            async with session_factory() as session:
                t = await session.get(CreationTask, task_id)
                if t:
                    t.clip_plan_json = json.dumps(plan.to_dict(), ensure_ascii=False)
                    await session.commit()
            if plan.segments:
                clip_tuples = [(s.start_sec, s.end_sec) for s in plan.segments]
                span_text = " + ".join(f"{format_mmss(s.start_sec)}-{format_mmss(s.end_sec)}" for s in plan.segments)
                label = CLIP_MODE_LABELS.get(plan.mode, plan.mode)
                await self.log_bus.publish(
                    f"AI 选段 [{label}]：{span_text}（共 {plan.total_duration:.0f}s）· {plan.reason}",
                    stage="RENDERING",
                    task_id=task_id,
                )
            else:
                await self.log_bus.publish(
                    f"保留完整原片：{plan.reason}",
                    stage="RENDERING",
                    task_id=task_id,
                )

        dur_hint = (
            f"AI 选段 {len(clip_tuples)} 段"
            if clip_tuples
            else (f"上限 {max_dur}s" if max_dur > 0 and clip_mode != "full" else "完整时长")
        )
        await self._set_status(task_id, TaskStatus.RENDERING, stage_progress=10)
        await self.log_bus.publish(f"等待 GPU 锁并执行 FFmpeg 9:16 竖屏重构渲染（{dur_hint}）...", stage="RENDERING", task_id=task_id)

        async def _report_render_progress(pct: int) -> None:
            # 将 FFmpeg 0~100% 映射到 15~98%，避免卡在 60% 直接跳 100%
            mapped = max(15, min(98, 15 + int(pct * 0.83)))
            await self._set_status(task_id, TaskStatus.RENDERING, stage_progress=mapped)

        async with self._trace_span(
            state,
            node="render",
            kind="tool",
            name="ffmpeg",
            input_summary=f"9:16 竖屏 · {dur_hint} · {'保留原声' if audio_path is None else '中文配音'}",
            detail={"clip_mode": clip_mode, "max_duration_sec": max_dur, "clip_segments": clip_tuples or []},
        ) as sp:
            async with locks.acquire_gpu(timeout_sec=120.0):
                await self._set_status(task_id, TaskStatus.RENDERING, stage_progress=15)
                try:
                    render_out = await self.editor.render_vertical(
                        raw_video=raw_path,
                        audio_path=audio_path,
                        ass_path=ass_path,
                        cover_text=cover_text,
                        out_dir=out_dir,
                        max_duration_sec=max_dur if clip_mode != "full" else 0,
                        clip_segments=clip_tuples,
                        on_progress=_report_render_progress,
                    )
                except TypeError:
                    render_out = await self.editor.render_vertical(
                        raw_video=raw_path,
                        audio_path=audio_path,
                        ass_path=ass_path,
                        cover_text=cover_text,
                        out_dir=out_dir,
                    )
            sp["name"] = f"ffmpeg/{render_out.encoder_used}"
            sp["output_summary"] = f"编码器={render_out.encoder_used} · {render_out.video_path.name}"
            sp["detail"].update({"encoder": render_out.encoder_used, "output_video": str(render_out.video_path)})

        final_status = (
            TaskStatus.APPROVED if self.settings.auto_approve_publish else TaskStatus.READY_FOR_REVIEW
        )
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            t = await session.get(CreationTask, task_id)
            if t:
                t.output_video_path = str(render_out.video_path)
                t.output_cover_path = str(render_out.cover_path)
                t.status = final_status
                t.stage_progress = 100
                t.failed_stage = ""
                t.error_message = ""
                await session.commit()
        await self.log_bus.publish(
            f"成片渲染完成（编码器：{render_out.encoder_used}），已进入 {final_status.value}",
            stage="RENDERING",
            task_id=task_id,
        )
        return {
            "output_video_path": str(render_out.video_path),
            "output_cover_path": str(render_out.cover_path),
            "current_stage": final_status.value,
        }

    async def run_task(
        self,
        task_id: int,
        start_from: TaskStatus | None = None,
        skip_script_gate: bool = False,
        skip_render_gate: bool = False,
    ) -> CreationTask | None:
        session_factory = get_session_factory(self.settings.db_url)
        if not locks.try_start_task(task_id):
            await self.log_bus.publish(
                f"任务 #{task_id} 正在运行中，已忽略重复触发的运行请求",
                stage="PIPELINE",
                task_id=task_id,
            )
            async with session_factory() as session:
                return await session.get(CreationTask, task_id)
        try:
            return await self._run_task_inner(
                task_id=task_id,
                start_from=start_from,
                skip_script_gate=skip_script_gate,
                skip_render_gate=skip_render_gate,
            )
        finally:
            locks.finish_task(task_id)

    async def _run_task_inner(
        self,
        task_id: int,
        start_from: TaskStatus | None = None,
        skip_script_gate: bool = False,
        skip_render_gate: bool = False,
    ) -> CreationTask | None:
        session_factory = get_session_factory(self.settings.db_url)
        async with session_factory() as session:
            task = await session.get(CreationTask, task_id)
            if not task:
                raise ValueError(f"任务不存在：task_id={task_id}")
            video = await session.get(SourceVideo, task.video_id)
            if not video:
                raise ValueError(f"源视频不存在：video_id={task.video_id}")
            script_dict = json.loads(task.script_json) if task.script_json else {}
            try:
                ts_list = json.loads(getattr(task, "transcript_segments_json", "") or "[]")
            except json.JSONDecodeError:
                ts_list = []
            run_id = f"{datetime.now().strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
            initial_state: PipelineState = {
                "task_id": task_id,
                "run_id": run_id,
                "video_id": video.id,
                "video_meta": {"id": video.id, "title": video.title, "author": video.author},
                "start_from": (start_from or TaskStatus.DOWNLOADING).value,
                "skip_script_gate": skip_script_gate,
                "skip_render_gate": skip_render_gate,
                "raw_path": video.raw_video_path or "",
                "transcript_text": task.transcript_text or "",
                "transcript_segments": ts_list if isinstance(ts_list, list) else [],
                "source_language": task.source_language or "",
                "script_dict": script_dict,
                "critic_score": int(task.critic_score or 0),
                "critic_feedback": task.critic_feedback or "",
                "rewrite_rounds": int(task.rewrite_rounds or 0),
                "tts_skipped": bool(task.tts_skipped),
                "audio_path": task.audio_path or "",
                "ass_path": task.subtitle_path or "",
                "cover_text": task.cover_text or "",
                "max_duration_sec": max(0, int(getattr(task, "max_duration_sec", self.settings.render_max_duration_sec) or 0)),
                "clip_mode": str(getattr(task, "clip_mode", "") or self.settings.render_clip_mode or "single_highlight"),
            }

        try:
            final_state = await self._ensure_graph().ainvoke(initial_state)
            # 若命中人工确认闸门，落库暂停状态
            if (
                self.settings.pause_after_script
                and not skip_script_gate
                and not final_state.get("output_video_path")
                and final_state.get("current_stage") == TaskStatus.SCRIPTING.value
            ):
                await self._set_status(task_id, TaskStatus.WAITING_SCRIPT, stage_progress=100)
                await self.log_bus.publish(
                    "已暂停在「STEP 03 人工确认脚本」闸门，确认/微调后点「确认脚本 →」继续",
                    stage="GATE",
                    task_id=task_id,
                )
            elif (
                self.settings.pause_before_render
                and not skip_render_gate
                and not final_state.get("output_video_path")
                and final_state.get("current_stage") == TaskStatus.TTS.value
            ):
                await self._set_status(task_id, TaskStatus.WAITING_RENDER, stage_progress=100)
                await self.log_bus.publish(
                    "已暂停在「STEP 05 人工确认精剪」闸门，确认策略后点「开始精剪 →」继续",
                    stage="GATE",
                    task_id=task_id,
                )
        except Exception as exc:
            failed_stage = (start_from or TaskStatus.DOWNLOADING).value
            try:
                async with session_factory() as session:
                    cur = await session.get(CreationTask, task_id)
                    if cur and cur.status and cur.status not in (
                        TaskStatus.FAILED.value,
                        TaskStatus.QUEUED.value,
                    ):
                        failed_stage = cur.status
            except Exception:
                pass
            await self._set_status(
                task_id,
                TaskStatus.FAILED,
                error_message=str(exc),
                failed_stage=failed_stage,
            )
            await self.log_bus.publish(
                f"任务执行失败：{exc}",
                stage=failed_stage,
                level="ERROR",
                task_id=task_id,
            )

        async with session_factory() as session:
            return await session.get(CreationTask, task_id)
