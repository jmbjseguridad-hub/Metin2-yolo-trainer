import os
import shutil
import subprocess
import sys
import threading
import time
import ctypes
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
        if temp is None and os.name == "nt":
            temp = self._extract_cpu_temp_windows_fallback()

        if temp is not None and -5.0 <= float(temp) <= 130.0:
            self.cpu_temp_cache_c = float(temp)
            self.cpu_temp_cache_ts = now
            return float(temp)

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
