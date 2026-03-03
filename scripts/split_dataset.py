import argparse
import random
import shutil
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Divide dataset raw en train/val para YOLO")
    parser.add_argument("--root", default=".", help="Raíz del proyecto metin2_yolo")
    parser.add_argument("--val-ratio", type=float, default=0.2, help="Porcentaje para validación")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--copy", action="store_true", help="(Compat) Copiar en vez de mover")
    parser.add_argument("--move", action="store_true", help="Mover en vez de copiar (esto vacía raw)")
    return parser.parse_args()


def clear_folder(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for item in folder.glob("*"):
        if item.name == ".gitkeep":
            continue
        if item.is_file():
            item.unlink(missing_ok=True)


def main() -> None:
    args = parse_args()
    root = Path(args.root).resolve()

    images_raw = root / "data" / "images" / "raw"
    labels_raw = root / "data" / "labels" / "raw"

    images_train = root / "data" / "images" / "train"
    images_val = root / "data" / "images" / "val"
    labels_train = root / "data" / "labels" / "train"
    labels_val = root / "data" / "labels" / "val"

    for folder in [images_raw, labels_raw, images_train, images_val, labels_train, labels_val]:
        folder.mkdir(parents=True, exist_ok=True)

    image_exts = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
    images = [p for p in sorted(images_raw.iterdir()) if p.suffix.lower() in image_exts]

    if not images:
        raise ValueError(f"No hay imágenes en {images_raw}")

    dataset: list[tuple[Path, Path]] = []
    missing_labels = 0
    for img_path in images:
        lbl_path = labels_raw / f"{img_path.stem}.txt"
        if lbl_path.exists():
            dataset.append((img_path, lbl_path))
        else:
            missing_labels += 1

    if not dataset:
        raise ValueError("No hay pares imagen+label en raw. Etiqueta primero.")

    random.seed(args.seed)
    random.shuffle(dataset)

    val_count = max(1, int(round(len(dataset) * max(0.05, min(0.5, args.val_ratio)))))
    val_set = dataset[:val_count]
    train_set = dataset[val_count:]

    if not train_set:
        train_set, val_set = dataset[:-1], dataset[-1:]

    clear_folder(images_train)
    clear_folder(images_val)
    clear_folder(labels_train)
    clear_folder(labels_val)

    op = shutil.move if args.move else shutil.copy2

    for img, lbl in train_set:
        op(str(img), str(images_train / img.name))
        op(str(lbl), str(labels_train / lbl.name))

    for img, lbl in val_set:
        op(str(img), str(images_val / img.name))
        op(str(lbl), str(labels_val / lbl.name))

    print(f"Train: {len(train_set)} | Val: {len(val_set)} | Missing labels: {missing_labels}")
    print("Listo. Ya puedes entrenar YOLO.")


if __name__ == "__main__":
    main()
