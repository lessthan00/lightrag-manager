#Requires -Version 5.1
<#
.SYNOPSIS
    LightRAG 启动器（PowerShell 版）

.DESCRIPTION
    1) 读取 lightrag-models.env 注入进程环境（优先级高于 .env）
    2) 确保本地 Ollama 在跑（bge-m3 向量服务）
    3) 启动 lightrag-server，并实时输出日志

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\start-lightrag.ps1

.EXAMPLE
    .\start-lightrag.ps1 -Check          # 只跑模型自检，不启动服务

.EXAMPLE
    .\start-lightrag.ps1 -HostAddress 127.0.0.1   # 只允许本机访问
#>
param(
    [string]$EnvFile     = "lightrag-models.env",
    [string]$HostAddress = "0.0.0.0",
    [int]   $Port        = 9621,
    [switch]$Check,
    [switch]$NoOllamaCheck
)

$ErrorActionPreference = 'Stop'

# ---------- 定位到脚本所在目录 ----------
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not $Root) { $Root = $PWD.Path }
Set-Location $Root

# ---------- 控制台 UTF-8 ----------
try { cmd /c chcp 65001 > $null 2>&1 } catch {}
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $OutputEncoding = [System.Text.Encoding]::UTF8
} catch {}

function Write-Step([string]$Text) { Write-Host "[LightRAG] $Text" }
function Write-Err ([string]$Text) { Write-Host "[ERROR]   $Text" -ForegroundColor Red }
function Write-Warn([string]$Text) { Write-Host "[WARN]    $Text" -ForegroundColor Yellow }
function Write-Ok  ([string]$Text) { Write-Host "[LightRAG] $Text" -ForegroundColor Green }

# ---------- 读取配置文件 ----------
$EnvPath = Join-Path $Root $EnvFile
if (-not (Test-Path $EnvPath)) {
    Write-Err "找不到配置文件：$EnvPath"
    Write-Host "        这个脚本必须和 $EnvFile 放在同一个目录"
    exit 1
}

$Loaded = 0
Get-Content -LiteralPath $EnvPath -Encoding UTF8 | ForEach-Object {
    $line = $_.Trim()
    if ($line -eq '' -or $line.StartsWith('#')) { return }
    $idx = $line.IndexOf('=')
    if ($idx -lt 1) { return }
    $key = $line.Substring(0, $idx).Trim()
    $val = $line.Substring($idx + 1).Trim().Trim('"').Trim("'")
    [Environment]::SetEnvironmentVariable($key, $val, 'Process')
    $script:Loaded++
}

$env:PYTHONUTF8       = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:OLLAMA_KEEP_ALIVE = '-1'

Write-Host ""
Write-Step "配置文件   = $EnvFile（载入 $Loaded 项）"
Write-Step "LLM        = $env:LLM_MODEL @ $env:LLM_BINDING_HOST"
Write-Step "Embedding  = $env:EMBEDDING_MODEL  dim=$env:EMBEDDING_DIM  @ $env:EMBEDDING_BINDING_HOST"
Write-Step "Rerank     = $env:RERANK_BINDING"
Write-Step "语言       = $env:SUMMARY_LANGUAGE"
Write-Host ""

# ---------- 自检模式 ----------
if ($Check) {
    Write-Step "运行模型自检 ..."
    Write-Host ""
    & python (Join-Path $Root "lightrag_model_check.py")
    exit $LASTEXITCODE
}

# ---------- 端口占用检查 ----------
$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) {
    $procId = ($busy | Select-Object -First 1).OwningProcess
    $pname  = (Get-Process -Id $procId -ErrorAction SilentlyContinue).ProcessName
    $webui  = "http://127.0.0.1:$Port/webui/"

    # 先确认是不是真的 LightRAG 在跑
    $isLightrag = $false
    try {
        $h = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 4
        if ($h.status -eq 'healthy') { $isLightrag = $true }
    } catch { }

    if ($isLightrag) {
        Write-Ok "服务已经在运行（PID $procId），无需重复启动"
        Write-Host "         WebUI  ->  $webui" -ForegroundColor Cyan
        Write-Host "         正在打开浏览器 ..."
        try { Start-Process $webui } catch { }
        Start-Sleep -Seconds 2
        exit 0
    }

    Write-Warn "端口 $Port 被其它程序占用（PID $procId / $pname），但它不是 LightRAG"
    Write-Host "        先结束它再启动：Stop-Process -Id $procId -Force"
    Write-Host ""
    Read-Host "按回车关闭窗口" | Out-Null
    exit 1
}

# ---------- 确保 Ollama ----------
if (-not $NoOllamaCheck -and "$env:EMBEDDING_BINDING" -eq 'ollama') {
    $ollamaUp = $false
    try {
        $r = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -TimeoutSec 3
        if ($r.version) { $ollamaUp = $true; Write-Ok "Ollama     = ready  http://127.0.0.1:11434 (v$($r.version))" }
    } catch { }

    if (-not $ollamaUp) {
        $exe = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'
        if (-not (Test-Path $exe)) {
            Write-Err "Ollama 未安装：$exe"
            Write-Host "        请安装 Ollama，或把 EMBEDDING_BINDING 改成云端方案"
            exit 1
        }
        Write-Step "Ollama 未运行，正在启动 ..."
        Start-Process -FilePath $exe -ArgumentList 'serve' -WindowStyle Hidden
        for ($i = 0; $i -lt 20; $i++) {
            Start-Sleep -Milliseconds 500
            try {
                $r = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/version' -TimeoutSec 2
                if ($r.version) { $ollamaUp = $true; break }
            } catch { }
        }
        if (-not $ollamaUp) {
            Write-Err "Ollama 启动后 10 秒内没有响应 11434 端口"
            exit 1
        }
        Write-Ok "Ollama     = started  http://127.0.0.1:11434"
    }

    # 确认 bge-m3 模型存在
    try {
        $tags = Invoke-RestMethod -Uri 'http://127.0.0.1:11434/api/tags' -TimeoutSec 5
        $names = @($tags.models | ForEach-Object { $_.name })
        $hit = $names | Where-Object { $_ -like "$($env:EMBEDDING_MODEL)*" }
        if (-not $hit) {
            Write-Err "Ollama 里没有模型 '$($env:EMBEDDING_MODEL)'"
            Write-Host "        现有模型：$($names -join ', ')"
            Write-Host "        重新导入：cd ollama-models; ollama create bge-m3 -f Modelfile"
            exit 1
        }
    } catch {
        Write-Warn "无法读取 Ollama 模型列表，跳过检查"
    }
}

# ---------- 启动服务 ----------
$cmd = Get-Command lightrag-server -ErrorAction SilentlyContinue
if (-not $cmd) {
    Write-Err "命令 lightrag-server 不在 PATH 里"
    Write-Host "        预期位置：$env:USERPROFILE\.local\bin\lightrag-server.exe"
    exit 1
}

Write-Host ""
Write-Ok   "启动服务：http://$HostAddress`:$Port"
Write-Host "         WebUI  ->  http://127.0.0.1:$Port/webui/" -ForegroundColor Cyan
Write-Host ""

& $cmd.Source --host $HostAddress --port $Port --log-level INFO
$rc = $LASTEXITCODE

Write-Host ""
Write-Step "服务已退出，exit code = $rc"
Write-Host ""
Read-Host "按回车关闭窗口" | Out-Null
exit $rc
