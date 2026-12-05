@echo off
rem run the model self-check with UTF-8 output
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
chcp 65001 >nul 2>&1
python lightrag_model_check.py
echo.
pause
endlocal
