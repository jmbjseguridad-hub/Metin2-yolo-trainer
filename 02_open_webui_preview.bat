@echo off
setlocal

:: ── Solicitar permisos de administrador ──
net session >nul 2>&1
if %errorlevel% neq 0 (
  powershell -Command "Start-Process '%~f0' -Verb RunAs"
  exit /b
)

cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Ejecuta primero 01_install_deps.bat
  pause
  exit /b 1
)

if not exist "logs" mkdir "logs"
set "LOG_FILE=logs\webui_startup.log"

start "" /B ".venv\Scripts\pythonw.exe" -X utf8 app\webview_app.py 1>>"%LOG_FILE%" 2>>&1
if errorlevel 1 (
  echo No se pudo iniciar Web UI preview.
  echo Revisa: %LOG_FILE%
  pause
  exit /b 1
)
