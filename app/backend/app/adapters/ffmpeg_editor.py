from __future__ import annotations

import asyncio
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

from app.adapters.editor_base import RenderResult


def _escape_ffmpeg_filter_path(path: Path) -> str:
    # FFmpeg subtitles/ass filter on Windows requires forward slashes and escaped drive colon
    return path.resolve().as_posix().replace(":", r"\:").replace("'", r"\'")


def _draw_cover_badge(frame_path: Path, cover_text: str, out_path: Path) -> Path:
    img = Image.open(frame_path).convert("RGB")
    draw = ImageDraw.Draw(img, "RGBA")
    w, h = img.size

    # 顶部半透明深色标题条 + 醒目大字
    bar_h = int(h * 0.18)
    draw.rectangle([(0, int(h * 0.12)), (w, int(h * 0.12) + bar_h)], fill=(12, 16, 28, 190))

    font_candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\msyh.ttc",
    ]
    font = None
    for fp in font_candidates:
        if Path(fp).exists():
            font = ImageFont.truetype(fp, size=76)
            break
    if font is None:
        font = ImageFont.load_default()

    text = (cover_text or "热点速看").strip()[:16]
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = max(32, (w - tw) // 2)
    ty = int(h * 0.12) + max(16, (bar_h - th) // 2)

    # 黑色描边 + 亮黄白主字
    for dx, dy in [(-3, -3), (3, -3), (-3, 3), (3, 3)]:
        draw.text((tx + dx, ty + dy), text, font=font, fill=(0, 0, 0, 255))
    draw.text((tx, ty), text, font=font, fill=(255, 224, 71, 255))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="JPEG", quality=92)
    return out_path


class FFmpegEditor:
    """基于 FFmpeg 8.1.1 的 9:16 竖屏重构剪辑引擎（优先 h264_nvenc，自动回退 libx264）。"""

    async def _probe_duration_sec(self, video_path: Path) -> float:
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
            proc = await asyncio.create_subprocess_exec(
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=creationflags,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
            return max(0.0, float(stdout.decode("utf-8", errors="ignore").strip()))
        except Exception:
            return 0.0

    async def _run_ffmpeg(
        self,
        cmd: list[str],
        timeout: int = 300,
        on_progress: Callable[[int], Awaitable[None]] | None = None,
        total_duration_sec: float = 0.0,
    ) -> None:
        use_progress = on_progress is not None and total_duration_sec > 0 and cmd and cmd[0] == "ffmpeg"
        run_cmd = list(cmd)
        if use_progress:
            # 在 ffmpeg 后插入 -nostats -progress pipe:1，将实时进度写入 stdout
            run_cmd[1:1] = ["-nostats", "-progress", "pipe:1"]

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = await asyncio.create_subprocess_exec(
            *run_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=creationflags,
        )

        async def _consume_progress() -> None:
            if not use_progress or proc.stdout is None or on_progress is None:
                if proc.stdout is not None:
                    await proc.stdout.read()
                return
            last_pct = -1
            while True:
                line_b = await proc.stdout.readline()
                if not line_b:
                    break
                line = line_b.decode("utf-8", errors="ignore").strip()
                if line.startswith("out_time_us="):
                    val_str = line.split("=", 1)[1].strip()
                    if val_str.isdigit():
                        out_sec = int(val_str) / 1_000_000.0
                        pct = max(5, min(98, int(out_sec / total_duration_sec * 100)))
                        if (pct >= last_pct + 3 or (pct == 98 and last_pct < 98)) and pct > last_pct:
                            last_pct = pct
                            try:
                                await on_progress(pct)
                            except Exception:
                                pass
                elif line == "progress=end" and last_pct < 98:
                    last_pct = 98
                    try:
                        await on_progress(98)
                    except Exception:
                        pass

        async def _read_stderr() -> bytes:
            return await proc.stderr.read() if proc.stderr is not None else b""

        try:
            _, stderr, _ = await asyncio.wait_for(
                asyncio.gather(_consume_progress(), _read_stderr(), proc.wait()),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            proc.kill()
            raise TimeoutError(f"FFmpeg 渲染超时（{timeout}s）")
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg 执行失败：{stderr.decode('utf-8', errors='replace')[-400:]}")

    async def _has_audio_stream(self, video_path: Path) -> bool:
        """通过 ffprobe 检测源视频是否包含音轨，避免无音轨视频挂 -af 导致 FFmpeg 报错。"""
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
            proc = await asyncio.create_subprocess_exec(
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "a:0",
                "-show_entries",
                "stream=codec_type",
                "-of",
                "csv=p=0",
                str(video_path),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=creationflags,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
            return bool(stdout.decode("utf-8", errors="ignore").strip())
        except Exception:
            return False

    def _build_render_cmd(
        self,
        raw_video: Path,
        audio_path: Path | None,
        ass_path: Path | None,
        output_video: Path,
        encoder: str,
        max_duration_sec: int = 0,
        start_sec: float = 0.0,
        end_sec: float = 0.0,
        has_audio: bool = True,
        fade_in: float = 0.0,
        fade_out: float = 0.0,
    ) -> list[str]:
        input_trim: list[str] = []
        seg_dur = 0.0
        if end_sec > start_sec > 0 or (start_sec == 0.0 and end_sec > 0):
            seg_dur = max(0.5, float(end_sec) - max(0.0, float(start_sec)))
            if start_sec > 0:
                input_trim.extend(["-ss", f"{float(start_sec):.2f}"])
            input_trim.extend(["-t", f"{seg_dur:.2f}"])
            dur_args: list[str] = []
        else:
            dur_args = ["-t", str(int(max_duration_sec))] if int(max_duration_sec or 0) > 0 else []

        ass_part = f",ass='{_escape_ffmpeg_filter_path(ass_path)}'" if ass_path and ass_path.exists() else ""

        # 由于主滤镜做了 setpts=0.97*PTS（1 / 0.97 ≈ 1.0309x 微加速），保留原声时必须同步加 atempo=1.0309 避免音画错位
        v_fade_parts: list[str] = []
        af_parts: list[str] = []
        if audio_path is None and has_audio:
            af_parts.append("atempo=1.0309")
        if audio_path is None and seg_dur > 0:
            out_dur = seg_dur * 0.97
            if fade_in > 0 and out_dur > fade_in * 2:
                v_fade_parts.append(f"fade=t=in:st=0:d={fade_in:.2f}")
                if has_audio:
                    af_parts.append(f"afade=t=in:st=0:d={fade_in:.2f}")
            if fade_out > 0 and out_dur > fade_out * 2:
                st_out = max(0.0, out_dur - fade_out)
                v_fade_parts.append(f"fade=t=out:st={st_out:.2f}:d={fade_out:.2f}")
                if has_audio:
                    af_parts.append(f"afade=t=out:st={st_out:.2f}:d={fade_out:.2f}")
        v_fade_str = ("," + ",".join(v_fade_parts)) if v_fade_parts else ""

        # 画面去重重构：轻微加速 1.03x + 低分辨率柔和模糊放大为 9:16 竖屏背景（比全分辨率 boxblur=28:12 快 50 倍以上） + 居中清晰主体 + 色彩微调 + 可选烧录 ASS 字幕 + 可选首尾淡入淡出
        filter_complex = (
            "[0:v]setpts=0.97*PTS,eq=contrast=1.04:saturation=1.08,split=2[bg][fg];"
            "[bg]scale=180:320:force_original_aspect_ratio=increase,crop=180:320,boxblur=6:2,scale=1080:1920[bg_blur];"
            "[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fg_scaled];"
            f"[bg_blur][fg_scaled]overlay=(W-w)/2:(H-h)/2{ass_part}{v_fade_str}[vout]"
        )
        v_args = (
            ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"]
            if encoder == "h264_nvenc"
            else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-threads", "0"]
        )
        if audio_path and audio_path.exists():
            return [
                "ffmpeg",
                "-y",
                "-stream_loop",
                "-1",
                "-i",
                str(raw_video),
                "-i",
                str(audio_path),
                "-filter_complex",
                filter_complex,
                "-map",
                "[vout]",
                "-map",
                "1:a:0",
                *v_args,
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-shortest",
                *dur_args,
                "-movflags",
                "+faststart",
                str(output_video),
            ]
        # 原视频本来就是中文、跳过 TTS 时：保留原视频原声（0:a? 兼容无音轨源片）
        cmd = [
            "ffmpeg",
            "-y",
            *input_trim,
            "-i",
            str(raw_video),
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "0:a?",
            *v_args,
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
        ]
        if af_parts:
            cmd.extend(["-af", ",".join(af_parts)])
        cmd.extend([*dur_args, "-movflags", "+faststart", str(output_video)])
        return cmd

    def _build_segment_cut_cmd(
        self,
        raw_video: Path,
        start_sec: float,
        end_sec: float,
        seg_out: Path,
        fade_in: float = 0.0,
        fade_out: float = 0.4,
        audio_fade_in: float = 0.0,
        audio_fade_out: float = 0.0,
        has_audio: bool = True,
        encoder: str = "libx264",
    ) -> list[str]:
        dur = max(0.5, float(end_sec) - float(start_sec))
        vf_parts: list[str] = []
        af_parts: list[str] = []
        if fade_in > 0 and dur > fade_in * 2:
            vf_parts.append(f"fade=t=in:st=0:d={fade_in:.2f}")
        if fade_out > 0 and dur > fade_out * 2:
            st_out = max(0.0, dur - fade_out)
            vf_parts.append(f"fade=t=out:st={st_out:.2f}:d={fade_out:.2f}")

        if has_audio:
            a_in = audio_fade_in if audio_fade_in > 0 else fade_in
            a_out = audio_fade_out if audio_fade_out > 0 else fade_out
            if a_in > 0 and dur > a_in * 2:
                af_parts.append(f"afade=t=in:st=0:d={a_in:.2f}")
            if a_out > 0 and dur > a_out * 2:
                af_parts.append(f"afade=t=out:st={max(0.0, dur - a_out):.2f}:d={a_out:.2f}")

        v_args = (
            ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20"]
            if encoder == "h264_nvenc"
            else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20"]
        )
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{max(0.0, float(start_sec)):.2f}",
            "-t",
            f"{dur:.2f}",
            "-i",
            str(raw_video),
        ]
        if vf_parts:
            cmd.extend(["-vf", ",".join(vf_parts)])
        if af_parts:
            cmd.extend(["-af", ",".join(af_parts)])
        cmd.extend(
            [
                *v_args,
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                str(seg_out),
            ]
        )
        return cmd

    async def _prepare_clipped_source(
        self,
        raw_video: Path,
        clip_segments: list[tuple[float, float]],
        work_dir: Path,
        has_audio: bool = True,
    ) -> Path:
        """多段拼剪预处理：仅首段开头 fade_in、末段结尾 fade_out；段间画面干净硬切（不闪黑屏）+ 0.08s 音频防爆音软切。"""
        valid = [(max(0.0, float(st)), float(ed)) for st, ed in clip_segments if float(ed) - float(st) >= 1.0]
        if not valid:
            return raw_video

        work_dir.mkdir(parents=True, exist_ok=True)
        part_paths: list[Path] = []
        last_idx = len(valid) - 1
        for idx, (st, ed) in enumerate(valid):
            part = work_dir / f"clip_part_{idx}.mp4"
            v_in = 0.15 if idx == 0 else 0.0
            v_out = 0.45 if idx == last_idx else 0.0
            a_in = 0.15 if idx == 0 else 0.08
            a_out = 0.45 if idx == last_idx else 0.08
            try:
                await self._run_ffmpeg(
                    self._build_segment_cut_cmd(
                        raw_video,
                        st,
                        ed,
                        part,
                        fade_in=v_in,
                        fade_out=v_out,
                        audio_fade_in=a_in,
                        audio_fade_out=a_out,
                        has_audio=has_audio,
                        encoder="h264_nvenc",
                    ),
                    timeout=240,
                )
            except Exception:
                await self._run_ffmpeg(
                    self._build_segment_cut_cmd(
                        raw_video,
                        st,
                        ed,
                        part,
                        fade_in=v_in,
                        fade_out=v_out,
                        audio_fade_in=a_in,
                        audio_fade_out=a_out,
                        has_audio=has_audio,
                        encoder="libx264",
                    ),
                    timeout=240,
                )
            part_paths.append(part)

        concat_list = work_dir / "concat_list.txt"
        lines = [f"file '{p.resolve().as_posix()}'" for p in part_paths]
        concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

        merged = work_dir / "clipped_source.mp4"
        await self._run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                "-c",
                "copy",
                str(merged),
            ],
            timeout=120,
        )
        return merged

    async def render_vertical(
        self,
        raw_video: Path,
        audio_path: Path | None,
        ass_path: Path | None,
        cover_text: str,
        out_dir: Path,
        max_duration_sec: int = 0,
        clip_segments: list[tuple[float, float]] | None = None,
        on_progress: Callable[[int], Awaitable[None]] | None = None,
    ) -> RenderResult:
        out_dir.mkdir(parents=True, exist_ok=True)
        output_video = out_dir / "final_vertical.mp4"
        raw_frame = out_dir / "cover_raw.jpg"
        cover_path = out_dir / "cover.jpg"

        source_for_render = raw_video
        effective_max_dur = max_duration_sec
        single_start = 0.0
        single_end = 0.0
        fade_in = 0.0
        fade_out = 0.0
        has_audio = True

        if audio_path is None:
            has_audio = await self._has_audio_stream(raw_video)

        if clip_segments and audio_path is None:
            valid = [(max(0.0, float(st)), float(ed)) for st, ed in clip_segments if float(ed) - float(st) >= 1.0]
            if valid:
                effective_max_dur = 0
                if len(valid) == 1:
                    # 单段：直接合并进主渲染命令一次编码出片（速度翻倍，无双重有损压缩）
                    single_start, single_end = valid[0]
                    fade_in, fade_out = 0.15, 0.45
                else:
                    # 多段：首尾淡入淡出、段间干净硬切后 concat，再进入 9:16 竖屏渲染
                    source_for_render = await self._prepare_clipped_source(
                        raw_video=raw_video,
                        clip_segments=valid,
                        work_dir=out_dir / "_clip_tmp",
                        has_audio=has_audio,
                    )

        # 计算预期输出总时长，供 FFmpeg -progress pipe:1 换算真实百分比
        if single_end > single_start or (single_start == 0.0 and single_end > 0.0):
            expected_dur = max(1.0, (single_end - single_start) * 0.97)
        elif audio_path is not None and audio_path.exists():
            expected_dur = await self._probe_duration_sec(audio_path)
        elif effective_max_dur > 0:
            expected_dur = float(effective_max_dur)
        else:
            expected_dur = await self._probe_duration_sec(source_for_render)
            if expected_dur > 0:
                expected_dur *= 0.97

        run_kwargs = (
            {"on_progress": on_progress, "total_duration_sec": expected_dur}
            if on_progress is not None
            else {}
        )
        encoder_used = "h264_nvenc"
        try:
            cmd = self._build_render_cmd(
                source_for_render,
                audio_path,
                ass_path,
                output_video,
                "h264_nvenc",
                max_duration_sec=effective_max_dur,
                start_sec=single_start,
                end_sec=single_end,
                has_audio=has_audio,
                fade_in=fade_in,
                fade_out=fade_out,
            )
            await self._run_ffmpeg(cmd, **run_kwargs)
        except Exception:
            encoder_used = "libx264"
            cmd = self._build_render_cmd(
                source_for_render,
                audio_path,
                ass_path,
                output_video,
                "libx264",
                max_duration_sec=effective_max_dur,
                start_sec=single_start,
                end_sec=single_end,
                has_audio=has_audio,
                fade_in=fade_in,
                fade_out=fade_out,
            )
            await self._run_ffmpeg(cmd, **run_kwargs)

        # 抽第 1 秒关键帧并绘制封面大字
        await self._run_ffmpeg(
            [
                "ffmpeg",
                "-y",
                "-ss",
                "0.8",
                "-i",
                str(output_video),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(raw_frame),
            ],
            timeout=30,
        )
        await asyncio.to_thread(_draw_cover_badge, raw_frame, cover_text, cover_path)
        return RenderResult(video_path=output_video, cover_path=cover_path, encoder_used=encoder_used)
