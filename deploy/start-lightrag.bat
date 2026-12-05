@echo off
rem ===========================================================
rem  Double-click this file to start LightRAG.
rem  It calls start-lightrag.ps1 with -ExecutionPolicy Bypass,
rem  so the Windows script policy will not block it.
rem ===========================================================
setlocal EnableExtensions
cd /d "%~dp0"
title LightRAG Knowledge Base

echo.
echo   LightRAG knowledge base launcher
echo   ---------------------------------------------
echo.

where powershell >nul 2>&1
if errorlevel 1 goto :no_ps

if not exist "start-lightrag.ps1" goto :no_ps1
if not exist "lightrag-models.env" goto :no_env

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-lightrag.ps1"
set "RC=%ERRORLEVEL%"
echo.
echo [launcher] exit code = %RC%
echo.
pause
exit /b %RC%

:no_ps
echo [ERROR] PowerShell not found on this system.
echo.
pause
exit /b 1

:no_ps1
echo [ERROR] start-lightrag.ps1 not found in:
echo         %CD%
echo.
pause
exit /b 1

:no_env
echo [ERROR] lightrag-models.env not found in:
echo         %CD%
echo.
pause
exit /b 1
