from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from app.core.config import AppSettings
from app.adapters.transcriber import WhisperTranscriber, TranscriptResult, TranscriptSegment
from app.adapters.llm_providers import (
    GeminiCLIProvider,
    OpenAICompatProvider,
    build_llm_provider,
    extract_json_payload,
)
from app.agents.scriptwriter import ScriptwriterAgent


def test_extract_json_payload_handles_markdown_fences_and_chatter():
    """Review Focus #3: LLM 输出包含 Markdown 代码块和前后解释时仍能稳健提取 JSON。"""
    raw = '''好的，这是为你改写的短视频口播稿：
```json
{
  "hook_line": "别再手动剪视频了，这套AI工作流3分钟出片！",
  "narration_segments": ["第一句开场钩子。", "第二句核心拆解。", "第三句行动号召。"],
  "titles": ["标题一", "标题二", "标题三"],
  "tags": ["AI工具", "效率神器", "自媒体"],
  "cover_text": "3分钟全自动出片"
}
```
希望对你有帮助！'''
    data = extract_json_payload(raw)
    assert data["hook_line"].startswith("别再手动")
    assert len(data["titles"]) == 3
    assert len(data["narration_segments"]) == 3


def test_transcriber_falls_back_to_cpu_when_cuda_fails(tmp_path: Path):
    """Review Focus #2: CUDA 初始化或显存不足时自动降级 CPU int8 不崩溃。"""
    dummy_video = tmp_path / "demo.mp4"
    dummy_video.write_bytes(b"fake")

    fake_seg = MagicMock(start=0.0, end=2.5, text="Hello world")
    fake_info = MagicMock(language="en")
    fake_cpu_model = MagicMock()
    fake_cpu_model.transcribe.return_value = ([fake_seg], fake_info)

    calls: list[tuple[str, str]] = []

    def fake_whisper_cls(model_size, device="cuda", compute_type="float16", download_root=None):
        calls.append((device, compute_type))
        if device == "cuda":
            raise RuntimeError("CUDA out of memory")
        return fake_cpu_model

    transcriber = WhisperTranscriber(model_size="small", cache_dir=tmp_path)
    with patch("app.adapters.transcriber._load_whisper_model_cls", return_value=fake_whisper_cls):
        result = transcriber.transcribe_sync(dummy_video)

    assert calls == [("cuda", "float16"), ("cpu", "int8")]
    assert result.device_used == "cpu"
    assert result.language == "en"
    assert "Hello world" in result.full_text


def test_build_llm_provider_routes_gemini_and_deepseek(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    s1 = AppSettings(llm_provider="gemini_cli", deepseek_api_key="")
    p1 = build_llm_provider(s1)
    assert isinstance(p1, GeminiCLIProvider)
    assert p1.timeout_sec == 30

    from app.adapters.llm_providers import FallbackLLMProvider

    s1_fb = AppSettings(llm_provider="gemini_cli", deepseek_api_key="sk-fallback")
    p1_fb = build_llm_provider(s1_fb)
    assert isinstance(p1_fb, FallbackLLMProvider)
    assert isinstance(p1_fb.primary, GeminiCLIProvider)
    assert isinstance(p1_fb.fallback, OpenAICompatProvider)

    s2 = AppSettings(llm_provider="deepseek", deepseek_api_key="sk-test")
    p2 = build_llm_provider(s2)
    assert isinstance(p2, OpenAICompatProvider)
    assert "deepseek" in p2.base_url


@pytest.mark.asyncio
async def test_fallback_llm_provider_switches_on_timeout():
    from app.adapters.llm_providers import FallbackLLMProvider

    primary = MagicMock()
    primary.generate_text = AsyncMock(side_effect=TimeoutError("gemini CLI 响应超时（45s）"))
    fallback = MagicMock()
    fallback.generate_text = AsyncMock(return_value='{"ok": true}')

    provider = FallbackLLMProvider(primary=primary, fallback=fallback, fallback_name="deepseek-chat")
    out = await provider.generate_text("sys", "usr")
    assert out == '{"ok": true}'
    primary.generate_text.assert_awaited_once()
    fallback.generate_text.assert_awaited_once()


@pytest.mark.asyncio
async def test_scriptwriter_generates_structured_script():
    fake_llm = MagicMock()
    fake_llm.generate_text = AsyncMock(
        return_value='{"hook_line":"开场重击","narration_segments":["开场重击","核心干货展开","结尾引导关注"],"titles":["爆款标题1","爆款标题2","爆款标题3"],"tags":["AI","科技"],"cover_text":"震撼实测"}'
    )
    agent = ScriptwriterAgent(llm=fake_llm)
    transcript = TranscriptResult(
        language="en",
        full_text="This AI tool builds apps automatically.",
        segments=[TranscriptSegment(start=0.0, end=3.0, text="This AI tool builds apps automatically.")],
        device_used="cuda",
    )
    res = await agent.generate(transcript, {"title": "Crazy AI Tool", "author": "TechBro"})
    assert res.hook_line == "开场重击"
    assert len(res.titles) == 3
    assert res.cover_text == "震撼实测"
