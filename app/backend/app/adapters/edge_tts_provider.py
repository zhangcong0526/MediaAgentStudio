from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import tempfile
from pathlib import Path

import edge_tts

from app.adapters.tts_base import AudioWithSubtitles

logger = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _fmt_ass_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    cs = int(round((sec - int(sec)) * 100))
    if cs >= 100:
        s += 1
        cs = 0
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def build_ass_subtitles(cues: list[tuple[float, float, str]], out_path: Path) -> Path:
    """生成 1080x1920 竖屏短视频醒目高亮 ASS 字幕文件。"""
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 1
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,64,&H00FFFFFF,&H0000FFFF,&H00121212,&H80000000,-1,0,0,0,100,100,2,0,1,4,2,2,60,60,290,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    for start, end, text in cues:
        clean = text.replace("\n", " ").replace("{", "").replace("}", "").strip()
        if not clean:
            continue
        lines.append(
            f"Dialogue: 0,{_fmt_ass_time(start)},{_fmt_ass_time(end)},Default,,0,0,0,,{clean}\n"
        )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("".join(lines), encoding="utf-8")
    return out_path


def _probe_duration(media_path: Path) -> float:
    res = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        check=False,
        creationflags=_NO_WINDOW,
    )
    try:
        return max(0.2, float(res.stdout.strip()))
    except ValueError:
        return 2.0


def _synthesize_windows_sapi(text: str, out_mp3: Path) -> None:
    """Windows 离线 SAPI 中文语音兜底（零新依赖），edge-tts 限流/断流时自动启用。"""
    if sys.platform != "win32":
        raise RuntimeError("当前系统不支持 Windows SAPI 离线语音兜底")
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=str(out_mp3.parent)) as tmp_dir:
        txt_path = Path(tmp_dir) / "seg.txt"
        wav_path = Path(tmp_dir) / "seg.wav"
        txt_path.write_text(text, encoding="utf-8")

        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$zh = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'zh*' } | Select-Object -First 1; "
            "if ($zh) { $s.SelectVoice($zh.VoiceInfo.Name) }; "
            "$s.Rate = 1; "
            "$s.SetOutputToWaveFile($env:MEDIA_TTS_WAV); "
            "$t = [System.IO.File]::ReadAllText($env:MEDIA_TTS_TXT, [System.Text.Encoding]::UTF8); "
            "$s.Speak($t); "
            "$s.Dispose()"
        )
        env = {
            **dict(__import__("os").environ),
            "MEDIA_TTS_TXT": str(txt_path),
            "MEDIA_TTS_WAV": str(wav_path),
        }
        ps_res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            creationflags=_NO_WINDOW,
        )
        if ps_res.returncode != 0 or not wav_path.exists() or wav_path.stat().st_size < 100:
            raise RuntimeError(f"Windows SAPI 合成失败：{(ps_res.stderr or ps_res.stdout)[:200]}")

        ff_res = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-i",
                str(wav_path),
                "-c:a",
                "libmp3lame",
                "-q:a",
                "2",
                str(out_mp3),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            creationflags=_NO_WINDOW,
        )
        if ff_res.returncode != 0 or not out_mp3.exists():
            raise RuntimeError(f"备用语音转 MP3 失败：{ff_res.stderr[:200]}")


class EdgeTTSProvider:
    """基于 edge-tts 的免费中文配音引擎，逐句合成并用 FFmpeg 无缝拼接，精确对齐字幕时间戳。"""

    def __init__(self, allow_sapi_fallback: bool = True) -> None:
        self.allow_sapi_fallback = allow_sapi_fallback

    async def synthesize(
        self, segments: list[str], out_dir: Path, voice: str = "zh-CN-YunxiNeural"
    ) -> AudioWithSubtitles:
        out_dir.mkdir(parents=True, exist_ok=True)
        seg_files: list[Path] = []
        cues: list[tuple[float, float, str]] = []
        cursor = 0.0

        for idx, text in enumerate(segments):
            clean = text.strip()
            if not clean:
                continue
            seg_path = out_dir / f"seg_{idx:03d}.mp3"
            last_err: Exception | None = None
            for attempt, delay in enumerate((0.0, 1.2, 2.5), start=1):
                if delay > 0:
                    await asyncio.sleep(delay)
                try:
                    comm = edge_tts.Communicate(clean, voice=voice, rate="+6%")
                    await comm.save(str(seg_path))
                    last_err = None
                    break
                except Exception as exc:
                    last_err = exc
                    if attempt == 3:
                        if not self.allow_sapi_fallback:
                            raise RuntimeError(
                                f"edge-tts 第 {idx + 1} 句连续重试 3 次仍失败：{exc}"
                            ) from exc
                        logger.warning("edge-tts 第 %d 句重试 3 次失败，尝试 Windows SAPI 离线兜底：%s", idx + 1, exc)
                        try:
                            await asyncio.to_thread(_synthesize_windows_sapi, clean, seg_path)
                            last_err = None
                        except Exception as fb_exc:
                            raise RuntimeError(
                                f"edge-tts 第 {idx + 1} 句失败（{exc}），且离线兜底失败（{fb_exc}）"
                            ) from fb_exc
            if last_err is not None:
                raise last_err
            dur = await asyncio.to_thread(_probe_duration, seg_path)
            cues.append((cursor, cursor + dur, clean))
            cursor += dur
            seg_files.append(seg_path)

        if not seg_files:
            raise ValueError("口播分句为空，无法合成语音")

        concat_list = out_dir / "concat.txt"
        concat_list.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in seg_files),
            encoding="utf-8",
        )
        merged_audio = out_dir / "narration.mp3"
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c:a",
            "libmp3lame",
            "-q:a",
            "2",
            str(merged_audio),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            creationflags=_NO_WINDOW,
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"音频拼接失败：{stderr.decode('utf-8', errors='replace')[:300]}")

        ass_path = build_ass_subtitles(cues, out_dir / "subtitles.ass")
        return AudioWithSubtitles(
            audio_path=merged_audio,
            ass_path=ass_path,
            duration_sec=round(cursor, 2),
        )
