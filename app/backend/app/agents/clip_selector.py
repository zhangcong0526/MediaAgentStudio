from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from app.adapters.llm_base import LLMAdapter
from app.adapters.llm_providers import extract_json_payload
from app.adapters.transcriber import TranscriptSegment

CLIP_MODES = ("single_highlight", "multi_highlight", "opening_complete", "full")

CLIP_MODE_LABELS: dict[str, str] = {
    "single_highlight": "智能单段高光",
    "multi_highlight": "多段精华拼剪",
    "opening_complete": "开头完整章节",
    "full": "完整原片",
}


def format_mmss(sec: float) -> str:
    total = max(0, int(round(sec)))
    m, s = divmod(total, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


@dataclass
class ClipSegment:
    start_sec: float
    end_sec: float
    summary: str = ""

    @property
    def duration(self) -> float:
        return max(0.0, self.end_sec - self.start_sec)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ClipPlan:
    mode: str
    segments: list[ClipSegment]
    reason: str
    used_ai: bool = False

    @property
    def total_duration(self) -> float:
        return round(sum(s.duration for s in self.segments), 2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "mode_label": CLIP_MODE_LABELS.get(self.mode, self.mode),
            "segments": [s.to_dict() for s in self.segments],
            "total_duration": self.total_duration,
            "reason": self.reason,
            "used_ai": self.used_ai,
        }


def _snap_to_sentence_end(
    segments: list[TranscriptSegment],
    target_end: float,
    min_start: float = 0.0,
    max_tolerance: float = 20.0,
) -> float:
    """将结束时间吸附到最接近的句末边界（优先句号/问号/叹号结尾）。"""
    if not segments:
        return target_end
    candidates = [s for s in segments if s.end > min_start + 5.0]
    if not candidates:
        return segments[-1].end

    # 优先选在 target_end ± max_tolerance 内且以完整句末标点结尾的句子
    punct = ("。", "！", "？", ".", "!", "?")
    near = [s for s in candidates if abs(s.end - target_end) <= max_tolerance]
    punct_near = [s for s in near if s.text.rstrip().endswith(punct)]
    pool = punct_near or near or candidates
    best = min(pool, key=lambda s: abs(s.end - target_end))
    return round(float(best.end), 2)


def _snap_to_sentence_start(segments: list[TranscriptSegment], target_start: float) -> float:
    if not segments:
        return max(0.0, target_start)
    best = min(segments, key=lambda s: abs(s.start - target_start))
    return round(max(0.0, float(best.start)), 2)


def _sanitize_segments(
    raw_segments: list[dict[str, Any]],
    transcript_segments: list[TranscriptSegment],
    total_video_sec: float,
    max_count: int = 3,
) -> list[ClipSegment]:
    cleaned: list[ClipSegment] = []
    for item in raw_segments[:max_count]:
        try:
            st = max(0.0, float(item.get("start_sec", 0.0)))
            ed = float(item.get("end_sec", 0.0))
        except (TypeError, ValueError):
            continue
        if total_video_sec > 0:
            st = min(st, max(0.0, total_video_sec - 5.0))
            ed = min(ed, total_video_sec)
        if transcript_segments:
            st = _snap_to_sentence_start(transcript_segments, st)
            ed = _snap_to_sentence_end(transcript_segments, ed, min_start=st, max_tolerance=12.0)
        if ed - st < 4.0:
            continue
        summary = str(item.get("summary") or "").strip()[:100]
        cleaned.append(ClipSegment(start_sec=round(st, 2), end_sec=round(ed, 2), summary=summary))

    # 避免重叠区间：保留有效顺序
    deduped: list[ClipSegment] = []
    for seg in sorted(cleaned, key=lambda s: s.start_sec):
        if deduped and seg.start_sec < deduped[-1].end_sec:
            if seg.end_sec <= deduped[-1].end_sec + 2.0:
                continue
            seg = ClipSegment(
                start_sec=round(deduped[-1].end_sec, 2),
                end_sec=seg.end_sec,
                summary=seg.summary,
            )
            if seg.duration < 4.0:
                continue
        deduped.append(seg)
    return deduped


def _build_transcript_digest(segments: list[TranscriptSegment], max_chars: int = 9000) -> str:
    """将句级时间戳压缩为供 LLM 阅读的 [MM:SS-MM:SS] 文本，若超长则均匀采样保留全局结构。"""
    lines = [
        f"[{format_mmss(s.start)}-{format_mmss(s.end)}] ({s.start:.1f}-{s.end:.1f}s) {s.text.strip()}"
        for s in segments
        if s.text.strip()
    ]
    joined = "\n".join(lines)
    if len(joined) <= max_chars:
        return joined
    step = max(2, len(lines) // 160)
    sampled = lines[::step]
    if lines and lines[-1] != sampled[-1]:
        sampled.append(lines[-1])
    return "\n".join(sampled)[:max_chars]


class ClipSelectorAgent:
    """AI 语义选段剪辑 Agent：基于句级时间戳选取头尾完整的高光章节（单段 / 多段拼剪 / 开头完整章节）。"""

    def __init__(self, llm: LLMAdapter | None = None) -> None:
        self.llm = llm

    def _fallback_plan(
        self,
        mode: str,
        target_sec: int,
        segments: list[TranscriptSegment],
        total_video_sec: float,
        note: str = "",
    ) -> ClipPlan:
        prefix = f"{note}，" if note else ""
        if mode == "full" or target_sec <= 0 or (total_video_sec > 0 and total_video_sec <= target_sec * 1.15):
            return ClipPlan(mode="full", segments=[], reason=f"{prefix}保留完整原片")

        if segments:
            end_sec = _snap_to_sentence_end(
                segments,
                target_end=float(target_sec),
                min_start=0.0,
                max_tolerance=max(15.0, target_sec * 0.25),
            )
            return ClipPlan(
                mode=mode,
                segments=[ClipSegment(start_sec=0.0, end_sec=end_sec, summary="开头至完整句末")],
                reason=f"{prefix}已按句末边界兜底对齐至 {format_mmss(end_sec)}，避免半句截断",
                used_ai=False,
            )

        safe_end = round(min(float(target_sec), total_video_sec) if total_video_sec > 0 else float(target_sec), 2)
        return ClipPlan(
            mode=mode,
            segments=[ClipSegment(start_sec=0.0, end_sec=safe_end, summary="按目标时长裁切")],
            reason=f"{prefix}暂无句级时间戳，按 {safe_end:.0f}s 并加柔和淡出收尾",
            used_ai=False,
        )

    async def select(
        self,
        segments: list[TranscriptSegment],
        target_sec: int,
        mode: str = "single_highlight",
        video_title: str = "",
    ) -> ClipPlan:
        norm_mode = mode if mode in CLIP_MODES else "single_highlight"
        total_video_sec = round(float(segments[-1].end), 2) if segments else 0.0

        if norm_mode == "full" or target_sec <= 0:
            return ClipPlan(mode="full", segments=[], reason="已选择完整原片，不做裁切", used_ai=False)

        if total_video_sec > 0 and total_video_sec <= target_sec * 1.15:
            return ClipPlan(
                mode="full",
                segments=[],
                reason=f"原片总时长仅 {format_mmss(total_video_sec)}，未超目标范围，保留完整原片",
                used_ai=False,
            )

        if not segments or self.llm is None:
            return self._fallback_plan(norm_mode, target_sec, segments, total_video_sec)

        min_dur = max(12, int(round(target_sec * 0.75)))
        max_dur = int(round(target_sec * 1.25))
        digest = _build_transcript_digest(segments)

        if norm_mode == "multi_highlight":
            rule = (
                f"请挑选 2~3 段相互独立但逻辑连贯的精彩章节（总时长尽量控制在 {min_dur}~{max_dur} 秒之间，目标约 {target_sec} 秒），"
                "按「钩子/背景 → 核心冲突/干货 → 结果/金句收尾」组织，每段都必须从完整句子开头开始、到完整句子结尾结束！"
            )
            max_count = 3
        elif norm_mode == "opening_complete":
            rule = (
                f"必须从 0 秒（视频开头）开始，在 {min_dur}~{max_dur} 秒范围内（目标约 {target_sec} 秒），"
                "选择一个语义最完整、适合自然收尾的章节/句子结束点作为 end_sec，严禁在半句话处截断。只输出 1 段。"
            )
            max_count = 1
        else:
            rule = (
                f"请挑选 1 段叙事最完整、冲突或信息密度最高的高光章节（时长控制在 {min_dur}~{max_dur} 秒之间，目标约 {target_sec} 秒），"
                "必须有头有尾：从完整句子/段落开头开始，到有明确落点/结论的句子结尾结束！只输出 1 段。"
            )
            max_count = 1

        system_prompt = (
            "你是一名专业短视频粗剪导演。请严格根据带时间戳的字幕，挑选头尾完整、叙事闭环的片段。\n"
            "必须严格只输出一个合法 JSON 对象，格式如下：\n"
            '{\n'
            '  "segments": [{"start_sec": 12.0, "end_sec": 74.5, "summary": "本段一句话概括"}],\n'
            '  "reason": "整体选段理由（1句话，说明为何头尾完整）"\n'
            '}'
        )
        user_prompt = (
            f"视频标题：{video_title}\n"
            f"原片总时长约：{total_video_sec:.1f} 秒（{format_mmss(total_video_sec)}）\n"
            f"剪辑要求：{rule}\n\n"
            f"带时间戳字幕：\n{digest}\n\n"
            "请只输出 JSON。"
        )

        try:
            raw = await self.llm.generate_text(system_prompt, user_prompt)
            data = extract_json_payload(raw)
            raw_segs = data.get("segments") or []
            if not isinstance(raw_segs, list) or not raw_segs:
                return self._fallback_plan(norm_mode, target_sec, segments, total_video_sec, note="AI 未返回有效片段")

            chosen = _sanitize_segments(raw_segs, segments, total_video_sec, max_count=max_count)
            if norm_mode == "opening_complete" and chosen:
                chosen = [
                    ClipSegment(
                        start_sec=0.0,
                        end_sec=chosen[0].end_sec,
                        summary=chosen[0].summary or "开头完整章节",
                    )
                ]
            if not chosen:
                return self._fallback_plan(norm_mode, target_sec, segments, total_video_sec, note="AI 片段校验未通过")

            reason = str(data.get("reason") or "").strip()[:240] or "AI 已按完整句界选取高光章节"
            return ClipPlan(mode=norm_mode, segments=chosen, reason=reason, used_ai=True)
        except Exception as exc:
            return self._fallback_plan(
                norm_mode,
                target_sec,
                segments,
                total_video_sec,
                note=f"AI 选段跳过（{exc}）",
            )
