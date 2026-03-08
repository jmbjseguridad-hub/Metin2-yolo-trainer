# metin2_yolo

App unificada en `tkinter` para flujo YOLO de Metin2 (captura, etiquetado, split, entrenamiento y visualización) desde una sola interfaz.

## Estructura mínima del repo

- `app/labeler.py` -> aplicación principal
- `scripts/split_dataset.py` -> split train/val
- `scripts/train_yolo.py` -> entrenamiento YOLO
- `classes.txt` -> etiquetas YOLO (una por línea)
- `requirements.txt` -> dependencias Python
- `01_install_deps.bat` -> crea `.venv` e instala dependencias
- `02_open_labeler.bat` -> abre la app
- `02_open_webui_preview.bat` -> abre preview frontend HTML (pywebview)

## Uso rápido (Windows)

1. Ejecuta `01_install_deps.bat`
2. Ejecuta `02_open_labeler.bat`
3. (Opcional) Ejecuta `02_open_webui_preview.bat` para probar la UI web conectada a backend Python

`01_install_deps.bat` fuerza instalación de `PyTorch CUDA (cu128)`.
Además, durante la instalación se predescarga `yolo26n.pt` para auto-etiquetado.
`02_open_labeler.bat` abre la app sin consola. Si hay error de arranque, revisa `logs/labeler_startup.log`.
`02_open_webui_preview.bat` abre la vista web experimental sin tocar la app principal.

## Notas

- La app crea automáticamente carpetas de trabajo (`data/`, `runs/`) al iniciar.
- Guarda estado en `app_settings.json` (ignorado en Git).
- Si necesitas privilegios elevados para captura/click sobre el juego, ejecuta el `.bat` como administrador.
- Para que el instalador termine correctamente necesitas GPU NVIDIA compatible y driver actualizado.
