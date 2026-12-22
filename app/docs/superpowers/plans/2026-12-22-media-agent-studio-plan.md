# MediaAgent Studio Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在本机 `D:\MediaAgentStudio\` 单一目录下搭建并跑通一套「海外热点爬取 → AI 深度二创 → 微信视频号自动发布」Agent 工作台，支持 Web 浏览器与 PyWebView 桌面客户端双形态运行。

**Architecture:** 采用前后端分离的本地轻量化架构。后端以 Python 3.13 (`uv`) + FastAPI + SQLite (`aiosqlite`) + APScheduler 驱动「选题雷达 / 二创生产 / 发布运营」三类 Agent，并通过插件式 Adapter 隔离采集源、LLM、TTS、视频剪辑与发布平台，借助严格并发锁（1 GPU + 1 Browser）保护本机 15.8 GB 内存；前端采用 React + TypeScript + Vite + Tailwind 构建 5 大工作台视图，构建后可由 FastAPI 托管并通过 `pywebview` 一键套壳为桌面应用。

**Tech Stack:** Python 3.13 (`uv`), FastAPI, SQLAlchemy 2.x (`aiosqlite`), APScheduler, `yt-dlp`, `faster-whisper`, `edge-tts`, `FFmpeg 8.1.1`, `patchright`, `pywebview`, React 19, TypeScript, Vite, Tailwind CSS, Lucide Icons, Pytest, Vitest.

**Spec:** `C:\Users\ZHANGCONG\.gemini\antigravity\brain\67c93cb2-f504-40db-8d9c-fba0c324a83f\design-spec.md`（Task 1 会同步归档至 `D:\MediaAgentStudio\app\docs\superpowers\specs\2026-12-22-media-agent-studio-design.md`）

## Global Constraints

- 所有代码、虚拟环境、大体积模型缓存、浏览器内核与视频素材**统一放在 `D:\MediaAgentStudio\`**（`app/`、`data/`、`cache/`），启动脚本与后端入口必须强制重定向 `HF_HOME`、`TORCH_HOME`、`PLAYWRIGHT_BROWSERS_PATH`、`UV_CACHE_DIR`、`TEMP`、`TMP` 至 `D:\MediaAgentStudio\cache\`，做到 C 盘零新增大文件。
- 严格硬件并发上限：同一时刻最多运行 **1 个 GPU/转写/渲染任务** 与 **1 个浏览器发布实例**。
- 默认代理地址：`http://127.0.0.1:7897`（Clash Verge），支持工作台配置修改与一键测通。
- 主力 LLM 双引擎：优先复用本机 `gemini` CLI（`gemini_cli`）或 Gemini API，同时内置 DeepSeek (`https://api.deepseek.com`, OpenAI 兼容) 预设；严禁在代码或仓库中硬编码任何 API Key。
- 首发平台优先打通 **微信视频号助手 (`channels.weixin.qq.com`)**，默认模式为「工作台预览审核 → 一键存草稿/发布」，并预留抖音适配器骨架。
- 依赖仅安装在项目局部环境（`D:\MediaAgentStudio\app\backend\.venv` 与 `frontend\node_modules`），不污染系统全局环境。

## Review Focus

1. **代理不可达超时防护**：当 `Clash Verge` 未启动或 `127.0.0.1:7897` 拒绝连接时，采集与测通必须在超时时间内返回清晰中文错误，不得卡死调度器（Task 2 测试覆盖）。
2. **CUDA 显存不足自动降级**：`faster-whisper` 在 RTX 4050 (6 GB) 显存不足或 CUDA 初始化异常时，自动降级为 CPU `int8` 并记录警告日志，任务不崩溃（Task 3 测试覆盖）。
3. **LLM 非纯 JSON 输出容错**：当 `gemini` CLI 或 DeepSeek 输出包含 Markdown 代码块或前后赘语时，脚本解析器仍能稳健提取结构化 JSON，缺失关键字段时明确报错（Task 3 测试覆盖）。
4. **FFmpeg 硬件编码与异常源片容错**：当 `h264_nvenc` 不可用或源片为超宽屏/无音轨时，自动降级 `libx264` 并正常产出 1080×1920 竖屏成片与封面（Task 4 测试覆盖）。
5. **视频号登录态过期与浏览器锁释放**：当微信视频号 Cookie 过期或用户中途关闭登录弹窗时，`patchright` 必须释放浏览器锁、将账号状态更新为 `EXPIRED` 且不残留孤立进程（Task 6 测试覆盖）。

---

### Task 1: D 盘根目录脚手架、环境隔离、数据模型与 FastAPI 底座

**Files:**
- Create: `D:\MediaAgentStudio\app\backend\pyproject.toml`
- Create: `D:\MediaAgentStudio\app\backend\app\core\config.py`
- Create: `D:\MediaAgentStudio\app\backend\app\core\locks.py`
- Create: `D:\MediaAgentStudio\app\backend\app\models\db.py`
- Create: `D:\MediaAgentStudio\app\backend\app\models\entities.py`
- Create: `D:\MediaAgentStudio\app\backend\app\main.py`
- Create: `D:\MediaAgentStudio\app\backend\app\api\settings.py`
- Test: `D:\MediaAgentStudio\app\backend\tests\test_config_and_db.py`

**Interfaces:**
- Consumes: 无（首任务）
- Produces:
  - `AppSettings` (`root_dir`, `data_dir`, `cache_dir`, `proxy_url`, `llm_provider`, `deepseek_api_key`, `tts_voice`, `apply_cache_env()`)
  - `GPU_LOCK: asyncio.Semaphore(1)`, `BROWSER_LOCK: asyncio.Semaphore(1)`
  - ORM Models: `SourceChannel`, `SourceVideo`, `CreationTask`, `TaskStatus` (Enum), `PublishAccount`, `TaskLog`, `SystemSetting`
  - FastAPI `app` with `GET /api/health`, `GET/PUT /api/settings`, `POST /api/settings/test-proxy`

- [ ] **Step 1: 创建 `D:\MediaAgentStudio\{app,data,cache}` 目录结构并同步归档设计文档与实施计划**
- [ ] **Step 2: 初始化 `backend/pyproject.toml` 并通过 `uv sync` 安装后端依赖至 `.venv`（缓存指向 `D:\MediaAgentStudio\cache\uv`）**
- [ ] **Step 3: 编写失败测试 `tests/test_config_and_db.py`**（断言 `apply_cache_env()` 将 6 个缓存环境变量全部指向 `D:\MediaAgentStudio\cache\...`；断言 SQLite 初始化与 `CreationTask` 状态流转读写正常；断言 `GET /api/health` 返回 200 及本机工具探测结果）
- [ ] **Step 4: 运行 `pytest tests/test_config_and_db.py -v` 确认失败**
- [ ] **Step 5: 实现 `config.py`、`locks.py`、`db.py`、`entities.py`、`settings.py`、`main.py`**
- [ ] **Step 6: 运行 `pytest tests/test_config_and_db.py -v` 确认全部通过**

---

### Task 2: 选题雷达 Agent 与采集下载适配器（`yt-dlp` + YouTube 巡检 + 4 平台单链导入）

**Files:**
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\source_base.py`
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\youtube_source.py`
- Create: `D:\MediaAgentStudio\app\backend\app\agents\radar.py`
- Create: `D:\MediaAgentStudio\app\backend\app\api\radar.py`
- Test: `D:\MediaAgentStudio\app\backend\tests\test_radar.py`

**Interfaces:**
- Consumes: `AppSettings`, `SourceChannel`, `SourceVideo` (Task 1)
- Produces:
  - `SourceAdapter` Protocol (`fetch_channel_videos`, `probe_url`, `download_video`)
  - `RadarAgent` (`scan_channels()`, `import_single_url(url: str) -> SourceVideo`, `download_source(video_id: int) -> Path`)
  - REST API: `GET/POST/DELETE /api/radar/channels`, `POST /api/radar/scan`, `POST /api/radar/import-url`, `GET /api/radar/videos`

- [ ] **Step 1: 编写失败测试 `tests/test_radar.py`**（含 URL 去重测试、YouTube 频道元数据解析与热度分计算测试、**Review Focus #1：代理不可达时超时返回明确中文错误不阻塞**）
- [ ] **Step 2: 运行 `pytest tests/test_radar.py -v` 确认失败**
- [ ] **Step 3: 实现 `source_base.py`、`youtube_source.py`（封装 `yt-dlp` 子进程并注入 `--proxy` 与超时控制）、`radar.py`、`api/radar.py`**
- [ ] **Step 4: 运行 `pytest tests/test_radar.py -v` 确认通过**

---

### Task 3: 语音转写与双引擎 LLM 二创编导（`faster-whisper` + `gemini` CLI / DeepSeek）

**Files:**
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\transcriber.py`
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\llm_base.py`
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\llm_providers.py`
- Create: `D:\MediaAgentStudio\app\backend\app\agents\scriptwriter.py`
- Test: `D:\MediaAgentStudio\app\backend\tests\test_transcribe_and_script.py`

**Interfaces:**
- Consumes: `AppSettings`, `GPU_LOCK` (Task 1)
- Produces:
  - `Transcriber.transcribe(video_path: Path) -> TranscriptResult` (`language`, `full_text`, `segments`)
  - `LLMAdapter` 实现：`GeminiCLIProvider`（调用本机 `gemini` CLI）、`OpenAICompatProvider`（内置 DeepSeek 预设）
  - `ScriptResult` (`hook_line`, `narration_segments: list[str]`, `titles: list[str]` (3 条), `tags: list[str]`, `cover_text: str`)
  - `ScriptwriterAgent.generate(transcript: TranscriptResult, meta: dict) -> ScriptResult`

- [ ] **Step 1: 编写失败测试 `tests/test_transcribe_and_script.py`**（含 **Review Focus #2：CUDA 初始化失败自动降级 CPU `int8`**；**Review Focus #3：LLM 返回带 Markdown 代码块/多余解释文本时稳健提取 JSON**；双引擎路由切换测试）
- [ ] **Step 2: 运行 `pytest tests/test_transcribe_and_script.py -v` 确认失败**
- [ ] **Step 3: 实现 `transcriber.py`、`llm_base.py`、`llm_providers.py`、`scriptwriter.py`（内置融合黄金前 3 秒钩子、口语节奏压缩与去 AI 味的 System Prompt）**
- [ ] **Step 4: 运行 `pytest tests/test_transcribe_and_script.py -v` 确认通过**

---

### Task 4: 中文配音与 FFmpeg NVENC 竖屏重构剪辑引擎（`edge-tts` + `FFmpeg 8.1.1`）

**Files:**
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\tts_base.py`
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\edge_tts_provider.py`
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\editor_base.py`
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\ffmpeg_editor.py`
- Test: `D:\MediaAgentStudio\app\backend\tests\test_tts_and_editor.py`

**Interfaces:**
- Consumes: `AppSettings`, `GPU_LOCK` (Task 1), `ScriptResult` (Task 3)
- Produces:
  - `EdgeTTSProvider.synthesize(segments: list[str], out_dir: Path, voice: str) -> AudioWithSubtitles` (`audio_path`, `ass_path`, `duration_sec`)
  - `FFmpegEditor.render_vertical(raw_video: Path, audio: Path, ass_path: Path, cover_text: str, out_dir: Path) -> RenderResult` (`video_path`, `cover_path`, `encoder_used`)

- [ ] **Step 1: 编写失败测试 `tests/test_tts_and_editor.py`**（使用 `FFmpeg` 动态生成的 3 秒测试视频做真实渲染测试：断言产出 1080×1920 竖屏 mp4 与 jpg 封面；**Review Focus #4：`h264_nvenc` 失败时自动回退 `libx264` 且兼容无音轨/横屏源片**）
- [ ] **Step 2: 运行 `pytest tests/test_tts_and_editor.py -v` 确认失败**
- [ ] **Step 3: 实现 `tts_base.py`、`edge_tts_provider.py`（生成配音与竖屏动态高亮 `.ass` 字幕）、`editor_base.py`、`ffmpeg_editor.py`（去原声、高斯模糊背景适配 9:16、节奏抽切、烧录字幕、合成带大字标题的竖屏封面）**
- [ ] **Step 4: 运行 `pytest tests/test_tts_and_editor.py -v` 确认通过**

---

### Task 5: 流水线状态机编排器、断点重跑、定时调度与 WebSocket 日志总线

**Files:**
- Create: `D:\MediaAgentStudio\app\backend\app\core\log_bus.py`
- Create: `D:\MediaAgentStudio\app\backend\app\agents\pipeline.py`
- Create: `D:\MediaAgentStudio\app\backend\app\core\scheduler.py`
- Create: `D:\MediaAgentStudio\app\backend\app\api\tasks.py`
- Modify: `D:\MediaAgentStudio\app\backend\app\main.py`（挂载路由、WebSocket `/ws/logs`、生命周期启停调度器与静态文件预览端点）
- Test: `D:\MediaAgentStudio\app\backend\tests\test_pipeline.py`

**Interfaces:**
- Consumes: `RadarAgent` (Task 2), `Transcriber` / `ScriptwriterAgent` (Task 3), `EdgeTTSProvider` / `FFmpegEditor` (Task 4), `GPU_LOCK` (Task 1)
- Produces:
  - `LogBus.publish(task_id, stage, level, message)` + `WebSocket /ws/logs`
  - `PipelineOrchestrator` (`create_task(video_id)`, `run_task(task_id, start_from: TaskStatus | None = None)`)
  - REST API: `GET/POST /api/tasks`, `GET /api/tasks/{id}`, `PATCH /api/tasks/{id}/script`（在线微调脚本/标题）, `POST /api/tasks/{id}/retry`, `POST /api/tasks/{id}/approve`, `GET /api/media/{task_id}/{filename}`

- [ ] **Step 1: 编写失败测试 `tests/test_pipeline.py`**（Mock 外部适配器验证完整状态机流转、失败后从 `SCRIPTING` 或 `RENDERING` 断点重跑跳过已完成步骤、并发任务排队不冲突、WebSocket 日志广播）
- [ ] **Step 2: 运行 `pytest tests/test_pipeline.py -v` 确认失败**
- [ ] **Step 3: 实现 `log_bus.py`、`pipeline.py`、`scheduler.py`、`api/tasks.py` 并更新 `main.py`**
- [ ] **Step 4: 运行 `pytest tests/test_pipeline.py -v` 确认通过**

---

### Task 6: 微信视频号助手自动发布适配器（`patchright` 持久化 Profile）+ 抖音预留接口

**Files:**
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\publish_base.py`
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\weixin_channels.py`
- Create: `D:\MediaAgentStudio\app\backend\app\adapters\douyin_stub.py`
- Create: `D:\MediaAgentStudio\app\backend\app\agents\publisher.py`
- Create: `D:\MediaAgentStudio\app\backend\app\api\accounts.py`
- Test: `D:\MediaAgentStudio\app\backend\tests\test_publisher.py`

**Interfaces:**
- Consumes: `AppSettings`, `BROWSER_LOCK`, `PublishAccount`, `CreationTask` (Task 1), `LogBus` (Task 5)
- Produces:
  - `PublishAdapter` Protocol (`open_login_browser`, `check_login_status`, `publish_video(video_path, title, tags, cover_path, mode)`)
  - `WeixinChannelsAdapter`（Profile 持久化至 `D:\MediaAgentStudio\data\profiles\weixin_channels_<id>`，支持 `draft` 存草稿与 `publish` 立即/定时发布）
  - REST API: `GET/POST/DELETE /api/accounts`, `POST /api/accounts/{id}/login`, `POST /api/accounts/{id}/check`, `POST /api/tasks/{id}/publish`

- [ ] **Step 1: 编写失败测试 `tests/test_publisher.py`**（Mock `patchright` 验证登录态检查、上传流程编排、**Review Focus #5：Cookie 过期或窗口被关闭时释放 `BROWSER_LOCK` 并标记账号 `EXPIRED`**）
- [ ] **Step 2: 运行 `pytest tests/test_publisher.py -v` 确认失败**
- [ ] **Step 3: 实现 `publish_base.py`、`weixin_channels.py`、`douyin_stub.py`、`publisher.py`、`api/accounts.py`**
- [ ] **Step 4: 运行 `pytest tests/test_publisher.py -v` 确认通过**

---

### Task 7: React 现代 Web 工作台 + PyWebView 桌面壳 + 一键启动脚本

**Files:**
- Create: `D:\MediaAgentStudio\app\frontend\`（Vite + React 19 + TypeScript + Tailwind CSS 项目）
- Create: `D:\MediaAgentStudio\app\frontend\src\api\client.ts`
- Create: `D:\MediaAgentStudio\app\frontend\src\pages\RadarPage.tsx`（选题雷达：博主管理 / 立即巡检 / 粘贴单链导入 / 热点卡片一键二创）
- Create: `D:\MediaAgentStudio\app\frontend\src\pages\PipelinePage.tsx`（生产流水线：步骤进度条 / 在线编辑改写稿与标题 / 断点重跑）
- Create: `D:\MediaAgentStudio\app\frontend\src\pages\ReviewPage.tsx`（审核与发布：9:16 视频播放器 / 3 套备选标题切换 / 一键存微信视频号草稿或发布）
- Create: `D:\MediaAgentStudio\app\frontend\src\pages\AccountsPage.tsx`（账号中心：微信视频号一键扫码登录 / 登录态体检 / 抖音占位）
- Create: `D:\MediaAgentStudio\app\frontend\src\pages\SettingsPage.tsx`（代理测通 / Gemini CLI & DeepSeek 切换 / TTS 音色 / D 盘存储占用与一键清理）
- Create: `D:\MediaAgentStudio\app\frontend\src\components\LogDrawer.tsx`（底部可折叠 WebSocket 实时 Agent 日志终端）
- Create: `D:\MediaAgentStudio\app\backend\desktop.py`（PyWebView 桌面壳入口）
- Create: `D:\MediaAgentStudio\app\start.ps1`（注入全部 D 盘缓存环境变量，支持 `-Desktop` 桌面模式与默认 Web 模式）

**Interfaces:**
- Consumes: Task 1–6 全部 REST API 与 `/ws/logs`
- Produces:
  - 完整静态构建 `frontend/dist`（由 FastAPI 自动托管，实现单进程/单端口访问）
  - 一键启动命令：`.\start.ps1`（浏览器打开工作台）与 `.\start.ps1 -Desktop`（桌面客户端窗口打开）

- [ ] **Step 1: 用 `pnpm` 初始化前端项目并配置 Tailwind CSS 与 API 代理**
- [ ] **Step 2: 实现 API 客户端与 5 大页面 + `LogDrawer` 实时日志抽屉**
- [ ] **Step 3: 运行 `pnpm run typecheck` 与 `pnpm run build` 验证前端零报错构建**
- [ ] **Step 4: 实现 `desktop.py` 与 `start.ps1`，在 `main.py` 挂载 `frontend/dist`**
- [ ] **Step 5: 运行全量后端测试 `pytest -v` + 启动服务实测健康检查、前端页面加载及 D 盘环境变量验证**
