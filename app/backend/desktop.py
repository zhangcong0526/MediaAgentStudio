from __future__ import annotations

import html
import os
import socket
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path

from app.core.config import get_settings

_SPLASH_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  html,body{margin:0;height:100%;background:#0B0B0D;color:#e4e4e7;font-family:"Microsoft YaHei UI",system-ui,sans-serif;display:flex;align-items:center;justify-content:center;overflow:hidden}
  .box{text-align:center}
  .badge{display:inline-flex;align-items:center;gap:8px;padding:6px 14px;border-radius:999px;background:rgba(245,158,11,.12);border:1px solid rgba(245,158,11,.35);color:#fbbf24;font-size:12px;letter-spacing:.12em;font-weight:700}
  .title{margin-top:16px;font-size:22px;font-weight:700;letter-spacing:.04em;color:#fff}
  .sub{margin-top:8px;font-size:12px;color:#71717a}
  .bar{margin:22px auto 0;width:180px;height:3px;border-radius:999px;background:rgba(255,255,255,.08);overflow:hidden}
  .bar i{display:block;height:100%;width:45%;border-radius:999px;background:linear-gradient(90deg,#f59e0b,#ea580c);animation:slide 1.1s ease-in-out infinite}
  @keyframes slide{0%{transform:translateX(-110%)}100%{transform:translateX(240%)}}
</style>
</head>
<body>
  <div class="box">
    <div class="badge">MEDIAAGENT STUDIO</div>
    <div class="title">海外二创导演台</div>
    <div class="sub">正在唤醒本地 AI 引擎…</div>
    <div class="bar"><i></i></div>
  </div>
</body>
</html>"""


def _build_error_html(reason: str, log_file: Path) -> str:
    safe_reason = html.escape(reason or "本地服务未在预期时间内就绪")
    safe_log = html.escape(str(log_file))
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  html,body{{margin:0;height:100%;background:#0B0B0D;color:#e4e4e7;font-family:"Microsoft YaHei UI",system-ui,sans-serif;display:flex;align-items:center;justify-content:center;overflow:hidden}}
  .card{{width:440px;max-width:90vw;padding:28px 30px;border-radius:16px;background:rgba(24,24,27,.92);border:1px solid rgba(245,158,11,.28);text-align:center;box-shadow:0 20px 60px rgba(0,0,0,.55)}}
  .badge{{display:inline-flex;padding:5px 12px;border-radius:999px;background:rgba(239,68,68,.12);border:1px solid rgba(239,68,68,.32);color:#fca5a5;font-size:11px;letter-spacing:.1em;font-weight:700}}
  .title{{margin-top:14px;font-size:19px;font-weight:700;color:#fff}}
  .reason{{margin-top:12px;padding:10px 12px;border-radius:10px;background:rgba(0,0,0,.35);border:1px solid rgba(255,255,255,.08);font-size:12px;line-height:1.55;color:#d4d4d8;word-break:break-word;text-align:left}}
  .hint{{margin-top:10px;font-size:11px;color:#71717a;word-break:break-all}}
  .btn{{margin-top:20px;display:inline-flex;align-items:center;justify-content:center;padding:9px 22px;border-radius:10px;border:none;cursor:pointer;font-size:13px;font-weight:600;color:#0B0B0D;background:linear-gradient(90deg,#f59e0b,#ea580c)}}
  .btn:hover{{filter:brightness(1.08)}}
  .btn:disabled{{opacity:.6;cursor:wait}}
</style>
</head>
<body>
  <div class="card">
    <div class="badge">引擎唤醒异常</div>
    <div class="title">本地后端暂未就绪</div>
    <div class="reason">{safe_reason}</div>
    <div class="hint">详细日志：{safe_log}</div>
    <button id="retryBtn" class="btn" onclick="this.disabled=true;this.textContent='正在重试…';if(window.pywebview&&window.pywebview.api){{window.pywebview.api.retry();}}else{{location.reload();}}">重新启动引擎</button>
  </div>
</body>
</html>"""


def _is_port_open(host: str, port: int) -> bool:
    """极速 TCP 探测，避免未启动时白等 HTTP 超时。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.08)
        return s.connect_ex((host, port)) == 0


def _is_backend_healthy(host: str, port: int, health_url: str, timeout: float = 0.5) -> bool:
    """先极速探端口，再确认 /api/health 真正返回 200，避免重启交接瞬间误判复用。"""
    if not _is_port_open(host, port):
        return False
    try:
        with urllib.request.urlopen(health_url, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _ensure_stdio(log_file: Path) -> None:
    """pythonw.exe 下 sys.stdout/stderr 为 None，会导致 uvicorn 日志初始化崩溃，必须重定向到 D 盘日志文件。"""
    log_file.parent.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        fp = open(log_file, "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = fp
        if sys.stderr is None:
            sys.stderr = fp


def _run_server(
    host: str,
    port: int,
    health_url: str,
    log_file: Path,
    state: dict[str, object],
) -> None:
    done_event = state["done"]
    assert isinstance(done_event, threading.Event)
    try:
        import uvicorn
        from app.main import app

        for attempt in range(4):
            try:
                config = uvicorn.Config(
                    app,
                    host=host,
                    port=port,
                    log_level="warning",
                    access_log=False,
                    use_colors=False,
                    log_config=None,
                )
                server = uvicorn.Server(config)
                server.run()
                return
            except (OSError, SystemExit):
                # 旧进程正在释放 8765 端口时短暂退避重试；若健康后端已就绪则直接退出
                if _is_backend_healthy(host, port, health_url, timeout=0.5):
                    return
                if attempt < 3:
                    time.sleep(0.25)
                    continue
                raise
    except BaseException as exc:
        state["error"] = f"{type(exc).__name__}: {exc}"
        log_file.parent.mkdir(parents=True, exist_ok=True)
        with open(log_file, "a", encoding="utf-8") as fp:
            fp.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] SERVER CRASH:\n")
            fp.write(traceback.format_exc())
    finally:
        done_event.set()


def _wait_ready(
    url: str,
    timeout: float = 25.0,
    stop_event: threading.Event | None = None,
) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=0.8) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            if stop_event is not None and stop_event.is_set():
                return False
            time.sleep(0.08)
    return False


def _set_windows_app_id() -> None:
    """设置独立 AppUserModelID，避免 Windows 任务栏把本应用与本机其他 pythonw 程序图标混组。"""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MediaAgent.Studio.Desktop.1")
        except Exception:
            pass


class _DesktopBootstrap:
    """统一管理后端启动、复用兜底与失败重试，消除 TOCTOU 竞态与干等卡死。"""

    def __init__(self, host: str, port: int, app_url: str, health_url: str, log_file: Path) -> None:
        self.host = host
        self.port = port
        self.app_url = app_url
        self.health_url = health_url
        self.log_file = log_file
        self.window = None
        self._lock = threading.Lock()
        self._starting = False

    def _start_and_navigate(self, prefer_existing: bool) -> None:
        with self._lock:
            if self._starting:
                return
            self._starting = True

        try:
            if prefer_existing and _is_backend_healthy(self.host, self.port, self.health_url, timeout=0.5):
                if self.window is not None:
                    self.window.load_url(self.app_url)
                return

            done_event = threading.Event()
            state: dict[str, object] = {"error": None, "done": done_event}
            server_thread = threading.Thread(
                target=_run_server,
                args=(self.host, self.port, self.health_url, self.log_file, state),
                daemon=True,
            )
            server_thread.start()

            if _wait_ready(self.health_url, timeout=25.0, stop_event=done_event):
                if self.window is not None:
                    self.window.load_url(self.app_url)
                return

            # 极小概率：服务线程退出前已有新实例接管了端口
            if _is_backend_healthy(self.host, self.port, self.health_url, timeout=0.5):
                if self.window is not None:
                    self.window.load_url(self.app_url)
                return

            reason = str(state["error"] or "本地服务启动超时（25s 内未响应 /api/health）")
            if self.window is not None:
                self.window.load_html(_build_error_html(reason, self.log_file))
        except Exception as exc:
            if self.window is not None:
                try:
                    self.window.load_html(_build_error_html(f"{type(exc).__name__}: {exc}", self.log_file))
                except Exception:
                    pass
        finally:
            with self._lock:
                self._starting = False

    def retry(self) -> None:
        if self.window is not None:
            try:
                self.window.load_html(_SPLASH_HTML)
            except Exception:
                pass
        threading.Thread(
            target=self._start_and_navigate,
            args=(True,),
            daemon=True,
        ).start()


class _RetryApi:
    """极简 js_api 包装：只暴露 retry()，避免 pywebview 递归反射 window.native 死循环。"""

    def __init__(self, on_retry) -> None:
        self._on_retry = on_retry

    def retry(self) -> None:
        self._on_retry()


def main() -> None:
    _set_windows_app_id()
    cfg = get_settings()
    cfg.apply_cache_env()

    log_file = cfg.cache_dir / "tmp" / "desktop.log"
    _ensure_stdio(log_file)

    import webview

    app_url = f"http://{cfg.host}:{cfg.port}"
    health_url = f"{app_url}/api/health"
    icon_path = cfg.app_dir / "assets" / "studio.ico"

    bootstrap = _DesktopBootstrap(cfg.host, cfg.port, app_url, health_url, log_file)
    already_running = _is_backend_healthy(cfg.host, cfg.port, health_url)

    def _retry_callback() -> None:
        bootstrap.retry()

    # 统一先秒开黑金 Splash，避免旧进程在检查与打开之间恰好退出导致 ERR_CONNECTION_REFUSED
    window = webview.create_window(
        title="MediaAgent Studio — 海外二创导演台",
        html=_SPLASH_HTML,
        width=1400,
        height=900,
        min_size=(1080, 720),
        background_color="#0B0B0D",
        js_api=_RetryApi(_retry_callback),
    )
    bootstrap.window = window

    webview.start(
        func=lambda: bootstrap._start_and_navigate(prefer_existing=already_running),
        icon=str(icon_path) if icon_path.exists() else None,
    )
    # 窗口关闭后强制退出整个进程，避免后台线程或 uvicorn 句柄残留占住 8765 端口
    os._exit(0)


if __name__ == "__main__":
    main()
