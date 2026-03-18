import argparse
import os
from pathlib import Path

import torch
import yaml
from ultralytics import YOLO


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Entrena YOLO para vetas minerales")
    default_workers = 0 if os.name == "nt" else 8
    parser.add_argument("--root", default=".", help="Raíz del proyecto")
    parser.add_argument("--model", default="yolo11m.pt", help="Modelo base YOLO")
    parser.add_argument("--epochs", type=int, default=80)
    parser.add_argument("--imgsz", type=int, default=960)
    parser.add_argument("--batch", type=int, default=32)
    parser.add_argument("--workers", type=int, default=default_workers, help="Workers dataloader (Windows recomendado: 0)")
    parser.add_argument("--device", default="auto", help="auto|0|1|cpu (auto elige la GPU CUDA con más VRAM)")
    parser.add_argument("--project", default="runs")
    parser.add_argument("--name", default="metin2_veta_mineral")
    parser.add_argument("--cls", type=float, default=1.5, help="Peso del loss de clasificacion (default YOLO: 0.5, subimos para mejor distincion)")
    parser.add_argument("--close-mosaic", type=int, default=20, help="Desactivar mosaic en las ultimas N epochs (ayuda clasificacion)")
    parser.add_argument("--cos-lr", action="store_true", default=True, help="Cosine learning rate schedule")
    parser.add_argument("--label-smoothing", type=float, default=0.1, help="Label smoothing para reducir sobreconfianza")
    parser.add_argument("--mixup", type=float, default=0.15, help="Probabilidad de mixup augmentation")
    parser.add_argument("--copy-paste", type=float, default=0.1, help="Probabilidad de copy-paste augmentation")
    parser.add_argument("--dropout", type=float, default=0.1, help="Dropout para evitar overfitting con pocos datos")
    return parser.parse_args()


def choose_best_cuda_device() -> str | None:
    if not torch.cuda.is_available():
        return None
    count = int(torch.cuda.device_count())
    if count <= 0:
        return None

    best_idx = 0
    best_mem = -1
    for idx in range(count):
        try:
            props = torch.cuda.get_device_properties(idx)
            total_mem = int(getattr(props, "total_memory", 0))
        except Exception:
            total_mem = 0
        if total_mem > best_mem:
            best_mem = total_mem
            best_idx = idx
    return str(best_idx)


def main() -> None:
    args = parse_args()
    root = Path(args.root).resolve()

    classes_file = root / "classes.txt"
    if not classes_file.exists():
        raise FileNotFoundError(f"No existe {classes_file}")

    classes = [line.strip() for line in classes_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not classes:
        raise ValueError("classes.txt está vacío")

    train_images = root / "data" / "images" / "train"
    val_images = root / "data" / "images" / "val"

    if not train_images.exists() or not any(train_images.glob("*")):
        raise ValueError("No hay datos en data/images/train. Usa Split desde la pestaña Etiquetado.")
    if not val_images.exists() or not any(val_images.glob("*")):
        raise ValueError("No hay datos en data/images/val. Usa Split desde la pestaña Etiquetado.")

    yaml_path = root / "data.yaml"
    yaml_data = {
        "path": str(root).replace("\\", "/"),
        "train": "data/images/train",
        "val": "data/images/val",
        "names": {idx: name for idx, name in enumerate(classes)},
    }
    yaml_path.write_text(yaml.safe_dump(yaml_data, sort_keys=False, allow_unicode=True), encoding="utf-8")

    cuda_available = torch.cuda.is_available()
    cuda_count = int(torch.cuda.device_count()) if cuda_available else 0
    if cuda_available:
        print("CUDA devices detectados:")
        for idx in range(cuda_count):
            try:
                props = torch.cuda.get_device_properties(idx)
                gb = float(props.total_memory) / (1024**3)
                print(f"  cuda:{idx} -> {props.name} | VRAM: {gb:.2f} GB")
            except Exception:
                print(f"  cuda:{idx} -> (sin info)")

    device_arg = str(args.device).strip().lower()
    if device_arg in {"", "auto"}:
        best = choose_best_cuda_device()
        device = best if best is not None else "cpu"
    elif device_arg != "cpu" and (not cuda_available):
        print(f"Aviso: CUDA no disponible, se fuerza CPU (device solicitado: {args.device}).")
        device = "cpu"
    elif device_arg.isdigit() and cuda_available and int(device_arg) >= cuda_count:
        best = choose_best_cuda_device()
        print(f"Aviso: device {device_arg} fuera de rango (0..{max(0, cuda_count - 1)}), usando {best}.")
        device = best if best is not None else "cpu"
    else:
        device = args.device

    print(f"Device seleccionado para entrenamiento: {device}")
    print(f"torch.cuda.is_available(): {torch.cuda.is_available()}")
    print(f"workers dataloader: {args.workers}")

    def _run_train(device_value: str):
        model.train(
            data=str(yaml_path),
            epochs=args.epochs,
            imgsz=args.imgsz,
            batch=args.batch,
            workers=max(0, int(args.workers)),
            device=device_value,
            project=str(root / args.project),
            name=args.name,
            pretrained=True,
            cls=args.cls,
            close_mosaic=args.close_mosaic,
            cos_lr=args.cos_lr,
            label_smoothing=args.label_smoothing,
            mixup=args.mixup,
            copy_paste=args.copy_paste,
            dropout=args.dropout,
        )

    model = YOLO(args.model)
    try:
        _run_train(device)
    except (ValueError, RuntimeError) as exc:
        msg = str(exc)
        cuda_runtime_error = (
            "Invalid CUDA" in msg
            or "no kernel image is available" in msg
            or "CUDA error" in msg
            or "CUDA driver" in msg
            or "no CUDA GPUs are available" in msg
        )
        if cuda_runtime_error and str(device).lower() != "cpu":
            print("CUDA inválido para este entorno, reintentando en CPU...")
            _run_train("cpu")
        else:
            raise

    print("Entrenamiento completado.")
    print("Pesos finales en runs/<name>/weights/")


if __name__ == "__main__":
    main()
