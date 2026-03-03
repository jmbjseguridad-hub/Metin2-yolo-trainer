@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Ejecuta primero 01_install_deps.bat
  pause
  exit /b 1
)

if not exist "logs" mkdir "logs"
set "LOG_FILE=logs\labeler_startup.log"

start "" /B ".venv\Scripts\pythonw.exe" -X utf8 app\labeler.py 1>>"%LOG_FILE%" 2>>&1
if errorlevel 1 (
  echo No se pudo iniciar la app.
  echo Revisa: %LOG_FILE%
  pause
  exit /b 1
)
