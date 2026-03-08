import os
import re
import shutil
import subprocess
import sys
import threading
import time
import ctypes
import base64
import io
from datetime import datetime
from pathlib import Path

import mss
import psutil
import webview
from PIL import Image


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
CREATE_NO_WINDOW = 0x08000000
GAME_PROCESS_KEYWORDS = (
    "metin",
    "projekt",
    "hard",
    "game",
    "client",
    "launcher",
    "steam",
    "epic",
)

VK_ALT = 0x12
VK_LALT = 0xA4
VK_RALT = 0xA5
VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_SPACE = 0x20


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class WebBridge:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.capture_thread = None
        self.capture_stop_event = threading.Event()
        self.capture_running = False
        self.capture_saved = 0
        self.capture_status = "Idle"
        self.capture_idx = 0
        self.capture_log_lock = threading.Lock()
        self.capture_log_seq = 0
        self.capture_logs = []
        self.cpu_temp_cache_c = None
        self.cpu_temp_cache_ts = 0.0
        self.cpu_temp_last_source = "none"
        self.classes_file = self.project_root / "classes.txt"

        self.train_proc = None
        self.train_running = False
        self.train_status = "Idle"
        self.train_progress_pct = 0.0
        self.train_eta_text = "--:--"
        self.train_started_at = None
        self.train_total_epochs = 0
        self.train_log_lock = threading.Lock()
        self.train_log_seq = 0
        self.train_logs = []

        self.predict_model_cache = None
        self.predict_model_path = ""

        self.viz_thread = None
        self.viz_stop_event = threading.Event()
        self.viz_running = False
        self.viz_status = "Idle"
        self.viz_frame_lock = threading.Lock()
        self.viz_frame_seq = 0
        self.viz_frame_data_url = ""
        self.viz_frame_meta = {
            "detections": 0,
            "fps": 0.0,
            "target_fps": 0.0,
            "pid": 0,
            "process": "",
            "time": "--:--:--",
        }
        self.viz_cfg_lock = threading.Lock()
        self.viz_conf_target = 0.30
        self.viz_fps_target = 8.0

    def ping(self):
        return {"ok": True, "time": datetime.now().strftime("%H:%M:%S")}

    def get_snapshot(self):
        gpu = self._read_gpu_stats()
        cpu_pct = float(self._read_cpu_percent())
        ram = psutil.virtual_memory()
        cpu_temp = self._extract_cpu_temp_c()

        data_images = self.project_root / "data" / "images"
        data_labels = self.project_root / "data" / "labels"

        snapshot = {
            "time": datetime.now().strftime("%H:%M:%S"),
            "cpu_percent": round(cpu_pct, 1),
            "ram_percent": round(float(ram.percent), 1),
            "cpu_temp_c": None if cpu_temp is None else round(float(cpu_temp), 1),
            "cpu_temp_source": self.cpu_temp_last_source,
            "gpu": gpu,
            "counts": {
                "images_raw": self._count_images(data_images / "raw"),
                "images_train": self._count_images(data_images / "train"),
                "images_val": self._count_images(data_images / "val"),
                "labels_raw": self._count_labels(data_labels / "raw"),
                "labels_train": self._count_labels(data_labels / "train"),
                "labels_val": self._count_labels(data_labels / "val"),
            },
            "runs": self._list_runs(),
        }
        return snapshot

    def _read_cpu_percent(self) -> float:
        try:
            # interval>0 gives a real sample; interval=None often returns 0.0 on first calls.
            value = float(psutil.cpu_percent(interval=0.15))
            if value < 0:
                value = 0.0
            if value > 100:
                value = 100.0
            if value > 0.0:
                return value
        except Exception:
            pass

        # Fallback path for systems where cpu_percent can be unreliable.
        try:
            t = psutil.cpu_times_percent(interval=0.10)
            idle = float(getattr(t, "idle", 0.0))
            value = max(0.0, min(100.0, 100.0 - idle))
            return value
        except Exception:
            return 0.0

    def open_folder(self, key: str):
        key = str(key or "").strip().lower()
        mapping = {
            "images_raw": self.project_root / "data" / "images" / "raw",
            "images_train": self.project_root / "data" / "images" / "train",
            "images_val": self.project_root / "data" / "images" / "val",
            "runs": self.project_root / "runs",
            "project": self.project_root,
        }
        target = mapping.get(key)
        if target is None:
            return {"ok": False, "error": f"Unknown folder key: {key}"}

        try:
            target.mkdir(parents=True, exist_ok=True)
            if os.name == "nt":
                os.startfile(str(target))
            else:
                subprocess.Popen(["xdg-open", str(target)])
            return {"ok": True, "path": str(target)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_tk_labeler(self):
        pyw = self.project_root / ".venv" / "Scripts" / "pythonw.exe"
        py = self.project_root / ".venv" / "Scripts" / "python.exe"
        if pyw.exists():
            exe = str(pyw)
        elif py.exists():
            exe = str(py)
        else:
            exe = sys.executable

        cmd = [exe, "-X", "utf8", str(self.project_root / "app" / "labeler.py")]
        kwargs = {"cwd": str(self.project_root)}
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW

        try:
            subprocess.Popen(cmd, **kwargs)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def delete_run(self, run_name: str):
        name = str(run_name or "").strip()
        if not name:
            return {"ok": False, "error": "Nombre de run invalido."}
        if any(ch in name for ch in ("/", "\\", ":")):
            return {"ok": False, "error": "Nombre de run no permitido."}

        runs_dir = (self.project_root / "runs").resolve()
        target = (runs_dir / name).resolve()
        try:
            if target.parent != runs_dir:
                return {"ok": False, "error": "Ruta de run invalida."}
            if not target.exists() or not target.is_dir():
                return {"ok": False, "error": "La run no existe."}
            shutil.rmtree(target)
            return {"ok": True, "name": name}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_classes(self):
        classes = self._read_classes()
        return {"ok": True, "classes": classes}

    def save_classes(self, classes_text: str):
        try:
            raw = str(classes_text or "")
            classes = [x.strip() for x in raw.splitlines() if x.strip()]
            if not classes:
                return {"ok": False, "error": "Debes indicar al menos una clase."}
            self.classes_file.write_text("\n".join(classes) + "\n", encoding="utf-8")
            return {"ok": True, "classes": classes}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_labeling_overview(self):
        try:
            images_raw = self.project_root / "data" / "images" / "raw"
            labels_raw = self.project_root / "data" / "labels" / "raw"
            images_raw.mkdir(parents=True, exist_ok=True)
            labels_raw.mkdir(parents=True, exist_ok=True)

            rows = []
            for img in sorted(images_raw.iterdir(), key=lambda p: p.name.lower()):
                if not img.is_file() or img.suffix.lower() not in IMAGE_EXTS:
                    continue
                lbl = labels_raw / f"{img.stem}.txt"
                rows.append({
                    "image": img.name,
                    "labeled": lbl.exists(),
                })

            labeled = sum(1 for r in rows if r["labeled"])
            return {
                "ok": True,
                "total_images": len(rows),
                "labeled_images": labeled,
                "pending_images": max(0, len(rows) - labeled),
                "items": rows[:300],
                "classes": self._read_classes(),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_label_text(self, image_name: str):
        name = str(image_name or "").strip()
        if not name:
            return {"ok": False, "error": "Imagen invalida."}
        lbl_path = self.project_root / "data" / "labels" / "raw" / f"{Path(name).stem}.txt"
        try:
            if not lbl_path.exists():
                return {"ok": True, "text": ""}
            return {"ok": True, "text": lbl_path.read_text(encoding="utf-8")}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def save_label_text(self, image_name: str, text: str):
        name = str(image_name or "").strip()
        if not name:
            return {"ok": False, "error": "Imagen invalida."}
        lbl_path = self.project_root / "data" / "labels" / "raw" / f"{Path(name).stem}.txt"
        try:
            lbl_path.parent.mkdir(parents=True, exist_ok=True)
            content = str(text or "")
            if content.strip():
                lbl_path.write_text(content.rstrip() + "\n", encoding="utf-8")
            else:
                if lbl_path.exists():
                    lbl_path.unlink(missing_ok=True)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_label_canvas_payload(self, image_name: str):
        name = str(image_name or "").strip()
        if not name:
            return {"ok": False, "error": "Imagen invalida."}

        img_path = self.project_root / "data" / "images" / "raw" / name
        if not img_path.exists() or not img_path.is_file():
            return {"ok": False, "error": f"No existe imagen: {name}"}

        lbl_path = self.project_root / "data" / "labels" / "raw" / f"{Path(name).stem}.txt"
        try:
            data_url, width, height = self._image_to_data_url(img_path)
            label_text = lbl_path.read_text(encoding="utf-8") if lbl_path.exists() else ""
            boxes = self._parse_yolo_text(label_text)
            return {
                "ok": True,
                "image": name,
                "width": int(width),
                "height": int(height),
                "data_url": data_url,
                "boxes": boxes,
                "classes": self._read_classes(),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def save_label_boxes(self, image_name: str, boxes: list):
        name = str(image_name or "").strip()
        if not name:
            return {"ok": False, "error": "Imagen invalida."}

        lbl_path = self.project_root / "data" / "labels" / "raw" / f"{Path(name).stem}.txt"
        classes = self._read_classes()
        max_cls = max(0, len(classes) - 1)

        rows = []
        try:
            for item in (boxes or []):
                cls_id = int(item.get("class_id", 0))
                x = float(item.get("x", 0.5))
                y = float(item.get("y", 0.5))
                w = float(item.get("w", 0.1))
                h = float(item.get("h", 0.1))

                cls_id = max(0, min(max_cls, cls_id))
                w = max(0.0001, min(1.0, w))
                h = max(0.0001, min(1.0, h))
                x = max(0.0, min(1.0, x))
                y = max(0.0, min(1.0, y))

                rows.append((cls_id, x, y, w, h))
        except Exception as exc:
            return {"ok": False, "error": f"Boxes invalidas: {exc}"}

        try:
            lbl_path.parent.mkdir(parents=True, exist_ok=True)
            if not rows:
                if lbl_path.exists():
                    lbl_path.unlink(missing_ok=True)
                return {"ok": True, "text": ""}

            text = "\n".join(
                f"{c} {x:.6f} {y:.6f} {w:.6f} {h:.6f}" for c, x, y, w, h in rows
            ) + "\n"
            lbl_path.write_text(text, encoding="utf-8")
            return {"ok": True, "text": text}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_latest_capture_canvas_payload(self):
        images_raw = self.project_root / "data" / "images" / "raw"
        if not images_raw.exists():
            return {"ok": False, "error": "No hay carpeta raw."}

        try:
            files = [
                p
                for p in images_raw.iterdir()
                if p.is_file() and p.suffix.lower() in IMAGE_EXTS
            ]
            if not files:
                return {"ok": True, "empty": True}
            files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            latest = files[0].name
            payload = self.get_label_canvas_payload(latest)
            payload["latest"] = True
            return payload
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def start_live_visualization(self, config: dict):
        if self.viz_running:
            return {"ok": False, "error": "La visualizacion live ya esta activa."}

        cfg = config or {}
        try:
            pid = int(cfg.get("pid", 0))
            weights_raw = str(cfg.get("weights", "") or "").strip()
            conf = float(cfg.get("conf", 0.30))
            fps = float(cfg.get("fps", 8.0))
        except Exception as exc:
            return {"ok": False, "error": f"Parametros invalidos: {exc}"}

        if pid <= 0:
            return {"ok": False, "error": "Debes elegir un proceso valido."}
        if not weights_raw:
            return {"ok": False, "error": "Debes indicar modelo .pt."}

        weights = Path(weights_raw)
        if not weights.is_absolute():
            weights = (self.project_root / weights).resolve()
        if not weights.exists():
            return {"ok": False, "error": f"No existe modelo: {weights}"}

        conf = max(0.01, min(0.99, conf))
        fps = max(1.0, min(30.0, fps))

        with self.viz_cfg_lock:
            self.viz_conf_target = float(conf)
            self.viz_fps_target = float(fps)

        self.viz_stop_event.clear()
        self.viz_running = True
        self.viz_status = "Iniciando stream..."

        self.viz_thread = threading.Thread(
            target=self._viz_worker,
            args=(pid, weights, conf, fps),
            daemon=True,
        )
        self.viz_thread.start()
        return {"ok": True}

    def update_live_visualization(self, config: dict):
        cfg = config or {}
        try:
            conf_raw = cfg.get("conf", None)
            fps_raw = cfg.get("fps", None)
            with self.viz_cfg_lock:
                if conf_raw is not None:
                    self.viz_conf_target = float(max(0.01, min(0.99, float(conf_raw))))
                if fps_raw is not None:
                    self.viz_fps_target = float(max(1.0, min(30.0, float(fps_raw))))
                current_conf = float(self.viz_conf_target)
                current_fps = float(self.viz_fps_target)
            return {
                "ok": True,
                "running": bool(self.viz_running),
                "conf": round(current_conf, 3),
                "fps": round(current_fps, 2),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def stop_live_visualization(self):
        if not self.viz_running:
            return {"ok": True, "already_stopped": True}
        self.viz_stop_event.set()
        return {"ok": True}

    def poll_live_visualization(self, since_seq: int = 0):
        try:
            since = int(since_seq or 0)
        except Exception:
            since = 0

        with self.viz_frame_lock:
            seq = int(self.viz_frame_seq)
            meta = dict(self.viz_frame_meta)
            frame = self.viz_frame_data_url if seq > since else ""

        return {
            "ok": True,
            "running": bool(self.viz_running),
            "status": str(self.viz_status),
            "next_seq": seq,
            "has_frame": bool(seq > 0),
            "frame": frame,
            "meta": meta,
        }

    def get_latest_best_model(self):
        runs_dir = self.project_root / "runs"
        if not runs_dir.exists():
            return {"ok": False, "error": "No existe carpeta runs."}

        try:
            candidates = []
            for child in runs_dir.iterdir():
                if not child.is_dir():
                    continue
                best = child / "weights" / "best.pt"
                if not best.exists():
                    continue
                try:
                    mtime = float(best.stat().st_mtime)
                except Exception:
                    mtime = 0.0
                num_match = re.search(r"(\d+)$", str(child.name))
                suffix_num = int(num_match.group(1)) if num_match else -1
                candidates.append((suffix_num, mtime, best))

            if not candidates:
                return {"ok": False, "error": "No se encontro best.pt en runs."}

            # Prefer highest trailing run number (e.g. ...21 over ...11), fallback to mtime.
            candidates.sort(key=lambda t: (t[0], t[1]), reverse=True)
            return {"ok": True, "path": str(candidates[0][2])}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_split(self, mode: str = "copy"):
        move = str(mode or "copy").strip().lower() == "move"
        cmd = [self._python_for_jobs(), "-X", "utf8", "-u", "scripts/split_dataset.py", "--root", "."]
        if move:
            cmd.append("--move")

        kwargs = {
            "cwd": str(self.project_root),
            "capture_output": True,
            "text": True,
        }
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW

        try:
            proc = subprocess.run(cmd, **kwargs)
            output = ((proc.stdout or "") + (proc.stderr or "")).strip()
            if proc.returncode != 0:
                return {"ok": False, "error": output or f"split fallo ({proc.returncode})"}
            return {"ok": True, "output": output}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def start_training(self, config: dict):
        if self.train_running and self.train_proc is not None and self.train_proc.poll() is None:
            return {"ok": False, "error": "Ya hay un entrenamiento en ejecucion."}

        cfg = config or {}
        try:
            model = str(cfg.get("model", "yolo26n.pt") or "yolo26n.pt").strip()
            epochs = max(1, int(cfg.get("epochs", 80)))
            imgsz = max(64, int(cfg.get("imgsz", 1280)))
            batch = int(cfg.get("batch", 32))
            project = str(cfg.get("project", "runs") or "runs").strip()
            name = str(cfg.get("name", "metin2_veta_mineral") or "metin2_veta_mineral").strip()
            workers = int(cfg.get("workers", 0))
        except Exception as exc:
            return {"ok": False, "error": f"Parametros invalidos: {exc}"}

        ready, reason = self._ensure_train_dataset_ready()
        if not ready:
            return {"ok": False, "error": reason}

        cmd = [
            self._python_for_jobs(),
            "-X",
            "utf8",
            "-u",
            "scripts/train_yolo.py",
            "--root",
            ".",
            "--model",
            model,
            "--epochs",
            str(epochs),
            "--imgsz",
            str(imgsz),
            "--batch",
            str(batch),
            "--workers",
            str(max(0, workers)),
            "--project",
            project,
            "--name",
            name,
        ]

        kwargs = {
            "cwd": str(self.project_root),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW

        try:
            proc = subprocess.Popen(cmd, **kwargs)
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

        self.train_proc = proc
        self.train_running = True
        self.train_status = "Running"
        self.train_progress_pct = 0.0
        self.train_eta_text = "estimando..."
        self.train_started_at = time.time()
        self.train_total_epochs = int(epochs)
        with self.train_log_lock:
            self.train_log_seq = 0
            self.train_logs = []
        self._append_train_log("[TRAIN] Iniciando entrenamiento...\n")

        threading.Thread(target=self._train_output_worker, args=(proc,), daemon=True).start()
        return {"ok": True}

    def stop_training(self):
        proc = self.train_proc
        if proc is None or proc.poll() is not None:
            return {"ok": True, "already_stopped": True}
        try:
            proc.terminate()
            self.train_status = "Deteniendo..."
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def poll_training_log(self, since_seq: int = 0):
        try:
            since = int(since_seq or 0)
        except Exception:
            since = 0

        with self.train_log_lock:
            lines = [{"seq": seq, "line": line} for seq, line in self.train_logs if int(seq) > since]
            current_seq = int(self.train_log_seq)

        running = bool(self.train_running and self.train_proc is not None and self.train_proc.poll() is None)
        return {
            "ok": True,
            "running": running,
            "status": self.train_status,
            "progress": round(float(self.train_progress_pct), 1),
            "eta": self.train_eta_text,
            "next_seq": current_seq,
            "lines": lines,
        }

    def run_image_inference(self, config: dict):
        cfg = config or {}
        image_raw = str(cfg.get("image", "") or "").strip()
        model_raw = str(cfg.get("weights", "") or "").strip()
        try:
            conf = float(cfg.get("conf", 0.30))
        except Exception:
            conf = 0.30
        conf = max(0.01, min(0.99, conf))

        if not image_raw:
            return {"ok": False, "error": "Selecciona una imagen."}
        if not model_raw:
            return {"ok": False, "error": "Selecciona un modelo .pt."}

        img_path = Path(image_raw)
        if not img_path.is_absolute():
            img_path = (self.project_root / img_path).resolve()
        model_path = Path(model_raw)
        if not model_path.is_absolute():
            model_path = (self.project_root / model_path).resolve()

        if not img_path.exists():
            return {"ok": False, "error": f"No existe imagen: {img_path}"}
        if not model_path.exists():
            return {"ok": False, "error": f"No existe modelo: {model_path}"}

        try:
            from ultralytics import YOLO
            import numpy as np
            try:
                import torch
                use_half = bool(torch.cuda.is_available())
            except Exception:
                use_half = False

            if self.predict_model_cache is None or self.predict_model_path != str(model_path):
                self.predict_model_cache = YOLO(str(model_path))
                self.predict_model_path = str(model_path)

            results = self.predict_model_cache.predict(source=str(img_path), conf=conf, verbose=False)
            plotted = results[0].plot(labels=True, conf=True)
            plotted_pil = results[0].plot(labels=True, conf=True, pil=True)
            rgb = np.asarray(plotted_pil.convert("RGB"))

            out_dir = self.project_root / "runs" / "web_preview"
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"preview_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jpg"
            Image.fromarray(np.asarray(rgb)).save(out_path, format="JPEG", quality=92)

            return {
                "ok": True,
                "output": str(out_path),
                "detections": int(len(getattr(results[0], "boxes", []) or [])),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def _python_for_jobs(self) -> str:
        py = self.project_root / ".venv" / "Scripts" / "python.exe"
        return str(py) if py.exists() else sys.executable

    def _viz_worker(self, pid: int, weights: Path, conf: float, fps_target: float):
        hwnd = None
        frame_count = 0
        tick_t0 = time.time()
        current_fps = 0.0
        proc_name = ""

        try:
            from ultralytics import YOLO
            import numpy as np

            if self.predict_model_cache is None or self.predict_model_path != str(weights):
                self.predict_model_cache = YOLO(str(weights))
                self.predict_model_path = str(weights)

            proc_name = self._proc_name_by_pid(pid)
            self.viz_status = f"Live activo ({proc_name or pid})"

            with mss.mss() as sct:
                while not self.viz_stop_event.is_set():
                    loop_t0 = time.time()

                    with self.viz_cfg_lock:
                        conf_now = float(self.viz_conf_target)
                        fps_now = float(self.viz_fps_target)

                    target = None
                    if hwnd:
                        target = self._get_window_rect(hwnd)
                    if target is None:
                        hwnd = self._find_window_by_pid(pid)
                        if hwnd:
                            target = self._get_window_rect(hwnd)
                    if target is None:
                        monitors = sct.monitors
                        target = monitors[1] if len(monitors) > 1 else monitors[0]

                    shot = sct.grab(target)
                    frame_rgb = Image.frombytes("RGB", shot.size, shot.rgb)
                    frame_pil = frame_rgb

                    # Downscale very large captures for better real-time throughput.
                    w0, h0 = frame_pil.size
                    if max(h0, w0) > 1440:
                        scale = 1440.0 / float(max(h0, w0))
                        new_w = max(64, int(round(w0 * scale)))
                        new_h = max(64, int(round(h0 * scale)))
                        frame_pil = frame_pil.resize((new_w, new_h), Image.Resampling.BILINEAR)

                    # Keep inference resolution conservative for real-time throughput.
                    if max(frame_pil.size) > 768:
                        scale2 = 768.0 / float(max(frame_pil.size))
                        new_w2 = max(64, int(round(frame_pil.size[0] * scale2)))
                        new_h2 = max(64, int(round(frame_pil.size[1] * scale2)))
                        frame_pil = frame_pil.resize((new_w2, new_h2), Image.Resampling.BILINEAR)

                    results = self.predict_model_cache.predict(
                        source=frame_pil,
                        conf=conf_now,
                        verbose=False,
                        imgsz=640,
                        half=use_half,
                    )
                    plotted_pil = results[0].plot(labels=True, conf=True, pil=True)
                    rgb = np.asarray(plotted_pil.convert("RGB"))

                    data_url = self._rgb_array_to_data_url(np.asarray(rgb), max_side=860)
                    detections = int(len(getattr(results[0], "boxes", []) or []))

                    frame_count += 1
                    elapsed = max(0.001, time.time() - tick_t0)
                    if elapsed >= 0.9:
                        current_fps = float(frame_count / elapsed)
                        frame_count = 0
                        tick_t0 = time.time()

                    now_s = datetime.now().strftime("%H:%M:%S")
                    with self.viz_frame_lock:
                        self.viz_frame_seq += 1
                        self.viz_frame_data_url = data_url
                        self.viz_frame_meta = {
                            "detections": detections,
                            "fps": round(current_fps, 1),
                            "target_fps": round(fps_now, 1),
                            "pid": int(pid),
                            "process": str(proc_name or ""),
                            "time": now_s,
                        }

                    dt = time.time() - loop_t0
                    delay = max(0.0, (1.0 / max(1.0, fps_now)) - dt)
                    if delay > 0.0:
                        time.sleep(delay)
        except Exception as exc:
            self.viz_status = f"Live error: {exc}"
        finally:
            self.viz_running = False
            if not str(self.viz_status).lower().startswith("live error"):
                self.viz_status = "Live detenido"

    def _proc_name_by_pid(self, pid: int) -> str:
        try:
            proc = psutil.Process(int(pid))
            return str(proc.name() or "")
        except Exception:
            return ""

    def _rgb_array_to_data_url(self, rgb_array, max_side: int = 1280):
        img = Image.fromarray(rgb_array.astype("uint8"), mode="RGB")
        width, height = img.size
        longest = max(width, height)
        if longest > int(max_side):
            scale = float(max_side) / float(longest)
            new_w = max(1, int(round(width * scale)))
            new_h = max(1, int(round(height * scale)))
            img = img.resize((new_w, new_h), Image.Resampling.BILINEAR)

        buff = io.BytesIO()
        img.save(buff, format="JPEG", quality=82, optimize=True)
        encoded = base64.b64encode(buff.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{encoded}"

    def _read_classes(self):
        try:
            if not self.classes_file.exists():
                self.classes_file.write_text("veta_mineral\n", encoding="utf-8")
            classes = [x.strip() for x in self.classes_file.read_text(encoding="utf-8").splitlines() if x.strip()]
            return classes or ["veta_mineral"]
        except Exception:
            return ["veta_mineral"]

    def _image_to_data_url(self, img_path: Path, max_side: int = 1600):
        with Image.open(img_path) as im:
            rgb = im.convert("RGB")
            width, height = rgb.size
            longest = max(width, height)
            if longest > int(max_side):
                scale = float(max_side) / float(longest)
                new_w = max(1, int(round(width * scale)))
                new_h = max(1, int(round(height * scale)))
                rgb = rgb.resize((new_w, new_h), Image.Resampling.BILINEAR)
                width, height = rgb.size

            buff = io.BytesIO()
            rgb.save(buff, format="JPEG", quality=90, optimize=True)
            encoded = base64.b64encode(buff.getvalue()).decode("ascii")
            return f"data:image/jpeg;base64,{encoded}", width, height

    def _parse_yolo_text(self, text: str):
        rows = []
        for raw in str(text or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            parts = line.split()
            if len(parts) < 5:
                continue
            try:
                cls_id = int(float(parts[0]))
                x = float(parts[1])
                y = float(parts[2])
                w = float(parts[3])
                h = float(parts[4])
                if w <= 0.0 or h <= 0.0:
                    continue
                if x < 0.0 or y < 0.0 or x > 1.0 or y > 1.0:
                    continue
                if w > 1.0 or h > 1.0:
                    continue
                rows.append({
                    "class_id": cls_id,
                    "x": x,
                    "y": y,
                    "w": w,
                    "h": h,
                })
            except Exception:
                continue
        return rows

    def _append_train_log(self, line: str):
        with self.train_log_lock:
            self.train_log_seq += 1
            self.train_logs.append((int(self.train_log_seq), str(line)))
            if len(self.train_logs) > 1800:
                self.train_logs = self.train_logs[-1200:]

    def _ensure_train_dataset_ready(self):
        images_train = self.project_root / "data" / "images" / "train"
        images_val = self.project_root / "data" / "images" / "val"
        if self._count_images(images_train) > 0 and self._count_images(images_val) > 0:
            return True, ""

        images_raw = self.project_root / "data" / "images" / "raw"
        labels_raw = self.project_root / "data" / "labels" / "raw"
        if self._count_images(images_raw) <= 0 or self._count_labels(labels_raw) <= 0:
            return False, "No hay dataset listo. Etiqueta imagenes y genera train/val."

        self._append_train_log("[TRAIN] train/val vacio. Ejecutando split automatico...\n")
        split_res = self.run_split("copy")
        if not split_res.get("ok"):
            return False, str(split_res.get("error") or "split fallo")
        output = str(split_res.get("output") or "").strip()
        if output:
            self._append_train_log(output + ("\n" if not output.endswith("\n") else ""))

        if self._count_images(images_train) <= 0 or self._count_images(images_val) <= 0:
            return False, "Split no genero train/val valido."
        return True, ""

    def _train_output_worker(self, proc: subprocess.Popen):
        buf = ""
        try:
            stream = proc.stdout
            if stream is None:
                self._append_train_log("[TRAIN] Sin salida de proceso.\n")
            else:
                while True:
                    ch = stream.read(1)
                    if ch == "" and proc.poll() is not None:
                        break
                    if ch in {"\n", "\r"}:
                        line = buf.strip()
                        if line:
                            self._append_train_log(line + "\n")
                            self._parse_train_line(line)
                        buf = ""
                    elif ch:
                        buf += ch
                if buf.strip():
                    self._append_train_log(buf.strip() + "\n")
                    self._parse_train_line(buf.strip())
        except Exception as exc:
            self._append_train_log(f"[TRAIN] ERROR leyendo salida: {exc}\n")
        finally:
            code = proc.poll()
            if code is None:
                code = -1
            self.train_running = False
            if int(code) == 0:
                self.train_progress_pct = max(self.train_progress_pct, 100.0)
                self.train_status = "Entrenamiento completado"
                self.train_eta_text = "00:00"
            else:
                self.train_status = f"Entrenamiento detenido (code={code})"
            self._append_train_log(f"[TRAIN] Finalizado (code={code})\n")

    def _parse_train_line(self, line: str):
        matches = re.findall(r"\b(\d+)\s*/\s*(\d+)\b", line)
        if not matches:
            return
        try:
            expected = int(self.train_total_epochs) if self.train_total_epochs else None
            picked = None
            for cur_txt, total_txt in matches:
                cur = int(cur_txt)
                total = int(total_txt)
                if expected is not None and total == expected:
                    picked = (cur, total)
                    break
            if picked is None:
                return

            cur, total = picked
            if total <= 0 or cur < 0:
                return

            pct = max(0.0, min(100.0, (cur / total) * 100.0))
            self.train_progress_pct = pct
            if self.train_started_at is not None and pct > 0.1:
                elapsed = max(0.0, time.time() - float(self.train_started_at))
                remain = max(0.0, elapsed * (100.0 - pct) / pct)
                rem_s = int(round(remain))
                m = rem_s // 60
                s = rem_s % 60
                self.train_eta_text = f"{m:02d}:{s:02d}"
            if cur >= total:
                self.train_eta_text = "00:00"
        except Exception:
            return

    def list_game_processes(self):
        rows = []
        try:
            for proc in psutil.process_iter(attrs=["pid", "name"]):
                try:
                    pid = int(proc.info.get("pid") or 0)
                    name = str(proc.info.get("name") or "").strip()
                    if pid <= 0 or not name:
                        continue
                    low = name.lower()
                    score = 0
                    for idx, kw in enumerate(GAME_PROCESS_KEYWORDS):
                        if kw in low:
                            score = max(score, 100 - idx)
                    rows.append({"pid": pid, "name": name, "score": score})
                except Exception:
                    continue
            rows.sort(key=lambda r: (-int(r["score"]), str(r["name"]).lower(), int(r["pid"])))
            rows = rows[:120]
            return {"ok": True, "items": rows}
        except Exception as exc:
            return {"ok": False, "error": str(exc), "items": []}

    def get_capture_state(self):
        return {
            "running": bool(self.capture_running),
            "saved": int(self.capture_saved),
            "status": str(self.capture_status),
        }

    def poll_capture_log(self, since_seq: int = 0):
        try:
            since = int(since_seq or 0)
        except Exception:
            since = 0

        with self.capture_log_lock:
            lines = [
                {"seq": seq, "line": line}
                for seq, line in self.capture_logs
                if int(seq) > since
            ]
            current_seq = int(self.capture_log_seq)

        return {
            "ok": True,
            "running": bool(self.capture_running),
            "saved": int(self.capture_saved),
            "status": str(self.capture_status),
            "next_seq": current_seq,
            "lines": lines,
        }

    def start_capture(self, config: dict):
        if self.capture_running:
            return {"ok": False, "error": "La captura ya esta en ejecucion."}

        try:
            cfg = config or {}
            pid = int(cfg.get("pid", 0))
            width = int(cfg.get("width", 1280))
            height = int(cfg.get("height", 720))
            key_name = str(cfg.get("key", "Shift") or "Shift").strip().title()
            out_dir_raw = str(cfg.get("output_dir", "") or "").strip()
        except Exception as exc:
            return {"ok": False, "error": f"Parametros invalidos: {exc}"}

        if pid <= 0:
            return {"ok": False, "error": "Debes elegir un proceso valido."}
        if width <= 0 or height <= 0:
            return {"ok": False, "error": "Resolucion invalida."}
        if key_name not in {"Shift", "Alt", "Ctrl", "Space"}:
            key_name = "Shift"

        output_dir = Path(out_dir_raw) if out_dir_raw else (self.project_root / "data" / "images" / "raw")
        if not output_dir.is_absolute():
            output_dir = (self.project_root / output_dir).resolve()
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            return {"ok": False, "error": f"No se pudo crear carpeta salida: {exc}"}

        self.capture_stop_event.clear()
        self.capture_running = True
        self.capture_saved = 0
        self.capture_status = f"Capturando ({key_name})..."
        self._append_capture_log(f"\n[CAPTURE] PID={pid} | out={output_dir} | {width}x{height} | key={key_name}\n")

        self.capture_thread = threading.Thread(
            target=self._capture_worker,
            args=(pid, width, height, key_name, output_dir),
            daemon=True,
        )
        self.capture_thread.start()
        return {"ok": True}

    def stop_capture(self):
        if not self.capture_running:
            return {"ok": True, "already_stopped": True}
        self.capture_stop_event.set()
        return {"ok": True}

    def _append_capture_log(self, line: str):
        with self.capture_log_lock:
            self.capture_log_seq += 1
            self.capture_logs.append((int(self.capture_log_seq), str(line)))
            if len(self.capture_logs) > 700:
                self.capture_logs = self.capture_logs[-500:]

    def _capture_worker(self, pid: int, width: int, height: int, key_name: str, output_dir: Path):
        saved = 0
        key_was_down = False
        next_allowed_at = 0.0
        hwnd = None

        try:
            with mss.mss() as sct:
                hwnd = self._find_window_by_pid(pid)
                while not self.capture_stop_event.is_set():
                    target = None
                    if hwnd:
                        target = self._get_window_rect(hwnd)
                    if target is None:
                        hwnd = self._find_window_by_pid(pid)
                        if hwnd:
                            target = self._get_window_rect(hwnd)
                    if target is None:
                        monitors = sct.monitors
                        target = monitors[1] if len(monitors) > 1 else monitors[0]

                    now = time.time()
                    key_down = self._is_capture_key_down(key_name)
                    if key_down and (not key_was_down) and now >= next_allowed_at:
                        shot = sct.grab(target)
                        image = Image.frombytes("RGB", shot.size, shot.rgb)
                        image = image.resize((width, height), Image.Resampling.BILINEAR)
                        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                        out_path = output_dir / f"metin2_{ts}_{self.capture_idx:06d}.jpg"
                        image.save(out_path, format="JPEG", quality=92)
                        self.capture_idx += 1
                        saved += 1
                        self.capture_saved = int(saved)
                        next_allowed_at = now + 0.18
                        self._append_capture_log(f"[CAPTURE] +1 -> {out_path.name}\n")

                    key_was_down = key_down
                    time.sleep(0.01)
        except Exception as exc:
            self._append_capture_log(f"[CAPTURE] ERROR: {exc}\n")
        finally:
            self.capture_running = False
            self.capture_status = f"Captura detenida | imagenes: {saved}"

    def _find_window_by_pid(self, target_pid: int):
        if os.name != "nt":
            return None
        user32 = ctypes.windll.user32
        found_hwnd = ctypes.c_void_p(0)

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum_callback(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                pid = ctypes.c_ulong()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if int(pid.value) == int(target_pid):
                    found_hwnd.value = hwnd
                    return False
            except Exception:
                return True
            return True

        try:
            user32.EnumWindows(_enum_callback, 0)
            return int(found_hwnd.value) if int(found_hwnd.value or 0) else None
        except Exception:
            return None

    def _get_window_rect(self, hwnd: int):
        if os.name != "nt" or not hwnd:
            return None
        rect = RECT()
        try:
            ok = ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect))
            if not ok:
                return None
            width = int(rect.right - rect.left)
            height = int(rect.bottom - rect.top)
            if width <= 0 or height <= 0:
                return None
            return {
                "left": int(rect.left),
                "top": int(rect.top),
                "width": width,
                "height": height,
            }
        except Exception:
            return None

    def _is_capture_key_down(self, key_name: str):
        if os.name != "nt":
            return False
        try:
            user32 = ctypes.windll.user32
            if key_name == "Alt":
                keys = [VK_ALT, VK_LALT, VK_RALT]
            elif key_name == "Ctrl":
                keys = [VK_CONTROL, VK_LCONTROL, VK_RCONTROL]
            elif key_name == "Space":
                keys = [VK_SPACE]
            else:
                keys = [VK_SHIFT, VK_LSHIFT, VK_RSHIFT]
            return any(bool(user32.GetAsyncKeyState(vk) & 0x8000) for vk in keys)
        except Exception:
            return False

    def _count_images(self, folder: Path) -> int:
        try:
            if not folder.exists():
                return 0
            return sum(1 for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
        except Exception:
            return 0

    def _count_labels(self, folder: Path) -> int:
        try:
            if not folder.exists():
                return 0
            return sum(1 for p in folder.iterdir() if p.is_file() and p.suffix.lower() == ".txt")
        except Exception:
            return 0

    def _list_runs(self):
        runs_dir = self.project_root / "runs"
        rows = []
        try:
            if not runs_dir.exists():
                return rows
            for child in sorted(runs_dir.iterdir(), key=lambda p: p.name.lower()):
                if not child.is_dir():
                    continue
                weights = child / "weights"
                best_pt = weights / "best.pt"
                rows.append(
                    {
                        "name": child.name,
                        "has_best": best_pt.exists(),
                        "path": str(child),
                    }
                )
        except Exception:
            pass
        return rows

    def _extract_cpu_temp_c(self):
        now = time.time()
        if self.cpu_temp_cache_c is not None and (now - float(self.cpu_temp_cache_ts)) < 3.5:
            return float(self.cpu_temp_cache_c)

        temp = self._extract_cpu_temp_psutil()
        if temp is not None:
            self.cpu_temp_last_source = "psutil"
        if temp is None and os.name == "nt":
            temp = self._extract_cpu_temp_windows_fallback()
            if temp is not None:
                self.cpu_temp_last_source = "windows-fallback"

        if temp is not None and -5.0 <= float(temp) <= 130.0:
            self.cpu_temp_cache_c = float(temp)
            self.cpu_temp_cache_ts = now
            return float(temp)

        self.cpu_temp_last_source = "none"
        return None

    def _extract_cpu_temp_psutil(self):
        try:
            sensors = psutil.sensors_temperatures(fahrenheit=False)
        except Exception:
            return None
        if not sensors:
            return None

        preferred = ("coretemp", "k10temp", "cpu_thermal", "acpitz")
        pools = []
        for key in preferred:
            if key in sensors:
                pools.append(sensors.get(key) or [])
        for key, values in sensors.items():
            if key not in preferred:
                pools.append(values or [])

        for entries in pools:
            for entry in entries:
                val = getattr(entry, "current", None)
                if val is None:
                    continue
                try:
                    t = float(val)
                except Exception:
                    continue
                if -5.0 <= t <= 130.0:
                    return t
        return None

    def _extract_cpu_temp_windows_fallback(self):
        kwargs = {
            "text": True,
            "stderr": subprocess.DEVNULL,
            "timeout": 1.8,
        }
        if os.name == "nt":
            kwargs["creationflags"] = CREATE_NO_WINDOW

        # Many Windows tools (ComfyUI-like stacks) read from these WMI namespaces
        # when psutil has no direct sensor access.
        scripts = [
            (
                "Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor -ErrorAction SilentlyContinue | "
                "Where-Object { $_.SensorType -eq 'Temperature' -and ($_.Name -match 'CPU Package|Package|Tctl|Tdie|Core') } | "
                "Select-Object -First 1 -ExpandProperty Value"
            ),
            (
                "Get-CimInstance -Namespace root/OpenHardwareMonitor -ClassName Sensor -ErrorAction SilentlyContinue | "
                "Where-Object { $_.SensorType -eq 'Temperature' -and ($_.Name -match 'CPU Package|Package|Tctl|Tdie|Core') } | "
                "Select-Object -First 1 -ExpandProperty Value"
            ),
            (
                "Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction SilentlyContinue | "
                "Select-Object -First 1 -ExpandProperty CurrentTemperature"
            ),
            (
                "(Get-Counter '\\Thermal Zone Information(*)\\Temperature' -ErrorAction SilentlyContinue).CounterSamples | "
                "Select-Object -First 1 -ExpandProperty CookedValue"
            ),
        ]

        for idx, ps_script in enumerate(scripts):
            try:
                out = subprocess.check_output(
                    ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
                    **kwargs,
                ).strip()
            except Exception:
                continue

            if not out:
                continue

            line = str(out).splitlines()[0].strip().replace(",", ".")
            try:
                value = float(line)
            except Exception:
                continue

            # MSAcpi returns tenths of Kelvin.
            if idx == 2:
                value = (value / 10.0) - 273.15
            # Get-Counter commonly returns Kelvin.
            elif idx == 3 and 200.0 <= value <= 450.0:
                value = value - 273.15

            if -5.0 <= value <= 130.0:
                return value

        # Legacy fallback: some systems still expose only WMIC thermal zone.
        try:
            out = subprocess.check_output(
                [
                    "wmic",
                    "/namespace:\\root\\wmi",
                    "PATH",
                    "MSAcpi_ThermalZoneTemperature",
                    "get",
                    "CurrentTemperature",
                    "/value",
                ],
                **kwargs,
            ).strip()
            for line in str(out).splitlines():
                raw = line.strip()
                if not raw.lower().startswith("currenttemperature="):
                    continue
                val_txt = raw.split("=", 1)[1].strip()
                if not val_txt:
                    continue
                value = float(val_txt)
                value = (value / 10.0) - 273.15
                if -5.0 <= value <= 130.0:
                    return value
        except Exception:
            pass

        return None

    def _read_gpu_stats(self):
        data = {
            "available": False,
            "name": "n/a",
            "util_percent": None,
            "mem_used_mb": None,
            "mem_total_mb": None,
            "mem_percent": None,
            "temp_c": None,
        }

        try:
            kwargs = {
                "text": True,
                "stderr": subprocess.DEVNULL,
                "timeout": 1.2,
            }
            if os.name == "nt":
                kwargs["creationflags"] = CREATE_NO_WINDOW

            out = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                **kwargs,
            ).strip()
            if not out:
                return data

            parts = [x.strip() for x in out.splitlines()[0].split(",")]
            if len(parts) < 5:
                return data

            name = parts[0]
            util = float(parts[1])
            mem_used = float(parts[2])
            mem_total = float(parts[3])
            temp = float(parts[4])
            mem_pct = 0.0 if mem_total <= 0 else (mem_used / mem_total) * 100.0

            data.update(
                {
                    "available": True,
                    "name": name,
                    "util_percent": round(util, 1),
                    "mem_used_mb": round(mem_used, 1),
                    "mem_total_mb": round(mem_total, 1),
                    "mem_percent": round(mem_pct, 1),
                    "temp_c": round(temp, 1),
                }
            )
            return data
        except Exception:
            return data


def _load_html(project_root: Path) -> str:
    webui = project_root / "app" / "webui"
    html = (webui / "index.html").read_text(encoding="utf-8")
    css = (webui / "styles.css").read_text(encoding="utf-8")
    js = (webui / "app.js").read_text(encoding="utf-8")
    html = html.replace("/*__INLINE_CSS__*/", css)
    html = html.replace("//__INLINE_JS__", js)
    return html


def main():
    if getattr(sys, "frozen", False):
        project_root = Path(sys.executable).resolve().parent
    else:
        project_root = Path(__file__).resolve().parents[1]

    bridge = WebBridge(project_root)
    html = _load_html(project_root)

    webview.create_window(
        "Metin2 YOLO - Web UI Preview",
        html=html,
        js_api=bridge,
        width=1460,
        height=920,
        min_size=(1200, 760),
    )
    webview.start(debug=False)


if __name__ == "__main__":
    main()
