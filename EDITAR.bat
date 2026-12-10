@echo off
chcp 65001 >nul
title Editor PRO - Lavin Editorial
echo ============================================================
echo   EDITOR PRO - Processando videos da pasta "Video bruto"
echo ============================================================
echo.

set "PYTHON_EXE=C:\Users\davir\EditorPRO_Engine\venv\Scripts\python.exe"
set "PIPELINE=%~dp0editor\pipeline.py"

if not exist "%PYTHON_EXE%" (
    echo [ERRO] Ambiente Python nao encontrado em %PYTHON_EXE%
    pause
    exit /b 1
)

"%PYTHON_EXE%" -u "%PIPELINE%" %*

echo.
echo ============================================================
echo   PRONTO! Confira seus videos na pasta "Video pronto"
echo ============================================================
pause
