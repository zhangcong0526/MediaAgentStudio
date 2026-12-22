# MediaAgent Studio — 全自动海外二创自媒体 Agent 工作台设计方案

> **定位**：基于本机（Windows 11 + RTX 4050 + 现有媒体/AI 工具链）优先跑通的「海外热点爬取 → AI 深度二创 → 抖音/视频号自动发布」Agent 工作台，支持 **本地 Web 浏览器** 与 **PyWebView 桌面客户端** 双形态运行。

---

## 1. 目标、非目标与反目标

### 目标（Phase 1 MVP 必须交付）
1. **可视化 Agent 工作台**：一套现代 Web 界面（可一键套 `PyWebView` 桌面壳双击启动），提供 **选题雷达、生产流水线、审核发布、账号中心、系统设置** 5 大核心模块。
2. **端到端真实闭环**：
   - **自动爬取**：支持 YouTube 博主/关键词定时监控 + 任意单条海外链接（YouTube / TikTok / X / Instagram）手动导入，经 `Clash Verge` + `yt-dlp` 下载至 `D:` 盘。
   - **深度二创**：`faster-whisper` (RTX 4050 CUDA) 转写 → LLM 重写中文解说稿（内置黄金前 3 秒钩子 + 节奏压缩 + 去 AI 味规则）→ `edge-tts` 中文配音 → `FFmpeg 8.1.1` (NVENC) 竖屏 9:16 重构剪辑（去原声、抽切重排、动态高亮字幕、BGM、自动封面）。
   - **自动发布**：`patchright` 反检测持久化浏览器，**首期优先打通「微信视频号助手 (`channels.weixin.qq.com`)」**（支持扫码登录态持久化、自动上传成品视频与封面、填写标题/话题、存草稿或定时发布，登录失效自动提醒扫码），并预留抖音创作者平台适配器骨架。
3. **断点可重跑 & 过程全透明**：每个二创任务按状态机分步落盘，工作台实时滚动展示 Agent 日志与中间产物（原片、转写稿、改写脚本、音频、成片），任何一步不满意或失败均可单独重跑。
4. **可扩展插件式底层**：采集源（`SourceAdapter`）、TTS（`TTSProvider`）、剪辑器（`VideoEditor`，预留 `ChatCut` MCP）、发布端（`PublishAdapter`）全部接口化，后续接入 TikTok/X/Ins 榜单、火山配音、ChatCut 精剪无需重构主干。

### 非目标（Phase 1 暂不做）
- 不做面向外部用户的安装包（NSIS/MSIX）与多用户商业化鉴权系统。
- 不做全网无差别硬爬 TikTok/Ins/X 反爬攻防（首期以 YouTube 定时巡检 + 4 平台单链直拉为主，稳字当头）。
- 不默认开启“零审核直接公开发布”（默认进入工作台待审核队列，用户可在设置中按赛道开启全自动直发）。

### 反目标（绝不允许发生）
- **简单搬运导致限流封号**：禁止直接输出仅加翻译字幕的原片，必须经过文案重构 + 重配音 + 竖屏画面节奏重构。
- **爆内存或塞满 C 盘**：本机 RAM 为 15.8 GB，严格限制并发（最多 1 个 GPU 转写/渲染任务 + 1 个发布浏览器实例），所有代码、虚拟环境、模型权重缓存、浏览器内核与视频素材**全部统一托管在 `D:\MediaAgentStudio\` 单一目录下**，通过环境变量强制重定向，做到 C 盘零新增大文件，并支持过期原片自动清理。

---

## 2. 方案选型对比（已确认采用方案一）

| 维度 | 方案一：React Web 工作台 + Python FastAPI + 可选桌面壳（已选） | 方案二：Docker n8n + 本地媒体服务 | 方案三：纯 Python (NiceGUI/Streamlit) |
| :--- | :--- | :--- | :--- |
| **体验形态** | 原生级内容运营工作台，支持浏览器 & 桌面壳双开 | 工程师流程图风格，视频预览/扫码体验差 | 表单流风格，复杂视频卡片与实时交互弱 |
| **内存占用** | 轻量化（无需常驻 Docker/WSL2） | 高（WSL2 + Docker 常驻多占 2–4 GB） | 轻量化 |
| **演进空间** | 未来打包成 C 端软件可直接外包 Tauri/PyWebView | 无法演进成 C 端产品 | 演进需推倒重写前端 |

---

## 3. 工作台界面结构草图

```text
+-------------------------------------------------------------------------+
|  MediaAgent Studio   [代理: 127.0.0.1:7897 ●]  [GPU: RTX 4050 空闲]     |
+---------------+---------------------------------------------------------+
|               |  当前页面头部（操作按钮：+ 导入链接 / 立即巡检 / 排期）    |
|  1. 选题雷达   +---------------------------------------------------------+
|  2. 生产流水线 |  [卡片/列表区]                                           |
|  3. 审核与发布 |  - 选题雷达：海外热点卡片（封面/标题/热度分/一键二创）     |
|  4. 账号中心   |  - 流水线：状态机进度条 + 脚本在线微调 + 单步重跑按钮     |
|  5. 设置与日志 |  - 审核发布：成片播放器 + 3套备选标题/标签 + 一键发抖音/视频号 |
|               +---------------------------------------------------------+
|  [桌面/网页]   |  底部折叠抽屉：实时 Agent 执行日志流 (WebSocket)          |
+---------------+---------------------------------------------------------+
```

---

## 4. 系统架构与核心流水线

```mermaid
flowchart LR
    A[选题雷达 Agent<br/>YouTube RSS/搜索 + 4平台单链] --> B[下载与转写<br/>yt-dlp + faster-whisper CUDA]
    B --> C[二创编导 Agent<br/>LLM 改写口播稿 + 去AI味 + 标题标签]
    C --> D[配音与剪辑 Agent<br/>edge-tts + FFmpeg NVENC 9:16]
    D --> E{审核闸门<br/>工作台预览 / 飞书提醒}
    E -->|通过 / 自动放行| F[发布运营 Agent<br/>patchright 抖音 + 视频号]
    F --> G[(SQLite 任务与去重库<br/>D:\MediaAgentData)]
```

### 4.1 状态机与断点重跑设计
每个 `CreationTask` 严格遵循以下状态流转，每一步产物均落盘至 `D:\MediaAgentData\work\<task_id>\`：

`PENDING` → `DOWNLOADING` → `TRANSCRIBING` → `SCRIPTING` → `TTS` → `RENDERING` → `READY_FOR_REVIEW` → `APPROVED` → `PUBLISHING` → `PUBLISHED`（任一阶段失败进入 `FAILED` 并记录错误堆栈，支持从该节点**一键重试**）。

### 4.2 关键技术栈（最大化复用本机资产）

| 模块 | 选型 | 说明 |
| :--- | :--- | :--- |
| **前端工作台** | React 19 + TypeScript + Vite + Tailwind CSS | 本地构建后可由 FastAPI 托管为单端口访问，开发期热更新 |
| **桌面套壳** | `pywebview`（可选启动入口 `desktop.py`） | 复用 Windows 原生 Edge WebView2（本机已装），安装包极小、零 Electron 内存开销 |
| **后端与调度** | Python 3.13 (`uv`) + FastAPI + SQLite (`aiosqlite`) + `APScheduler` | 零外部数据库部署依赖；ORM 层兼容后续无缝切换本机 PostgreSQL 18 |
| **采集下载** | `yt-dlp` (`2026.07.04`) + `youtube_transcript_api` | 自动注入本地 `Clash Verge` 代理（默认 `http://127.0.0.1:7897`），支持 URL 去重 |
| **语音转写** | `faster-whisper`（本机已装，CUDA 优先） | 自动检测 RTX 4050 CUDA，失败自动降级 CPU `int8`；模型权重强制缓存至 `D:\MediaAgentStudio\cache\huggingface` |
| **AI 文案二创** | 双引擎：**优先 `gemini` CLI / Gemini API** + **DeepSeek (OpenAI 兼容)** | 优先零成本复用本机已装 `gemini` CLI，并内置 DeepSeek 预设（读取本地 Key，不硬编码）；内置「黄金前 3 秒 + 口语化节奏 + 去 AI 味」System Prompt |
| **配音与字幕** | `edge-tts`（需在项目 venv 安装） | 免费、中文自然度高；自动生成逐句 `.srt` / `.ass` 动态高亮字幕 |
| **视频重剪** | `FFmpeg 8.1.1` (`h264_nvenc` 优先) | 自动裁切/高斯模糊背景适配 9:16 竖屏、抽切加速、去原声、混入配音与低音量 BGM、烧录字幕、生成封面 |
| **自动发布** | `patchright`（本机已装，持久化 Profile） | **优先打通微信视频号助手**（独立 Profile 存 `D:\MediaAgentStudio\data\profiles\weixin_channels`），支持一键弹出扫码窗、登录态检测与自动上传；同步预留抖音适配器 |
| **通知（可选）** | 飞书 Webhook / `lark-cli` | 成片就绪通知、登录态失效扫码提醒 |

---

## 5. 目录与存储规划（单一 D 盘根目录，零 C 盘大文件占用）

所有代码、依赖、模型权重缓存、浏览器内核及视频资产统一放在 **`D:\MediaAgentStudio\`** 下：

```text
D:\MediaAgentStudio\
├── app\                          # 应用代码与启动脚本
│   ├── backend\                  # FastAPI + Agent 引擎 + 调度器 (.venv 在此)
│   │   ├── app\
│   │   │   ├── api\              # REST API + WebSocket 日志流
│   │   │   ├── agents\           # radar / creator / publisher 三个 Agent
│   │   │   ├── adapters\         # source / llm / tts / editor / publish 插件接口
│   │   │   ├── models\           # SQLAlchemy 数据模型与状态机
│   │   │   └── core\             # 配置、并发锁(GPU/Browser)、D盘环境变量注入、日志总线
│   │   ├── desktop.py            # PyWebView 桌面壳启动入口
│   │   └── pyproject.toml        # uv 独立虚拟环境管理
│   ├── frontend\                 # React + Vite + Tailwind 工作台 (node_modules 在此)
│   ├── docs\superpowers\specs\   # 设计文档与实施计划归档
│   └── start.ps1                 # 一键启动脚本（注入 D 盘缓存环境变量，支持 -Desktop）
├── data\                         # 业务数据与媒体产物
│   ├── db\media_agent.db         # SQLite 数据库
│   ├── raw\                      # 下载的海外原片（支持 N 天自动清理）
│   ├── work\<task_id>\           # 转写文本、二创脚本、TTS 音频、字幕文件
│   ├── output\<task_id>\         # 最终 9:16 成片与封面图
│   └── profiles\                 # patchright 微信视频号/抖音独立浏览器登录态
└── cache\                        # 重定向后的全部大体积缓存（零占用 C 盘）
    ├── huggingface\              # HF_HOME (faster-whisper 模型权重)
    ├── playwright\               # PLAYWRIGHT_BROWSERS_PATH (浏览器内核)
    ├── uv\                       # UV_CACHE_DIR (Python 包缓存)
    └── tmp\                      # TEMP / TMP (FFmpeg/音频临时文件)
```

---

## 6. 已确认的关键决策清单

1. **统一 D 盘托管**：全部代码、依赖、模型缓存与视频数据统一放在 `D:\MediaAgentStudio\` 下，启动脚本自动注入缓存环境变量，不占用 C 盘。
2. **主力大模型**：优先复用本机 `gemini` CLI / Gemini API，同时内置 DeepSeek (OpenAI 兼容) 预设（由用户在设置页或 `.env` 配置本地 API Key，绝不硬编码）。
3. **代理与首发平台**：默认代理 `http://127.0.0.1:7897`（Clash Verge）；首期优先打通 **微信视频号助手** 自动发布，并预留抖音适配器接口。
4. **安全默认值与依赖边界**：仅在 `D:\MediaAgentStudio\app\backend\.venv` 与 `frontend\node_modules` 内安装项目依赖，不污染系统全局环境；发布默认走「工作台预览审核 → 一键上传草稿箱/发布」。
