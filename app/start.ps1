param(
    [switch]$Desktop,
    [int]$Port = 8765
)

$ErrorActionPreference = "Stop"
$Root = "D:\MediaAgentStudio"
$BackendDir = "$Root\app\backend"
$PythonExe = "$BackendDir\.venv\Scripts\python.exe"

# 强制将所有大模型权重、浏览器内核与临时文件缓存重定向到 D 盘
$env:MEDIA_AGENT_ROOT_DIR = $Root
$env:MEDIA_AGENT_PORT = "$Port"
$env:HF_HOME = "$Root\cache\huggingface"
$env:HUGGINGFACE_HUB_CACHE = "$Root\cache\huggingface\hub"
$env:TORCH_HOME = "$Root\cache\torch"
$env:PLAYWRIGHT_BROWSERS_PATH = "$Root\cache\playwright"
$env:UV_CACHE_DIR = "$Root\cache\uv"
$env:TEMP = "$Root\cache\tmp"
$env:TMP = "$Root\cache\tmp"

Set-Location $BackendDir

if ($Desktop) {
    Write-Host "[MediaAgent Studio] 正在以桌面客户端模式启动（所有缓存与数据托管于 D:\MediaAgentStudio）..." -ForegroundColor Cyan
    & $PythonExe desktop.py
} else {
    $url = "http://127.0.0.1:$Port"
    Write-Host "[MediaAgent Studio] 正在启动本地 Web 工作台：$url" -ForegroundColor Cyan
    Write-Host "[MediaAgent Studio] 缓存与媒体资产均托管于：$Root" -ForegroundColor DarkGray
    Start-Job -ScriptBlock {
        param($u)
        Start-Sleep -Seconds 2
        Start-Process $u
    } -ArgumentList $url | Out-Null
    & $PythonExe -m uvicorn app.main:app --host 127.0.0.1 --port $Port
}
