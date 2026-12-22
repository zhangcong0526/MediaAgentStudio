from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import sys
from pathlib import Path

import httpx

from app.adapters.edge_tts_provider import _probe_duration, build_ass_subtitles
from app.adapters.tts_base import AudioWithSubtitles, TTSProvider

logger = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
_DOUBAO_TTS_V3_URL = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"


class DoubaoTTSProvider:
    """火山引擎豆包语音合成 2.0（V3 单向流式 HTTP 接口，单 X-Api-Key 鉴权）。"""

    def __init__(
        self,
        api_key: str,
        resource_id: str = "seed-tts-2.0",
        default_voice: str = "zh_female_vv_uranus_bigtts",
        timeout_sec: int = 30,
    ) -> None:
        self.api_key = api_key.strip()
        self.resource_id = resource_id.strip() or "seed-tts-2.0"
        self.default_voice = default_voice.strip() or "zh_female_vv_uranus_bigtts"
        self.timeout_sec = timeout_sec

    async def _synthesize_one(self, client: httpx.AsyncClient, text: str, speaker: str, out_mp3: Path) -> None:
        headers = {
            "X-Api-Key": self.api_key,
            "X-Api-Resource-Id": self.resource_id,
            "Content-Type": "application/json",
            "Connection": "keep-alive",
        }
        payload = {
            "req_params": {
                "text": text,
                "speaker": speaker,
                "audio_params": {"format": "mp3", "sample_rate": 24000},
            }
        }
        audio_bytes = bytearray()
        errors: list[str] = []
        async with client.stream("POST", _DOUBAO_TTS_V3_URL, headers=headers, json=payload) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", errors="replace")[:260]
                raise RuntimeError(f"豆包 TTS HTTP {resp.status_code}: {body}")
            async for line in resp.aiter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                code = chunk.get("code")
                if code == 0 and chunk.get("data"):
                    audio_bytes.extend(base64.b64decode(chunk["data"]))
                elif code not in (None, 0, 20000000):
                    errors.append(f"code={code} {chunk.get('message', '')}".strip())

        if not audio_bytes:
            raise RuntimeError(f"豆包 TTS 未返回音频数据：{'; '.join(errors) or '空响应'}")
        out_mp3.write_bytes(bytes(audio_bytes))

    async def synthesize(
        self, segments: list[str], out_dir: Path, voice: str = "zh_female_vv_uranus_bigtts"
    ) -> AudioWithSubtitles:
        if not self.api_key:
            raise ValueError("豆包 TTS 未配置 API Key，请在「导演台设置」填写")

        # 若上游传入的是 edge-tts 音色名（如 zh-CN-YunxiNeural），自动改用豆包默认音色
        speaker = voice.strip() if voice and not voice.startswith("zh-CN-") else self.default_voice
        out_dir.mkdir(parents=True, exist_ok=True)
        seg_files: list[Path] = []
        cues: list[tuple[float, float, str]] = []
        cursor = 0.0

        async with httpx.AsyncClient(timeout=self.timeout_sec) as client:
            for idx, text in enumerate(segments):
                clean = text.strip()
                if not clean:
                    continue
                seg_path = out_dir / f"seg_{idx:03d}.mp3"
                await self._synthesize_one(client, clean, speaker, seg_path)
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
            raise RuntimeError(f"豆包音频拼接失败：{stderr.decode('utf-8', errors='replace')[:300]}")

        ass_path = build_ass_subtitles(cues, out_dir / "subtitles.ass")
        return AudioWithSubtitles(
            audio_path=merged_audio,
            ass_path=ass_path,
            duration_sec=round(cursor, 2),
        )


class FallbackTTSProvider:
    """主力 TTS 失败时，自动按顺序切换备用 TTS（如 edge-tts → 豆包语音 2.0）。"""

    def __init__(
        self,
        primary: TTSProvider,
        fallback: TTSProvider,
        fallback_voice: str = "",
        fallback_name: str = "doubao",
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self.fallback_voice = fallback_voice
        self.fallback_name = fallback_name

    async def synthesize(
        self, segments: list[str], out_dir: Path, voice: str = "zh-CN-YunxiNeural"
    ) -> AudioWithSubtitles:
        try:
            return await self.primary.synthesize(segments, out_dir, voice=voice)
        except Exception as exc:
            logger.warning("主力 TTS 失败，自动切换备用 %s：%s", self.fallback_name, exc)
            return await self.fallback.synthesize(
                segments, out_dir, voice=self.fallback_voice or voice
            )
