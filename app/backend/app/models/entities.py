from __future__ import annotations

import enum
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskStatus(str, enum.Enum):
    PENDING = "PENDING"
    DOWNLOADING = "DOWNLOADING"
    TRANSCRIBING = "TRANSCRIBING"
    SCRIPTING = "SCRIPTING"
    WAITING_SCRIPT = "WAITING_SCRIPT"
    TTS = "TTS"
    WAITING_RENDER = "WAITING_RENDER"
    RENDERING = "RENDERING"
    READY_FOR_REVIEW = "READY_FOR_REVIEW"
    APPROVED = "APPROVED"
    PUBLISHING = "PUBLISHING"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"


class AccountStatus(str, enum.Enum):
    UNKNOWN = "UNKNOWN"
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"


class SourceChannel(Base):
    __tablename__ = "source_channels"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(32), default="youtube")
    name: Mapped[str] = mapped_column(String(128))
    url: Mapped[str] = mapped_column(String(512), unique=True)
    category: Mapped[str] = mapped_column(String(64), default="AI科技")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    videos: Mapped[list["SourceVideo"]] = relationship(back_populates="channel")


class SourceVideo(Base):
    __tablename__ = "source_videos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    channel_id: Mapped[int | None] = mapped_column(ForeignKey("source_channels.id"), nullable=True)
    platform: Mapped[str] = mapped_column(String(32), default="youtube")
    external_id: Mapped[str] = mapped_column(String(128), index=True)
    url: Mapped[str] = mapped_column(String(1024), unique=True)
    title: Mapped[str] = mapped_column(String(512))
    author: Mapped[str] = mapped_column(String(128), default="")
    thumbnail_url: Mapped[str] = mapped_column(String(1024), default="")
    duration_sec: Mapped[int] = mapped_column(Integer, default=0)
    view_count: Mapped[int] = mapped_column(Integer, default=0)
    like_count: Mapped[int] = mapped_column(Integer, default=0)
    heat_score: Mapped[float] = mapped_column(Float, default=0.0)
    raw_video_path: Mapped[str] = mapped_column(String(1024), default="")
    published_at: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    channel: Mapped[SourceChannel | None] = relationship(back_populates="videos")
    tasks: Mapped[list["CreationTask"]] = relationship(back_populates="video")


class CreationTask(Base):
    __tablename__ = "creation_tasks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(ForeignKey("source_videos.id"), index=True)
    status: Mapped[TaskStatus] = mapped_column(Enum(TaskStatus), default=TaskStatus.PENDING)
    stage_progress: Mapped[int] = mapped_column(Integer, default=0)  # 0~100 当前阶段进度百分比
    source_language: Mapped[str] = mapped_column(String(32), default="")
    tts_skipped: Mapped[bool] = mapped_column(Boolean, default=False)
    critic_score: Mapped[int] = mapped_column(Integer, default=0)
    critic_feedback: Mapped[str] = mapped_column(Text, default="")
    rewrite_rounds: Mapped[int] = mapped_column(Integer, default=0)
    failed_stage: Mapped[str] = mapped_column(String(32), default="")
    error_message: Mapped[str] = mapped_column(Text, default="")

    transcript_text: Mapped[str] = mapped_column(Text, default="")
    transcript_segments_json: Mapped[str] = mapped_column(Text, default="")  # JSON list of {start, end, text}
    hook_line: Mapped[str] = mapped_column(Text, default="")
    script_json: Mapped[str] = mapped_column(Text, default="")  # JSON string of ScriptResult
    selected_title: Mapped[str] = mapped_column(String(256), default="")
    tags_csv: Mapped[str] = mapped_column(String(512), default="")
    cover_text: Mapped[str] = mapped_column(String(128), default="")

    audio_path: Mapped[str] = mapped_column(String(1024), default="")
    subtitle_path: Mapped[str] = mapped_column(String(1024), default="")
    output_video_path: Mapped[str] = mapped_column(String(1024), default="")
    output_cover_path: Mapped[str] = mapped_column(String(1024), default="")

    target_platform: Mapped[str] = mapped_column(String(32), default="weixin_channels")
    publish_mode: Mapped[str] = mapped_column(String(32), default="draft")
    max_duration_sec: Mapped[int] = mapped_column(Integer, default=60)  # 0 表示不限制保留完整
    clip_mode: Mapped[str] = mapped_column(String(32), default="single_highlight")
    clip_plan_json: Mapped[str] = mapped_column(Text, default="")  # JSON of ClipPlan
    published_url: Mapped[str] = mapped_column(String(1024), default="")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    video: Mapped[SourceVideo] = relationship(back_populates="tasks")


class PublishAccount(Base):
    __tablename__ = "publish_accounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    platform: Mapped[str] = mapped_column(String(32))  # weixin_channels | douyin
    name: Mapped[str] = mapped_column(String(128))
    profile_dir: Mapped[str] = mapped_column(String(1024))
    status: Mapped[AccountStatus] = mapped_column(Enum(AccountStatus), default=AccountStatus.UNKNOWN)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TaskLog(Base):
    __tablename__ = "task_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    stage: Mapped[str] = mapped_column(String(32), default="SYSTEM")
    level: Mapped[str] = mapped_column(String(16), default="INFO")
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TraceSpan(Base):
    __tablename__ = "trace_spans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[int] = mapped_column(Integer, index=True)
    run_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    parent_span_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    node: Mapped[str] = mapped_column(String(32))  # download | transcribe | scriptwriter | critic | clip_selector | tts | render
    kind: Mapped[str] = mapped_column(String(16), default="tool")  # tool | llm | gate
    name: Mapped[str] = mapped_column(String(64), default="")  # yt-dlp | faster-whisper | gemini_cli | edge-tts | ffmpeg
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | ok | skipped | error
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    input_summary: Mapped[str] = mapped_column(String(400), default="")
    output_summary: Mapped[str] = mapped_column(String(400), default="")
    detail_json: Mapped[str] = mapped_column(Text, default="")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SystemSetting(Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TrendKeyword(Base):
    __tablename__ = "trend_keywords"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    keyword: Mapped[str] = mapped_column(String(128), index=True)
    platform: Mapped[str] = mapped_column(String(32), default="youtube")
    source: Mapped[str] = mapped_column(String(64), default="Google Trends (US)")
    traffic: Mapped[str] = mapped_column(String(32), default="")
    summary: Mapped[str] = mapped_column(String(240), default="")
    period_date: Mapped[str] = mapped_column(String(16), index=True)  # YYYY-MM-DD
    hit_count: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
