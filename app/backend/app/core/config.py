from __future__ import annotations

import os
import shutil
from pathlib import Path
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="MEDIA_AGENT_",
        env_file=".env",
        extra="ignore",
    )

    root_dir: Path = Field(default=Path(r"D:\MediaAgentStudio"))
    proxy_url: str = Field(default="http://127.0.0.1:7897")
    ytdlp_cookies_browser: str = Field(default="")  # "" | chrome | edge | firefox
    ytdlp_cookies_file: str = Field(default="")     # D:\MediaAgentStudio\data\cookies\youtube_cookies.txt
    llm_provider: str = Field(default="gemini_cli")  # gemini_cli | gemini_api | deepseek | openai_compat
    gemini_model: str = Field(default="")  # 留空则使用 gemini CLI 当前已授权的默认模型
    gemini_api_key: str = Field(default="")
    deepseek_api_key: str = Field(default="")
    deepseek_base_url: str = Field(default="https://api.deepseek.com/v1")
    deepseek_model: str = Field(default="deepseek-chat")
    tts_provider: str = Field(default="edge_tts")  # edge_tts | doubao
    tts_voice: str = Field(default="zh-CN-YunxiNeural")
    doubao_tts_api_key: str = Field(default="")
    doubao_tts_resource_id: str = Field(default="seed-tts-2.0")
    doubao_tts_voice: str = Field(default="zh_female_vv_uranus_bigtts")
    whisper_model: str = Field(default="small")
    auto_approve_publish: bool = Field(default=False)
    default_publish_mode: str = Field(default="draft")  # draft | publish
    enable_critic_loop: bool = Field(default=True)      # LangGraph 自动审稿打回重写循环
    critic_min_score: int = Field(default=80)           # 爆款评审及格线 (0-100)
    critic_max_rounds: int = Field(default=2)           # 最多自动打回重写轮数
    pause_after_script: bool = Field(default=False)     # STEP 03 LLM 编导后人工确认闸门
    pause_before_render: bool = Field(default=False)    # STEP 05 9:16 精剪前人工确认闸门
    render_max_duration_sec: int = Field(default=60)    # 9:16 精剪默认目标时长（秒，0 为完整原片）
    render_clip_mode: str = Field(default="single_highlight")  # single_highlight | multi_highlight | opening_complete | full
    feishu_webhook_url: str = Field(default="")
    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8765)

    @property
    def app_dir(self) -> Path:
        return self.root_dir / "app"

    @property
    def data_dir(self) -> Path:
        return self.root_dir / "data"

    @property
    def cache_dir(self) -> Path:
        return self.root_dir / "cache"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "db" / "media_agent.db"

    @property
    def db_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.db_path.as_posix()}"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def work_dir(self) -> Path:
        return self.data_dir / "work"

    @property
    def output_dir(self) -> Path:
        return self.data_dir / "output"

    @property
    def profiles_dir(self) -> Path:
        return self.data_dir / "profiles"

    def ensure_dirs(self) -> None:
        for d in [
            self.data_dir / "db",
            self.raw_dir,
            self.work_dir,
            self.output_dir,
            self.profiles_dir,
            self.cache_dir / "huggingface",
            self.cache_dir / "torch",
            self.cache_dir / "playwright",
            self.cache_dir / "uv",
            self.cache_dir / "tmp",
        ]:
            d.mkdir(parents=True, exist_ok=True)

    def apply_cache_env(self) -> None:
        """强制将所有大模型权重、浏览器内核与临时文件缓存重定向到 D 盘。"""
        self.ensure_dirs()
        env_map = {
            "HF_HOME": str(self.cache_dir / "huggingface"),
            "HUGGINGFACE_HUB_CACHE": str(self.cache_dir / "huggingface" / "hub"),
            "TORCH_HOME": str(self.cache_dir / "torch"),
            "PLAYWRIGHT_BROWSERS_PATH": str(self.cache_dir / "playwright"),
            "UV_CACHE_DIR": str(self.cache_dir / "uv"),
            "TEMP": str(self.cache_dir / "tmp"),
            "TMP": str(self.cache_dir / "tmp"),
        }
        for key, val in env_map.items():
            os.environ[key] = val

    def detect_local_tools(self) -> dict[str, bool]:
        global _tools_cache
        if _tools_cache is not None:
            return _tools_cache
        tools = ["yt-dlp", "ffmpeg", "ffprobe", "gemini", "patchright", "ollama"]
        result = {t: shutil.which(t) is not None for t in tools}
        try:
            import faster_whisper  # noqa: F401
            result["faster-whisper"] = True
        except Exception:
            result["faster-whisper"] = False
        try:
            import edge_tts  # noqa: F401
            result["edge-tts"] = True
        except Exception:
            result["edge-tts"] = False
        _tools_cache = result
        return result


_settings_singleton: AppSettings | None = None
_tools_cache: dict[str, bool] | None = None


def get_settings() -> AppSettings:
    global _settings_singleton
    if _settings_singleton is None:
        _settings_singleton = AppSettings()
        _settings_singleton.apply_cache_env()
    return _settings_singleton
