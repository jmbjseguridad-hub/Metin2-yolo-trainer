@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if errorlevel 1 (
  echo Python no esta instalado o no esta en PATH.
  echo Instala Python 3.10+ y vuelve a ejecutar este script.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  py -3 -m venv .venv
)

call .venv\Scripts\activate.bat
python -m pip install --upgrade pip setuptools wheel
if errorlevel 1 (
  echo Error actualizando pip/setuptools/wheel.
  pause
  exit /b 1
)

set "TORCH_CUDA_OK="

echo.
echo Intentando PyTorch CUDA cu128...
python -m pip uninstall -y torch torchvision torchaudio >nul 2>nul
pip install --index-url https://download.pytorch.org/whl/cu128 torch torchvision torchaudio
if not errorlevel 1 (
  call :check_cuda_runtime
  if not errorlevel 1 (
    set "TORCH_CUDA_OK=cu128"
  )
)

if not defined TORCH_CUDA_OK (
  echo.
  echo cu128 no es compatible con esta GPU/driver. Probando cu124...
  python -m pip uninstall -y torch torchvision torchaudio >nul 2>nul
  pip install --index-url https://download.pytorch.org/whl/cu124 torch torchvision torchaudio
  if not errorlevel 1 (
    call :check_cuda_runtime
    if not errorlevel 1 (
      set "TORCH_CUDA_OK=cu124"
    )
  )
)

if not defined TORCH_CUDA_OK (
  echo.
  echo No se encontro una build CUDA compatible automaticamente (cu128/cu124).
  echo Revisa driver NVIDIA y compatibilidad de GPU. Se detiene la instalacion.
  pause
  exit /b 1
)

echo CUDA seleccionada automaticamente: %TORCH_CUDA_OK%

echo.
echo Instalando resto de dependencias...
pip install -r requirements.txt
if errorlevel 1 (
  echo Error instalando requirements.txt
  pause
  exit /b 1
)

echo.
echo Verificando que CUDA este disponible en PyTorch...
python -c "import sys, torch; print('torch', torch.__version__, '| cuda', torch.version.cuda, '| available', torch.cuda.is_available()); sys.exit(0 if torch.cuda.is_available() else 1)"
if errorlevel 1 (
  echo.
  echo PyTorch se instalo pero CUDA no esta disponible en este equipo.
  echo Necesitas GPU NVIDIA compatible + driver correcto.
  pause
  exit /b 1
)

echo.
echo Descargando modelo base yolo26n.pt (cache Ultralytics)...
python -c "from ultralytics import YOLO; YOLO('yolo26n.pt'); print('yolo26n.pt listo')"
if errorlevel 1 (
  echo Error descargando yolo26n.pt
  pause
  exit /b 1
)

echo.
echo Instalacion completada (CUDA OK + yolo26n listo).
pause
exit /b 0

:check_cuda_runtime
set "CHECK_FILE=%TEMP%\torch_cuda_check_%RANDOM%%RANDOM%.py"
(
  echo import sys
  echo import torch
  echo print('torch', torch.__version__, '^| cuda', torch.version.cuda, '^| available', torch.cuda.is_available())
  echo ok = False
  echo if torch.cuda.is_available():
  echo     try:
  echo         x = torch.randn((64, 64), device='cuda')
  echo         y = (x ^@ x).sum().item()
  echo         torch.cuda.synchronize()
  echo         print('CUDA test OK:', y)
  echo         ok = True
  echo     except Exception as e:
  echo         print('CUDA runtime test FAILED:', e)
  echo sys.exit(0 if ok else 1)
) > "%CHECK_FILE%"

python "%CHECK_FILE%"
set "CUDA_CHECK_RC=%ERRORLEVEL%"
del "%CHECK_FILE%" >nul 2>nul
exit /b %CUDA_CHECK_RC%
