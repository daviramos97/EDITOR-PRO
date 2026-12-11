@echo off
chcp 65001 >nul
title Editor PRO - Interface Local

set "PYTHON_EXE=C:\Users\davir\EditorPRO_Engine\venv\Scripts\python.exe"
set "SERVER=%~dp0editor\app\server.py"

if not exist "%PYTHON_EXE%" (
    echo [ERRO] Ambiente Python nao encontrado em %PYTHON_EXE%
    pause
    exit /b 1
)

powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 1 http://127.0.0.1:8765/status; exit 0 } catch { exit 1 }"
if %errorlevel%==0 (
    start "" "http://127.0.0.1:8765"
    exit /b 0
)

start "Editor PRO Server" /MIN "%PYTHON_EXE%" -u "%SERVER%"
exit /b 0
