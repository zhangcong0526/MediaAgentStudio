# MediaAgent Studio — 本地 AI 视频二创导演台

> 一套专为 **Windows 本地电脑** 设计的海外视频二创与多平台发布桌面工作台。  
> 从 **选题雷达 → 原片下载 → GPU 语音转写 → LangGraph 编导与 Critic 自动审计 → 中文配音与字幕 → 9:16 竖屏精剪 → 所见即所得审片与封面排版 → 一键静默发布 / 下载拖拽**，全部在一台电脑上完成。

---

## 核心功能一览

- **选题雷达（Radar）**：聚合国内 **微博热搜 / 抖音热榜** 与海外 **X 热搜**（`twscrape` 直连 + 中文翻译），支持 YouTube / TikTok / X 视频搜索与 **卡片内原地 360p 预览**（缓存按平台与原始 ID 隔离防串片，7 天自动淘汰）。
- **LangGraph AI 二创产线（Pipeline）**：
  - `STEP 01` 下载原片（`yt-dlp` + 代理 + Cookies 自动回退防 403）
  - `STEP 02` 语音转写（自动注册本机 `nvidia/*/bin` CUDA DLL，**RTX 4050 GPU 加速 + 模型进程内缓存复用**）
  - `STEP 03` LLM 编导 + Critic 自动审计打回重写（`gemini_cli` 30s 超时自动回退 **DeepSeek API**，直连 → 显式代理 → 系统环境三链路容错）
  - `STEP 04` 中文配音与 ASS 字幕（中文视频自动跳过保留原声；外语视频支持 **`Edge-TTS` → 豆包语音 2.0 `seed-tts-2.0` → Windows 离线 SAPI** 三级兜底）
  - `STEP 05` 9:16 竖屏精剪（内置 `高光 60s` / `拼剪 90s` / `快剪 30s` / `完整原片`，`atempo=1.0309` 音画同步，FFmpeg 真实渲染进度条）
  - 全链路 **Trace 耗时瀑布图** + `gpu_lock` 超时保护 + 任务级防并发重入
- **所见即所得审片与发布（Studio）**：
  - 真机 9:16 边框预览，支持 **`视频` / `封面排版`** 双切换与 **`3:4 安全区`** 参考线；
  - 支持直接编辑标题 / 封面大字 / `#话题标签`、**上传自定义封面**、**一键抽 3 张候选帧**；
  - 支持一键分发至 **微信视频号 / 抖音（后台静默 `headless` 模式）**，也支持 **`下载成片` / `下载封面` / `打开目录` / `复制文案`** 5 秒手动拖拽上传。
- **桌面秒开体验**：双击即弹黑金 Splash 窗口，后台并发唤醒后端，`/api/settings` 非阻塞 SWR 秒开。

---

## 环境要求（小白检查清单）

| 软件 | 要求 | 说明 |
| --- | --- | --- |
| 操作系统 | Windows 10 / 11（64 位） | 推荐将仓库放在 **`D:\MediaAgentStudio`**（所有数据与缓存默认托管在此目录） |
| Python | 3.11 ~ 3.13 | 安装时勾选 **`Add Python to PATH`** |
| Node.js | 20+ | 推荐安装 `pnpm`（`npm install -g pnpm`） |
| FFmpeg | 已加入 `PATH` | 命令行输入 `ffmpeg -version` 有输出即可 |
| 网络代理（可选） | Clash Verge 等 | 拉取 YouTube / TikTok / X 视频需要（默认端口 `7897`） |
| NVIDIA GPU（可选） | 支持 CUDA 的显卡 | 无独显也能自动降级 CPU 运行 `faster-whisper` |

---

## 零基础 4 步安装教程

打开 **PowerShell**，逐条复制粘贴执行：

### 第 1 步：克隆仓库

```powershell
git clone https://github.com/zhangcong0526/MediaAgentStudio.git D:\MediaAgentStudio
cd D:\MediaAgentStudio
```

> 如果你想放在其他盘（例如 `E:\MediaAgentStudio`），后续启动前在环境变量里设置 `MEDIA_AGENT_ROOT_DIR=E:\MediaAgentStudio`，或修改 `app\start.ps1` 中的 `$Root`。

### 第 2 步：安装后端 Python 依赖

```powershell
cd D:\MediaAgentStudio\app\backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e .
```

### 第 3 步：安装浏览器自动化内核（可选，用于登录与自动发布）

```powershell
.\.venv\Scripts\python.exe -m patchright install chromium
```

> 如果本机已安装 Google Chrome，程序会优先直接复用本机 Chrome，无需重复下载。

### 第 4 步：安装并构建前端界面

```powershell
cd D:\MediaAgentStudio\app\frontend
pnpm install
pnpm build
```

---

## 启动工作台

```powershell
# 方式 A：桌面客户端模式（推荐，带独立黑金窗口与 Splash 秒开）
powershell -ExecutionPolicy Bypass -File D:\MediaAgentStudio\app\start.ps1 -Desktop

# 方式 B：浏览器 Web 模式（默认打开 http://127.0.0.1:8765）
powershell -ExecutionPolicy Bypass -File D:\MediaAgentStudio\app\start.ps1
```

### 没有独立显卡（纯 CPU 电脑）怎么启动？

**无需修改任何启动命令，直接按上面方式启动即可！** 程序已内置完整的自动降级逻辑：

1. **语音转写（`STEP 02`）**：未检测到 NVIDIA CUDA 或缺少 `cublas64_12.dll` 时，会**自动降级为 CPU `int8` 模式**正常运行（日志会提示降级信息）。
   - **提速建议**：首次启动后，进入 **「导演台设置」** 将 **Whisper 语音模型** 从 `small` 改为 **`tiny`**，纯 CPU 转写速度可提升 2~3 倍；若只做中文 MV / 带原声视频二创，也可直接点 `STEP 04` 的跳过按钮。
2. **9:16 竖屏精剪（`STEP 05`）**：未检测到 `h264_nvenc` 硬件编码时，会**自动回退至 CPU `libx264`** 正常渲染出片，建议优先使用 **`快剪 30s`** 或 **`高光 60s`** 预设。
3. **LLM 编导与配音（`STEP 03` / `STEP 04`）**：完全不依赖本地显卡（走云端 DeepSeek API / `Edge-TTS` / 豆包语音 2.0）。

---

## 首次使用配置（全部在界面内完成）

启动后，打开左侧 **「导演台设置」**：

1. **代理地址**：填入你的本地代理地址（如 `http://127.0.0.1:7897`），点击 **「测通」** 确认连通 YouTube。
2. **主力二创 LLM 引擎**：
   - 最稳最快推荐选择 **`DeepSeek API`**，填入你的 `DeepSeek API Key`（`sk-...`）。
   - 若选择 **`Gemini CLI`**，当其 30 秒无响应时，只要填了 `DeepSeek API Key` 就会自动无缝回退到 DeepSeek。
3. **配音引擎（TTS）**：
   - 默认 **`Edge-TTS` 免费主力**；
   - 可选填入 **豆包语音 2.0** 的 `API Key`（从火山引擎「豆包语音」控制台获取，非火山方舟 Key；默认 `Resource ID` 为 `seed-tts-2.0`）作为第一备用或主力；断网时仍会自动兜底 Windows 离线 SAPI。
4. **海外采集 Cookies**（在 **「账号矩阵」** 或 **「导演台设置」**）：
   - 上传 `youtube_cookies.txt`、`tiktok_cookies.txt`、`x_cookies.txt`（推荐 Netscape 格式），即可在「选题雷达」中带登录态预览和下载原片。
5. **发布账号登录**（在 **「账号矩阵」**）：
   - 新增微信视频号 / 抖音账号并点击扫码登录，登录态保存在本地 `data\profiles\`。

---

## 日常创作流程

1. **选题雷达**：从微博/抖音/X 热榜找灵感 → 搜索海外视频 → 卡片内原地 360p 预览 → 点击 **「一键 AI 二创」**。
2. **二创产线**：自动完成下载 → RTX 4050 转写 → 编导 + Critic 审计 → 配音（中文自动跳过）→ 9:16 精剪；任务完成后点击右上角 **「去审核发布 →」**。
3. **审核发布**：
   - 切换 **`视频` / `封面排版`** 查看 **`3:4 安全区`** 与信息流叠加效果；
   - 点击 **`抽 3 帧`** 或 **`上传封面`** 确定封面，微调标题与 `#话题标签` 后保存；
   - 勾选账号一键后台静默发布，或点击 **`下载成片` / `打开目录` / `复制文案`** 手动拖拽上传。

---

## 常见问题排查（FAQ）

- **Q1：为什么首次点击「选题雷达」视频预览失败 / 403？**  
  A：确认本地代理已启动且「导演台设置」中已上传对应平台的 `cookies.txt`。
- **Q2：RTX 4050 显卡转写没有走 CUDA？**  
  A：程序会自动查找 `nvidia\*\bin`（如 `cublas64_12.dll`）。如仍降级 CPU，请确认已安装 `nvidia-cublas-cu12` / `nvidia-cudnn-cu12` 到对应 Python 环境。
- **Q3：运行 `start.ps1` 提示“端口 8765 被占用”？**  
  A：关闭旧窗口后重试；也可在启动参数中指定其他端口：`-Port 8766`。
- **Q4：我的个人密钥和 Cookies 会不会被提交到 Git？**  
  A：不会。`.gitignore` 已严格排除 `data/`、`cache/`、`*.db`、`*cookies*.txt`、`.env` 等所有个人敏感目录。

---

## 目录结构

```text
D:\MediaAgentStudio
├── app/
│   ├── backend/          # FastAPI + LangGraph + faster-whisper + FFmpeg + Patchright
│   ├── frontend/         # React 19 + Vite + Tailwind CSS v4
│   ├── assets/           # 桌面应用图标
│   └── start.ps1         # 一键启动脚本（桌面 / Web 双模式）
├── .env.example          # 环境变量模板
├── .gitignore            # 严格隔离所有个人数据、密钥、Cookies 与缓存
└── README.md             # 小白保姆级安装使用指南
```

---

## 免责声明

本项目仅供学习、研究与个人效率提升使用。使用第三方平台抓取、AI 二创及发布功能时，请务必遵守各平台服务条款与当地版权法律法规。
