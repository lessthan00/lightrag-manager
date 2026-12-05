# 构建 LightRAG 知识库管家
#
#   .\build.ps1            打包单文件 exe
#   .\build.ps1 -Test      先跑无界面自检再打包
#   .\build.ps1 -Clean     删除 .venv / build / dist 后重来
#
# 依赖：uv（https://docs.astral.sh/uv/）。不依赖系统 Python。

param(
    [switch]$Test,
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if ($Clean) {
    Write-Host "[build] 清理 .venv / build / dist" -ForegroundColor Yellow
    Remove-Item -Recurse -Force .venv, build, dist -ErrorAction SilentlyContinue
}

if (-not (Test-Path .venv)) {
    Write-Host "[build] 创建 3.12 虚拟环境" -ForegroundColor Cyan
    uv venv --python 3.12
}
$py = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'

Write-Host "[build] 安装 PyInstaller" -ForegroundColor Cyan
uv pip install --python $py pyinstaller --index-url https://pypi.tuna.tsinghua.edu.cn/simple --quiet

if ($Test) {
    Write-Host "[build] 自检" -ForegroundColor Cyan
    & $py lightrag_manager.py --selftest
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[build] 自检未通过，中止" -ForegroundColor Red
        exit 1
    }
}

Write-Host "[build] 打包 exe" -ForegroundColor Cyan
& (Join-Path $PSScriptRoot '.venv\Scripts\pyinstaller.exe') `
    --noconfirm --clean --onefile --windowed `
    --name "LightRAG-Manager" --icon app.ico lightrag_manager.py

$exe = Join-Path $PSScriptRoot 'dist\LightRAG-Manager.exe'
if (-not (Test-Path $exe)) {
    Write-Host "[build] 打包失败" -ForegroundColor Red
    exit 1
}
$mb = [math]::Round((Get-Item $exe).Length / 1MB, 2)
Write-Host "[build] 完成：$exe （${mb} MB）" -ForegroundColor Green
