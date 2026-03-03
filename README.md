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

## Uso rápido (Windows)

1. Ejecuta `01_install_deps.bat`
2. Ejecuta `02_open_labeler.bat`

## Notas

- La app crea automáticamente carpetas de trabajo (`data/`, `runs/`) al iniciar.
- Guarda estado en `app_settings.json` (ignorado en Git).
- Si necesitas privilegios elevados para captura/click sobre el juego, ejecuta el `.bat` como administrador.
