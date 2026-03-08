import os
import queue
import re
import subprocess
import sys
import threading
import time
import math
import tkinter as tk
import json
from datetime import datetime
from collections import OrderedDict
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import cv2
import mss
import numpy as np
import psutil
from PIL import Image, ImageTk
from ultralytics import YOLO
import ctypes

try:
    import sv_ttk
except Exception:
    sv_ttk = None


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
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
SW_RESTORE = 9
CREATE_NO_WINDOW = 0x08000000


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class SimpleTooltip:
    def __init__(self, widget, text: str, delay_ms: int = 450):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self.tip_window = None
        self.after_id = None

        self.widget.bind("<Enter>", self._on_enter, add="+")
        self.widget.bind("<Leave>", self._on_leave, add="+")
        self.widget.bind("<ButtonPress>", self._on_leave, add="+")
        self.widget.bind("<Destroy>", self._on_destroy, add="+")

    def _on_enter(self, _event=None):
        self._schedule_show()

    def _on_leave(self, _event=None):
        self._cancel_show()
        self._hide()

    def _on_destroy(self, _event=None):
        self._cancel_show()
        self._hide()

    def _schedule_show(self):
        self._cancel_show()
        self.after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel_show(self):
        if self.after_id is not None:
            try:
                self.widget.after_cancel(self.after_id)
            except Exception:
                pass
            self.after_id = None

    def _show(self):
        if self.tip_window is not None:
            return
        try:
            x, y = self.widget.winfo_pointerxy()
        except Exception:
            x, y = 100, 100

        tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.wm_geometry(f"+{x + 14}+{y + 14}")
        tw.configure(bg="#10151f")
        label = tk.Label(
            tw,
            text=self.text,
            justify=tk.LEFT,
            bg="#10151f",
            fg="#e8edf7",
            relief=tk.SOLID,
            bd=1,
            padx=8,
            pady=5,
            font=("Segoe UI", 9),
            wraplength=360,
        )
        label.pack()
        self.tip_window = tw

    def _hide(self):
        if self.tip_window is not None:
            try:
                self.tip_window.destroy()
            except Exception:
                pass
            self.tip_window = None


class YoloLabelerApp:
    def __init__(self, root: tk.Tk, project_root: Path):
        self.root = root
        self.project_root = project_root
        self.settings_file = project_root / "app_settings.json"
        self.settings = self._load_app_settings()
        self.tooltips: list[SimpleTooltip] = []
        self.base_tk_scaling = 1.0
        self.base_dpi = 96
        self.last_applied_scaling = 0.0
        self.scale_check_after_id = None
        self._ensure_project_dirs()
        self.images_dir = project_root / "data" / "images" / "raw"
        self.labels_dir = project_root / "data" / "labels" / "raw"
        self.classes_file = project_root / "classes.txt"

        saved_images = str(self.settings.get("images_dir", "")).strip()
        if saved_images:
            self.images_dir = Path(saved_images)

        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.labels_dir.mkdir(parents=True, exist_ok=True)

        self.classes = self._load_classes()
        self.class_idx = 0

        self.image_paths = self._load_images()
        self.index = 0

        self.orig_image = None
        self.tk_img = None
        self.display_w = 1220
        self.display_h = 760
        self.orig_w = 1
        self.orig_h = 1
        self.base_scale = 1.0
        self.zoom_factor = 1.0
        self.min_zoom = 1.0
        self.max_zoom = 8.0
        self.view_w = 1
        self.view_h = 1
        self.scale_x = 1.0
        self.scale_y = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self.viewport_offset_x = 0.0
        self.viewport_offset_y = 0.0
        self.pan_start_x = 0
        self.pan_start_y = 0
        self.pan_origin_x = 0.0
        self.pan_origin_y = 0.0
        self.render_cache: OrderedDict[tuple[int, int], ImageTk.PhotoImage] = OrderedDict()
        self.max_render_cache = 0
        self.hq_render_after_id = None
        self.hq_render_delay_ms = 45
        self.canvas_resize_after_id = None
        self.canvas_resize_debounce_ms = 140

        self.boxes: list[tuple[int, float, float, float, float]] = []
        self.selected_box_idx: int | None = None
        self.start_x = None
        self.start_y = None
        self.temp_box = None
        self.drag_distance = 0
        self.interaction_mode = ""
        self.resize_handle = ""
        self.move_offset_x = 0.0
        self.move_offset_y = 0.0
        self.is_panning = False
        self.undo_stack: list[tuple[list[tuple[int, float, float, float, float]], int | None]] = []
        self.redo_stack: list[tuple[list[tuple[int, float, float, float, float]], int | None]] = []
        self.max_history = 100
        self.edit_start_snapshot = None
        self.edit_start_selected = None

        self.auto_model = None
        self.auto_model_path = ""
        self.person_label_candidates = {"person", "persona", "human", "humano"}
        self.proc_choices: dict[str, int] = {}
        self.running_jobs: dict[str, subprocess.Popen] = {}
        self.log_queues: dict[str, queue.Queue] = {}
        self.log_line_counts: dict[str, int] = {}
        self.vram_refresh_inflight = False
        self.train_total_epochs_current = None
        self.train_started_at = None
        self.train_eta_target_ts = None
        self.train_eta_after_id = None
        self.train_eta_last_epoch = 0
        self.train_eta_min_epoch_for_calc = 4
        self.train_eta_recalc_every_epochs = 3
        self.train_progress_anim_after_id = None
        self.train_progress_anim_phase = 0.0
        self.train_progress_anim_interval_ms = 90
        self.train_progress_base_color = "#2ec27e"
        self.train_progress_glow_color = "#5ad9a0"
        self.active_tab_id = ""
        self.canvas_events_bound = False
        self.capture_thread = None
        self.capture_stop_event = threading.Event()
        self.capture_running = False
        self.capture_idx = 0
        self.live_thread = None
        self.live_stop_event = threading.Event()
        self.live_running = False
        self.live_ui_update_pending = False
        self.live_preview_img = None
        self.live_model = None
        self.live_model_path = ""
        self.live_conf_current = 0.30
        self.live_fps_current = 12.0
        self.min_window_w = 1480
        self.min_window_h = 860

        self.root.title("Metin2 YOLO Labeler Pro")
        self.root.geometry("1680x920")
        self.root.minsize(self.min_window_w, self.min_window_h)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._setup_style()
        self._build_ui()
        self._apply_loaded_settings()
        self._maximize_on_primary_screen()
        self._capture_initial_scaling()
        # Apply DPI scaling once on startup to avoid UI stutter while moving/resizing.
        self.root.after(250, self._apply_monitor_scaling)
        self.root.after(80, self._maximize_on_primary_screen)
        self.root.after(120, self._set_initial_focus)

        if self.image_paths:
            self._load_current_image()
        else:
            messagebox.showinfo("Info", f"No hay imágenes en {self.images_dir}\nCopia imágenes primero y pulsa Recargar.")

    def _ensure_project_dirs(self):
        required = [
            self.project_root / "data",
            self.project_root / "runs",
            self.project_root / "data" / "images" / "raw",
            self.project_root / "data" / "images" / "train",
            self.project_root / "data" / "images" / "val",
            self.project_root / "data" / "labels" / "raw",
            self.project_root / "data" / "labels" / "train",
            self.project_root / "data" / "labels" / "val",
        ]
        for folder in required:
            folder.mkdir(parents=True, exist_ok=True)

    def _setup_style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except Exception:
            pass

        self.root.configure(bg="#0b1220")
        style.configure("TFrame", background="#0b1220")
        style.configure("TLabel", background="#0b1220", foreground="#dbe5f3", font=("Segoe UI", 10), relief="flat")
        style.configure("Form.TLabel", background="#0b1220", foreground="#dbe5f3", font=("Segoe UI", 10))
        style.configure("Title.TLabel", font=("Segoe UI Semibold", 11), foreground="#f6fbff", background="#0b1220")
        style.configure("TNotebook", background="#0b1220", borderwidth=0, tabmargins=(0, 0, 0, 0))
        style.configure("TNotebook.Tab", background="#111c30", foreground="#cad6e8", padding=(14, 9), borderwidth=0)
        style.map(
            "TNotebook.Tab",
            background=[("selected", "#1b2a44"), ("active", "#16253d")],
            foreground=[("selected", "#f6fbff"), ("active", "#ffffff")],
        )
        style.configure("Panel.TLabelframe", background="#101b2d", foreground="#dbe5f3", borderwidth=1, relief="solid")
        style.configure("Panel.TLabelframe.Label", background="#101b2d", foreground="#8ec5ff", font=("Segoe UI Semibold", 9))
        style.configure("TButton", padding=(12, 7), font=("Segoe UI Semibold", 9), background="#1b2a44", foreground="#ecf4ff")
        style.map("TButton", background=[("active", "#223655"), ("pressed", "#17263f")], foreground=[("active", "#ffffff")])
        style.configure("Accent.TButton", padding=(13, 8), font=("Segoe UI Semibold", 9), background="#2f6fed", foreground="#ffffff")
        style.map("Accent.TButton", background=[("active", "#3f7bf0"), ("pressed", "#275ed0")])
        style.configure("ToggleStart.TButton", padding=(14, 8), font=("Segoe UI Semibold", 9), background="#1f9d66", foreground="#ffffff")
        style.map("ToggleStart.TButton", background=[("active", "#24b172"), ("pressed", "#1a8757")])
        style.configure("ToggleStop.TButton", padding=(14, 8), font=("Segoe UI Semibold", 9), background="#d04b4b", foreground="#ffffff")
        style.map("ToggleStop.TButton", background=[("active", "#e55b5b"), ("pressed", "#b84242")])
        style.configure("TEntry", fieldbackground="#121d31", foreground="#ecf4ff", insertcolor="#ecf4ff", borderwidth=0, relief="flat")
        style.configure("TCombobox", fieldbackground="#121d31", foreground="#ecf4ff", borderwidth=0, relief="flat")
        style.map("TCombobox", fieldbackground=[("readonly", "#121d31")], foreground=[("readonly", "#ecf4ff")])
        style.configure("Panel.TLabelframe", padding=10)
        style.configure(
            "Train.Horizontal.TProgressbar",
            troughcolor="#13213a",
            background=self.train_progress_base_color,
            bordercolor="#13213a",
            lightcolor=self.train_progress_base_color,
            darkcolor=self.train_progress_base_color,
        )

    def _capture_initial_scaling(self):
        self.root.update_idletasks()
        try:
            self.base_tk_scaling = float(self.root.tk.call("tk", "scaling"))
        except Exception:
            self.base_tk_scaling = 1.0

        try:
            hwnd = int(self.root.winfo_id())
            dpi = int(ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd)))
            if dpi > 0:
                self.base_dpi = dpi
        except Exception:
            self.base_dpi = 96

    def _apply_monitor_scaling(self):
        try:
            hwnd = int(self.root.winfo_id())
            ratio = 1.0

            try:
                user32 = ctypes.windll.user32
                shcore = ctypes.windll.shcore
                monitor = user32.MonitorFromWindow(ctypes.c_void_p(hwnd), 2)
                scale_factor = ctypes.c_int(0)
                hr = shcore.GetScaleFactorForMonitor(ctypes.c_void_p(monitor), ctypes.byref(scale_factor))
                if int(hr) == 0 and int(scale_factor.value) > 0:
                    ratio = float(scale_factor.value) / 100.0
                else:
                    raise RuntimeError("GetScaleFactorForMonitor failed")
            except Exception:
                dpi = int(ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(hwnd)))
                if dpi <= 0:
                    dpi = self.base_dpi
                ratio = float(dpi) / float(max(1, self.base_dpi))

            target = max(0.8, min(4.0, self.base_tk_scaling * ratio))
            current = float(self.root.tk.call("tk", "scaling"))
            if abs(current - target) > 0.02:
                self.root.tk.call("tk", "scaling", target)
                self.last_applied_scaling = target
        except Exception:
            pass

    def _on_root_configure(self, _event=None):
        if self.scale_check_after_id is not None:
            try:
                self.root.after_cancel(self.scale_check_after_id)
            except Exception:
                pass

        def _apply():
            self.scale_check_after_id = None
            self._apply_monitor_scaling()

        self.scale_check_after_id = self.root.after(120, _apply)

    def _scaling_guard_tick(self):
        self._apply_monitor_scaling()
        self.root.after(1200, self._scaling_guard_tick)

    def _add_tooltip(self, widget, text: str):
        if widget is None:
            return
        value = str(text or "").strip()
        if not value:
            return
        try:
            self.tooltips.append(SimpleTooltip(widget, value))
        except Exception:
            pass

    def _build_ui(self):
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=(8, 8))
        self.main_notebook = notebook

        self.tab_labeler = ttk.Frame(notebook, padding=(0, 0, 0, 0))
        self.tab_capture = ttk.Frame(notebook, padding=(10, 10, 10, 10))
        self.tab_train = ttk.Frame(notebook, padding=(10, 10, 10, 10))
        self.tab_live = ttk.Frame(notebook, padding=(10, 10, 10, 10))
        self.tab_settings = ttk.Frame(notebook, padding=(10, 10, 10, 10))

        notebook.add(self.tab_capture, text="Captura")
        notebook.add(self.tab_labeler, text="Etiquetado")
        notebook.add(self.tab_train, text="Entrenamiento")
        notebook.add(self.tab_live, text="Visualización")
        notebook.add(self.tab_settings, text="Ajustes")
        self.active_tab_id = str(self.tab_capture)
        notebook.bind("<<NotebookTabChanged>>", self.on_tab_changed)

        main_parent = self.tab_labeler

        header = ttk.Frame(main_parent, padding=(2, 2, 2, 2))
        header.pack(fill=tk.X, padx=10, pady=(8, 4))

        self.info_var = tk.StringVar(value="")
        ttk.Label(header, textvariable=self.info_var, style="Title.TLabel").pack(side=tk.LEFT)

        btn_save = ttk.Button(header, text="Guardar (Ctrl+S)", command=self.save_current_labels, style="Accent.TButton")
        btn_save.pack(side=tk.RIGHT, padx=4)
        self._add_tooltip(btn_save, "Guarda el archivo de etiquetas YOLO de la imagen actual.")

        btn_next = ttk.Button(header, text="Siguiente (N)", command=self.next_image)
        btn_next.pack(side=tk.RIGHT, padx=4)
        self._add_tooltip(btn_next, "Guarda y abre la siguiente imagen.")

        btn_prev = ttk.Button(header, text="Anterior (P)", command=self.prev_image)
        btn_prev.pack(side=tk.RIGHT, padx=4)
        self._add_tooltip(btn_prev, "Guarda y vuelve a la imagen anterior.")

        btn_split_copy = ttk.Button(header, text="Split copy", command=lambda: self.run_split_process(move=False))
        btn_split_copy.pack(side=tk.RIGHT, padx=4)
        self._add_tooltip(btn_split_copy, "Genera train/val copiando imágenes y etiquetas desde raw.")

        btn_split_move = ttk.Button(header, text="Split move", command=lambda: self.run_split_process(move=True))
        btn_split_move.pack(side=tk.RIGHT, padx=4)
        self._add_tooltip(btn_split_move, "Genera train/val moviendo (no copiando) los archivos desde raw.")

        btn_reload = ttk.Button(header, text="Recargar", command=self.reload_images)
        btn_reload.pack(side=tk.RIGHT, padx=4)
        self._add_tooltip(btn_reload, "Recarga la lista de imágenes desde la carpeta actual.")

        body = ttk.Frame(main_parent, padding=(2, 4, 2, 2))
        body.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 8))
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=0)
        body.rowconfigure(0, weight=1)

        canvas_frame = ttk.Frame(body)
        canvas_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        canvas_frame.rowconfigure(0, weight=1)
        canvas_frame.columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(canvas_frame, bg="#1e1e1e", width=self.display_w, height=self.display_h, highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")

        side = ttk.Frame(body, width=430)
        side.grid(row=0, column=1, sticky="ns")
        side.grid_propagate(False)

        class_frame = ttk.LabelFrame(side, text="Clase Actual", style="Panel.TLabelframe")
        class_frame.pack(fill=tk.X, pady=(0, 8))

        self.class_choice_var = tk.StringVar(value=self.classes[self.class_idx])
        self.class_combo = ttk.Combobox(class_frame, state="readonly", textvariable=self.class_choice_var, values=self.classes)
        self.class_combo.pack(fill=tk.X)
        self.class_combo.bind("<<ComboboxSelected>>", self.on_current_class_changed)
        self._add_tooltip(self.class_combo, "Clase activa para nuevas cajas y auto-etiquetado.")

        nav_frame = ttk.LabelFrame(side, text="Acciones", style="Panel.TLabelframe")
        nav_frame.pack(fill=tk.X, pady=(0, 8))

        btn_pick_folder = ttk.Button(nav_frame, text="Elegir carpeta imágenes", command=self.pick_images_folder)
        btn_pick_folder.pack(fill=tk.X, pady=3)
        self._add_tooltip(btn_pick_folder, "Selecciona la carpeta de imágenes a etiquetar.")

        btn_open_folder = ttk.Button(nav_frame, text="Abrir carpeta imágenes", command=self.open_images_folder)
        btn_open_folder.pack(fill=tk.X, pady=3)
        self._add_tooltip(btn_open_folder, "Abre en el explorador la carpeta actual de imágenes.")

        btn_auto_cls = ttk.Button(nav_frame, text="Auto clase actual (A)", command=self.auto_label_current_class)
        btn_auto_cls.pack(fill=tk.X, pady=3)
        self._add_tooltip(btn_auto_cls, "Detecta la clase actual con YOLO y añade cajas no duplicadas.")

        btn_auto_person = ttk.Button(nav_frame, text="Auto PERSONA -> clase actual (D)", command=self.auto_label_person_to_current_class)
        btn_auto_person.pack(fill=tk.X, pady=3)
        self._add_tooltip(btn_auto_person, "Detecta 'person/persona' y la convierte a la clase actualmente seleccionada.")

        btn_delete_img = ttk.Button(nav_frame, text="Borrar imagen actual", command=self.delete_current_image)
        btn_delete_img.pack(fill=tk.X, pady=3)
        self._add_tooltip(btn_delete_img, "Elimina la imagen actual y su archivo de etiquetas asociado.")

        btn_delete_last = ttk.Button(nav_frame, text="Borrar última (X)", command=self.delete_last_box)
        btn_delete_last.pack(fill=tk.X, pady=3)
        self._add_tooltip(btn_delete_last, "Borra la última caja creada en la imagen actual.")

        btn_delete_selected = ttk.Button(nav_frame, text="Borrar seleccionada", command=self.delete_selected_box)
        btn_delete_selected.pack(fill=tk.X, pady=3)
        self._add_tooltip(btn_delete_selected, "Borra la caja seleccionada actualmente.")

        btn_clear = ttk.Button(nav_frame, text="Limpiar cajas", command=self.clear_boxes)
        btn_clear.pack(fill=tk.X, pady=3)
        self._add_tooltip(btn_clear, "Elimina todas las cajas de la imagen actual (con confirmación).")

        edit_frame = ttk.LabelFrame(side, text="Editar Caja Seleccionada", style="Panel.TLabelframe")
        edit_frame.pack(fill=tk.X, pady=(0, 8))

        self.selected_box_class_var = tk.StringVar(value=self.classes[self.class_idx])
        self.selected_box_class_combo = ttk.Combobox(
            edit_frame,
            state="readonly",
            textvariable=self.selected_box_class_var,
            values=self.classes,
        )
        self.selected_box_class_combo.pack(fill=tk.X)
        self._add_tooltip(self.selected_box_class_combo, "Selecciona la clase que quieres aplicar a la caja seleccionada.")
        btn_apply_selected_class = ttk.Button(edit_frame, text="Aplicar clase a seleccionada", command=self.apply_class_to_selected)
        btn_apply_selected_class.pack(fill=tk.X, pady=(6, 0))
        self._add_tooltip(btn_apply_selected_class, "Aplica la clase elegida a la caja seleccionada.")

        auto_frame = ttk.LabelFrame(side, text="Auto Etiquetado", style="Panel.TLabelframe")
        auto_frame.pack(fill=tk.X, pady=(0, 8))

        self.auto_model_var = tk.StringVar(value=str(self.settings.get("auto_model", self._find_default_auto_model())))
        self.auto_conf_var = tk.StringVar(value=str(self.settings.get("auto_conf", "0.30")))
        ttk.Label(auto_frame, text="Modelo YOLO").pack(anchor=tk.W)
        self.auto_model_entry = ttk.Entry(auto_frame, textvariable=self.auto_model_var)
        self.auto_model_entry.pack(fill=tk.X, pady=(0, 4))
        self._add_tooltip(self.auto_model_entry, "Ruta local o nombre de modelo (ej: yolo26n.pt) para auto-etiquetado.")

        self.auto_model_browse_btn = ttk.Button(auto_frame, text="Buscar modelo...", command=self.pick_auto_model)
        self.auto_model_browse_btn.pack(fill=tk.X, pady=(0, 4))
        self._add_tooltip(self.auto_model_browse_btn, "Selecciona un archivo de pesos .pt para auto-etiquetar.")

        ttk.Label(auto_frame, text="Confianza").pack(anchor=tk.W)
        self.auto_conf_entry = ttk.Entry(auto_frame, textvariable=self.auto_conf_var)
        self.auto_conf_entry.pack(fill=tk.X)
        self._add_tooltip(self.auto_conf_entry, "Umbral de confianza para auto-etiquetado (0.01 - 0.99).")

        boxes_frame = ttk.LabelFrame(side, text="Cajas de la imagen", style="Panel.TLabelframe")
        boxes_frame.pack(fill=tk.BOTH, expand=True)

        self.boxes_list = tk.Listbox(
            boxes_frame,
            activestyle="none",
            bg="#0f131a",
            fg="#d9e2ef",
            selectbackground="#264268",
            selectforeground="#f6fbff",
            highlightthickness=0,
            relief=tk.FLAT,
            bd=0,
        )
        self.boxes_list.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.boxes_list.bind("<<ListboxSelect>>", self.on_listbox_select)
        self._add_tooltip(self.boxes_list, "Listado de cajas de la imagen. Selecciona una para editar o borrar.")
        scrollbar = ttk.Scrollbar(boxes_frame, orient=tk.VERTICAL, command=self.boxes_list.yview)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
        self.boxes_list.configure(yscrollcommand=scrollbar.set)

        help_text = (
            "Controles: arrastrar = caja | click = seleccionar caja | arrastrar dentro = mover | esquinas = redimensionar | "
            "rueda = zoom | clic derecho + arrastrar = desplazar | S guardar | N/P navegar | X borrar última | "
            "A auto-clase actual | D auto-persona->clase actual | C cambiar clase actual | Ctrl+Z deshacer | Ctrl+Shift+Z rehacer"
        )
        ttk.Label(main_parent, text=help_text).pack(fill=tk.X, padx=10, pady=(0, 8))

        self._set_canvas_event_bindings(active=False)

        self.root.bind_all("<Control-s>", lambda _e: self._run_if_labeler(self.save_current_labels))
        self.root.bind_all("<Control-S>", lambda _e: self._run_if_labeler(self.save_current_labels))
        self.root.bind_all("<KeyPress-n>", lambda _e: self._run_if_labeler(self.next_image))
        self.root.bind_all("<KeyPress-p>", lambda _e: self._run_if_labeler(self.prev_image))
        self.root.bind_all("<KeyPress-x>", lambda _e: self._run_if_labeler(self.delete_last_box))
        self.root.bind_all("<KeyPress-a>", lambda _e: self._run_if_labeler(self.auto_label_current_class))
        self.root.bind_all("<KeyPress-d>", lambda _e: self._run_if_labeler(self.auto_label_person_to_current_class))
        self.root.bind_all("<KeyPress-c>", lambda _e: self._run_if_labeler(self.next_class))
        self.root.bind_all("<Delete>", lambda _e: self._run_if_labeler(self.delete_selected_box))
        self.root.bind_all("<Control-z>", lambda _e: self._run_if_labeler(self.undo))
        self.root.bind_all("<Control-Z>", lambda _e: self._run_if_labeler(self.redo))
        self.root.bind_all("<Control-Shift-z>", lambda _e: self._run_if_labeler(self.redo))

        for i in range(10):
            self.root.bind_all(str(i), lambda _e, idx=i: self._run_if_labeler(lambda: self.set_class(idx)))

        self._build_capture_tab()
        self._build_train_tab()
        self._build_live_tab()
        self._build_settings_tab()
        self._refresh_process_choices()

    def _set_canvas_event_bindings(self, active: bool):
        if active and not self.canvas_events_bound:
            self.canvas.bind("<ButtonPress-1>", self.on_mouse_down)
            self.canvas.bind("<B1-Motion>", self.on_mouse_move)
            self.canvas.bind("<ButtonRelease-1>", self.on_mouse_up)
            self.canvas.bind("<Configure>", self.on_canvas_configure)
            self.canvas.bind("<MouseWheel>", self.on_mouse_wheel)
            self.canvas.bind("<Button-4>", self.on_mouse_wheel)
            self.canvas.bind("<Button-5>", self.on_mouse_wheel)
            self.canvas.bind("<ButtonPress-3>", self.on_pan_start)
            self.canvas.bind("<B3-Motion>", self.on_pan_move)
            self.canvas.bind("<ButtonRelease-3>", self.on_pan_end)
            self.canvas_events_bound = True
            return

        if (not active) and self.canvas_events_bound:
            self.canvas.unbind("<ButtonPress-1>")
            self.canvas.unbind("<B1-Motion>")
            self.canvas.unbind("<ButtonRelease-1>")
            self.canvas.unbind("<Configure>")
            self.canvas.unbind("<MouseWheel>")
            self.canvas.unbind("<Button-4>")
            self.canvas.unbind("<Button-5>")
            self.canvas.unbind("<ButtonPress-3>")
            self.canvas.unbind("<B3-Motion>")
            self.canvas.unbind("<ButtonRelease-3>")
            self.canvas_events_bound = False

    def _is_labeler_tab_active(self) -> bool:
        try:
            return str(self.main_notebook.select()) == str(self.tab_labeler)
        except Exception:
            return True

    def on_tab_changed(self, _event=None):
        try:
            self.active_tab_id = str(self.main_notebook.select())
        except Exception:
            self.active_tab_id = ""

        try:
            self.main_notebook.focus_set()
        except Exception:
            pass

        is_labeler_active = self._is_labeler_tab_active()
        self._set_canvas_event_bindings(active=is_labeler_active)

        if is_labeler_active and self.orig_image is not None:
            self.root.after(10, lambda: self._render_image(reset_view=False, quick=True) if self._is_labeler_tab_active() and self.orig_image is not None else None)
            self.root.after(40, self._schedule_high_quality_render)
        else:
            if self.hq_render_after_id is not None:
                try:
                    self.root.after_cancel(self.hq_render_after_id)
                except Exception:
                    pass
                self.hq_render_after_id = None
            if self.canvas_resize_after_id is not None:
                try:
                    self.root.after_cancel(self.canvas_resize_after_id)
                except Exception:
                    pass
                self.canvas_resize_after_id = None

    def _run_if_labeler(self, action):
        if not self._is_labeler_tab_active():
            return
        action()

    def _build_proc_picker(self, parent, row: int):
        ttk.Label(
            parent,
            text="Proceso juego",
            anchor="w",
            style="Form.TLabel",
        ).grid(row=row, column=0, sticky="w", pady=(0, 4))
        combo = ttk.Combobox(parent, state="readonly")
        combo.grid(row=row, column=1, sticky="ew", pady=(0, 4))
        self._add_tooltip(combo, "Proceso del juego del que se capturará/visualizará la ventana.")
        refresh_btn = ttk.Button(parent, text="Refrescar", command=self._refresh_process_choices)
        refresh_btn.grid(row=row, column=2, padx=(6, 0), pady=(0, 4))
        self._add_tooltip(refresh_btn, "Actualiza la lista de procesos detectados.")
        return combo

    def _build_capture_tab(self):
        frame = self.tab_capture
        frame.columnconfigure(0, minsize=160)
        frame.columnconfigure(1, weight=1, minsize=420)
        frame.columnconfigure(2, minsize=96)
        self.capture_proc_combo = self._build_proc_picker(frame, 0)

        ttk.Label(frame, text="Salida raw", anchor="w", style="Form.TLabel").grid(row=1, column=0, sticky="w")
        self.capture_output_var = tk.StringVar(value=str(self.settings.get("capture_output", self.project_root / "data" / "images" / "raw")))
        self.capture_output_entry = ttk.Entry(frame, textvariable=self.capture_output_var)
        self.capture_output_entry.grid(row=1, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.capture_output_entry, "Carpeta donde se guardan las capturas en bruto.")
        self.capture_output_btn = ttk.Button(frame, text="Buscar...", command=self.pick_capture_output_folder)
        self.capture_output_btn.grid(row=1, column=2, padx=(6, 0), pady=4)
        self._add_tooltip(self.capture_output_btn, "Selecciona la carpeta de salida para las capturas.")

        ttk.Label(frame, text="Resize W/H", anchor="w", style="Form.TLabel").grid(row=2, column=0, sticky="w")
        row_resize = ttk.Frame(frame)
        row_resize.grid(row=2, column=1, sticky="w", pady=4)
        self.capture_w_var = tk.StringVar(value=str(self.settings.get("capture_w", "1280")))
        self.capture_h_var = tk.StringVar(value=str(self.settings.get("capture_h", "720")))
        self.capture_w_entry = ttk.Entry(row_resize, width=8, textvariable=self.capture_w_var)
        self.capture_w_entry.pack(side=tk.LEFT)
        ttk.Label(row_resize, text=" x ").pack(side=tk.LEFT)
        self.capture_h_entry = ttk.Entry(row_resize, width=8, textvariable=self.capture_h_var)
        self.capture_h_entry.pack(side=tk.LEFT)
        self._add_tooltip(self.capture_w_entry, "Ancho de salida de cada captura en píxeles.")
        self._add_tooltip(self.capture_h_entry, "Alto de salida de cada captura en píxeles.")

        ttk.Label(frame, text="Tecla captura", anchor="w", style="Form.TLabel").grid(row=3, column=0, sticky="w")
        capture_key_default = str(self.settings.get("capture_key", "Shift")).strip().title()
        if capture_key_default not in {"Shift", "Alt", "Ctrl", "Space"}:
            capture_key_default = "Shift"
        self.capture_key_var = tk.StringVar(value=capture_key_default)
        self.capture_key_combo = ttk.Combobox(frame, state="readonly", textvariable=self.capture_key_var, values=["Shift", "Alt", "Ctrl", "Space"])
        self.capture_key_combo.grid(row=3, column=1, sticky="w", pady=4)
        self._add_tooltip(self.capture_key_combo, "Tecla que dispara una captura manual durante el modo capturando.")

        row_btn = ttk.Frame(frame)
        row_btn.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 6))
        self.capture_toggle_btn = ttk.Button(
            row_btn,
            text="INICIAR",
            command=self.start_capture_process,
            style="ToggleStart.TButton",
        )
        self.capture_toggle_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._add_tooltip(self.capture_toggle_btn, "Inicia o detiene la captura. Se guarda 1 imagen por pulsación de la tecla elegida.")

        self.capture_status_var = tk.StringVar(value="Idle")
        ttk.Label(frame, textvariable=self.capture_status_var).grid(row=5, column=0, columnspan=3, sticky="w")

        self.capture_log = tk.Text(
            frame,
            bg="#0f1a2c",
            fg="#dbe7f7",
            insertbackground="#dbe7f7",
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground="#1a2b47",
            highlightcolor="#2f6fed",
            padx=8,
            pady=8,
            height=28,
            wrap=tk.NONE,
        )
        self.capture_log.grid(row=6, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        self.capture_log.configure(state="disabled")
        frame.rowconfigure(6, weight=1)

    def _build_train_tab(self):
        frame = self.tab_train
        frame.columnconfigure(0, minsize=160)
        frame.columnconfigure(1, weight=1, minsize=420)
        frame.columnconfigure(2, minsize=96)

        ttk.Label(frame, text="Modelo", anchor="w", style="Form.TLabel").grid(row=0, column=0, sticky="w")
        self.train_model_var = tk.StringVar(value=str(self.settings.get("train_model", "yolo26n.pt")))
        self.train_model_entry = ttk.Entry(frame, textvariable=self.train_model_var)
        self.train_model_entry.grid(row=0, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.train_model_entry, "Modelo base YOLO (.pt) para comenzar el entrenamiento.")

        ttk.Label(frame, text="Epochs", anchor="w", style="Form.TLabel").grid(row=1, column=0, sticky="w")
        self.train_epochs_var = tk.StringVar(value=str(self.settings.get("train_epochs", "80")))
        self.train_epochs_entry = ttk.Entry(frame, textvariable=self.train_epochs_var)
        self.train_epochs_entry.grid(row=1, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.train_epochs_entry, "Número de épocas de entrenamiento.")

        ttk.Label(frame, text="Imgsz", anchor="w", style="Form.TLabel").grid(row=2, column=0, sticky="w")
        self.train_imgsz_var = tk.StringVar(value=str(self.settings.get("train_imgsz", "1280")))
        self.train_imgsz_entry = ttk.Entry(frame, textvariable=self.train_imgsz_var)
        self.train_imgsz_entry.grid(row=2, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.train_imgsz_entry, "Tamaño de imagen usado por YOLO durante entrenamiento.")

        ttk.Label(frame, text="Batch", anchor="w", style="Form.TLabel").grid(row=3, column=0, sticky="w")
        self.train_batch_var = tk.StringVar(value=str(self.settings.get("train_batch", "32")))
        self.train_batch_entry = ttk.Entry(frame, textvariable=self.train_batch_var)
        self.train_batch_entry.grid(row=3, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.train_batch_entry, "Batch size. Usa -1 para ajuste automático de Ultralytics.")

        ttk.Label(frame, text="Project", anchor="w", style="Form.TLabel").grid(row=4, column=0, sticky="w")
        self.train_project_var = tk.StringVar(value=str(self.settings.get("train_project", "runs")))
        self.train_project_entry = ttk.Entry(frame, textvariable=self.train_project_var)
        self.train_project_entry.grid(row=4, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.train_project_entry, "Carpeta base donde se guardarán los resultados de entrenamiento.")

        ttk.Label(frame, text="Nombre run", anchor="w", style="Form.TLabel").grid(row=5, column=0, sticky="w")
        self.train_name_var = tk.StringVar(value=str(self.settings.get("train_name", "metin2_veta_mineral")))
        self.train_name_entry = ttk.Entry(frame, textvariable=self.train_name_var)
        self.train_name_entry.grid(row=5, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.train_name_entry, "Nombre de la ejecución (subcarpeta dentro de Project).")

        row_btn = ttk.Frame(frame)
        row_btn.grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 4))
        self.train_toggle_btn = ttk.Button(
            row_btn,
            text="INICIAR ENTRENAMIENTO",
            command=self.start_train_process,
            style="ToggleStart.TButton",
        )
        self.train_toggle_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._add_tooltip(self.train_toggle_btn, "Inicia o detiene el entrenamiento YOLO.")

        self.train_progress = ttk.Progressbar(frame, mode="determinate", maximum=100, style="Train.Horizontal.TProgressbar")
        self.train_progress.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(0, 4))
        self._add_tooltip(self.train_progress, "Progreso estimado de épocas detectado desde el log de entrenamiento.")
        self.train_progress_text_var = tk.StringVar(value="0%")
        self.train_progress_text = tk.Label(
            frame,
            textvariable=self.train_progress_text_var,
            bg="#13213a",
            fg="#f1f7ff",
            bd=0,
            highlightthickness=0,
            font=("Segoe UI Semibold", 9),
        )
        self.train_progress_text.place(in_=self.train_progress, relx=0.5, rely=0.5, anchor="center")

        self.train_status_var = tk.StringVar(value="Idle")
        self.vram_var = tk.StringVar(value="VRAM: n/a")
        self.system_stats_var = tk.StringVar(value="CPU: n/a | Temp CPU: n/a | Temp GPU: n/a")
        ttk.Label(frame, textvariable=self.train_status_var).grid(row=8, column=0, columnspan=2, sticky="w")
        self.vram_label = ttk.Label(frame, textvariable=self.vram_var, anchor="e", style="Title.TLabel")
        self.vram_label.grid(row=8, column=2, sticky="e")
        self.system_stats_label = ttk.Label(frame, textvariable=self.system_stats_var, anchor="w", style="Form.TLabel")
        self.system_stats_label.grid(row=9, column=0, columnspan=3, sticky="w")

        self.cuda_status_var = tk.StringVar(value="CUDA: comprobando...")
        self.cuda_status_label = ttk.Label(
            frame,
            textvariable=self.cuda_status_var,
            anchor="w",
            style="Title.TLabel",
        )
        self.cuda_status_label.grid(row=10, column=0, columnspan=3, sticky="w", pady=(2, 0))

        self.train_log = tk.Text(
            frame,
            bg="#0f1a2c",
            fg="#dbe7f7",
            insertbackground="#dbe7f7",
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground="#1a2b47",
            highlightcolor="#2f6fed",
            padx=8,
            pady=8,
            height=22,
            wrap=tk.NONE,
        )
        self.train_log.grid(row=11, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        self.train_log.configure(state="disabled")
        frame.rowconfigure(11, weight=1)
        self.root.after(300, self._refresh_cuda_status)
        self.root.after(2000, self._refresh_vram)

    def _refresh_cuda_status(self):
        def _worker():
            text = "CUDA no disponible: entrenamiento en CPU"
            color = "#ff6b6b"
            try:
                import torch

                if bool(torch.cuda.is_available()):
                    try:
                        count = int(torch.cuda.device_count())
                    except Exception:
                        count = 0
                    if count > 0:
                        try:
                            gpu_name = str(torch.cuda.get_device_name(0))
                        except Exception:
                            gpu_name = "GPU"
                        text = f"CUDA disponible: {gpu_name}"
                    else:
                        text = "CUDA disponible"
                    color = "#31d67b"
            except Exception:
                pass

            def _apply():
                self.cuda_status_var.set(text)
                try:
                    self.cuda_status_label.configure(foreground=color)
                except Exception:
                    pass

            self.root.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def _build_live_tab(self):
        frame = self.tab_live
        frame.columnconfigure(0, minsize=160)
        frame.columnconfigure(1, weight=1, minsize=420)
        frame.columnconfigure(2, minsize=96)
        self.live_proc_combo = self._build_proc_picker(frame, 0)

        ttk.Label(frame, text="Modo", anchor="w", style="Form.TLabel").grid(row=1, column=0, sticky="w")
        self.live_mode_var = tk.StringVar(value=str(self.settings.get("live_mode", "Detect")))
        self.live_mode_combo = ttk.Combobox(frame, state="readonly", textvariable=self.live_mode_var, values=["Detect", "Click"])
        self.live_mode_combo.grid(row=1, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.live_mode_combo, "Detect: solo visualiza detecciones. Click: modo con objetivo para click automático.")

        ttk.Label(frame, text="Pesos", anchor="w", style="Form.TLabel").grid(row=2, column=0, sticky="w")
        self.live_weights_var = tk.StringVar(value=str(self.settings.get("live_weights", self.project_root / "runs" / "metin2_veta_mineral" / "weights" / "best.pt")))
        self.live_weights_entry = ttk.Entry(frame, textvariable=self.live_weights_var)
        self.live_weights_entry.grid(row=2, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.live_weights_entry, "Ruta del modelo .pt que se usará en visualización en vivo.")
        self.live_weights_btn = ttk.Button(frame, text="Buscar...", command=self.pick_live_weights_file)
        self.live_weights_btn.grid(row=2, column=2, padx=(6, 0), pady=4)
        self._add_tooltip(self.live_weights_btn, "Selecciona archivo de pesos para visualización live.")

        ttk.Label(frame, text="Conf", anchor="w", style="Form.TLabel").grid(row=3, column=0, sticky="w")
        self.live_conf_var = tk.StringVar(value=str(self.settings.get("live_conf", "0.30")))
        self.live_conf_entry = ttk.Entry(frame, textvariable=self.live_conf_var)
        self.live_conf_entry.grid(row=3, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.live_conf_entry, "Umbral de confianza de detección aplicado en tiempo real.")

        ttk.Label(frame, text="FPS", anchor="w", style="Form.TLabel").grid(row=4, column=0, sticky="w")
        self.live_fps_var = tk.StringVar(value=str(self.settings.get("live_fps", "12")))
        self.live_fps_entry = ttk.Entry(frame, textvariable=self.live_fps_var)
        self.live_fps_entry.grid(row=4, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.live_fps_entry, "FPS objetivo del loop de visualización en vivo.")
        self.live_conf_var.trace_add("write", lambda *_args: self._update_live_runtime_params())
        self.live_fps_var.trace_add("write", lambda *_args: self._update_live_runtime_params())
        self._update_live_runtime_params()

        ttk.Label(frame, text="Target label (click)", anchor="w", style="Form.TLabel").grid(row=5, column=0, sticky="w")
        self.live_target_var = tk.StringVar(value=str(self.settings.get("live_target", "veta_mineral")))
        self.live_target_entry = ttk.Entry(frame, textvariable=self.live_target_var)
        self.live_target_entry.grid(row=5, column=1, sticky="ew", pady=4)
        self._add_tooltip(self.live_target_entry, "Etiqueta objetivo usada en modo Click.")

        row_btn = ttk.Frame(frame)
        row_btn.grid(row=6, column=0, columnspan=3, sticky="w", pady=(6, 4))
        self.live_toggle_btn = ttk.Button(
            row_btn,
            text="INICIAR",
            command=self.start_live_process,
            style="ToggleStart.TButton",
        )
        self.live_toggle_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._add_tooltip(self.live_toggle_btn, "Inicia o detiene la visualización live embebida.")

        self.live_status_var = tk.StringVar(value="Idle")
        ttk.Label(frame, textvariable=self.live_status_var).grid(row=7, column=0, columnspan=3, sticky="w")

        self.live_preview_label = tk.Label(
            frame,
            text="Preview embebido\nPulsa INICIAR",
            bg="#0f1a2c",
            fg="#9cc8ff",
            font=("Segoe UI Semibold", 10),
            justify=tk.CENTER,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground="#1a2b47",
            highlightcolor="#2f6fed",
        )
        self.live_preview_label.grid(row=8, column=0, columnspan=3, sticky="nsew", pady=(8, 0))
        self._add_tooltip(self.live_preview_label, "Vista previa de detecciones sobre la ventana/proceso seleccionado.")
        frame.rowconfigure(8, weight=1)

    def _build_settings_tab(self):
        frame = self.tab_settings
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        title = ttk.Label(
            frame,
            text="Etiquetas (classes.txt)",
            anchor="w",
            style="Form.TLabel",
        )
        title.grid(row=0, column=0, sticky="ew", pady=(0, 6))

        self.classes_text = tk.Text(
            frame,
            bg="#0f1a2c",
            fg="#dbe7f7",
            insertbackground="#dbe7f7",
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground="#1a2b47",
            highlightcolor="#2f6fed",
            padx=8,
            pady=8,
            wrap=tk.NONE,
            height=16,
        )
        self.classes_text.grid(row=1, column=0, sticky="nsew")
        self.classes_text.insert("1.0", "\n".join(self.classes) + "\n")
        self._add_tooltip(self.classes_text, "Define una etiqueta por línea. Se guarda en classes.txt.")

        row_btn = ttk.Frame(frame)
        row_btn.grid(row=2, column=0, sticky="w", pady=(8, 0))
        self.save_classes_btn = ttk.Button(row_btn, text="Guardar etiquetas", command=self.save_classes_from_editor)
        self.save_classes_btn.pack(side=tk.LEFT, padx=(0, 6))
        self._add_tooltip(self.save_classes_btn, "Guarda etiquetas en classes.txt y actualiza los selectores de clases.")

        self.save_settings_btn = ttk.Button(row_btn, text="Guardar ajustes", command=self.save_app_settings)
        self.save_settings_btn.pack(side=tk.LEFT)
        self._add_tooltip(self.save_settings_btn, "Guarda todos los parámetros actuales de la app en app_settings.json.")

    def _refresh_process_choices(self):
        choices = {}
        for proc in psutil.process_iter(attrs=["pid", "name"]):
            try:
                pid = int(proc.info.get("pid"))
                name = str(proc.info.get("name") or "").strip()
                if not name:
                    continue
                choices[f"{name} ({pid})"] = pid
            except Exception:
                continue

        def _rank(label: str):
            lower = label.lower()
            score = 0
            for kw in GAME_PROCESS_KEYWORDS:
                if kw in lower:
                    score -= 10
            if lower.endswith(".exe"):
                score -= 1
            return score, lower

        values = sorted(choices.keys(), key=_rank)
        self.proc_choices = {k: choices[k] for k in values}

        for combo_name in ["capture_proc_combo", "live_proc_combo"]:
            combo = getattr(self, combo_name, None)
            if combo is None:
                continue
            current = combo.get().strip()
            combo["values"] = values
            if current in self.proc_choices:
                combo.set(current)
            elif values:
                combo.set(values[0])

        capture_saved = str(self.settings.get("capture_process", "")).strip()
        live_saved = str(self.settings.get("live_process", "")).strip()
        if capture_saved and capture_saved in self.proc_choices:
            self.capture_proc_combo.set(capture_saved)
        if live_saved and live_saved in self.proc_choices:
            self.live_proc_combo.set(live_saved)

    def _pid_from_combo(self, combo: ttk.Combobox) -> int:
        value = combo.get().strip()
        pid = self.proc_choices.get(value)
        if pid is not None:
            return int(pid)
        m = re.search(r"\((\d+)\)$", value)
        if m:
            return int(m.group(1))
        raise ValueError("Selecciona un proceso válido")

    def _append_log(self, widget: tk.Text, text: str):
        widget.configure(state="normal")
        widget.insert(tk.END, text)
        key = str(widget)
        prev_count = int(self.log_line_counts.get(key, 0))
        next_count = prev_count + max(1, text.count("\n"))
        if next_count > 1400:
            widget.delete("1.0", "301.0")
            next_count -= 300
        self.log_line_counts[key] = max(0, next_count)
        widget.see(tk.END)
        widget.configure(state="disabled")

    def pick_capture_output_folder(self):
        selected = filedialog.askdirectory(
            title="Selecciona carpeta de salida raw",
            initialdir=self.capture_output_var.get().strip() or str(self.project_root),
        )
        if selected:
            self.capture_output_var.set(selected)

    def pick_live_weights_file(self):
        selected = filedialog.askopenfilename(
            title="Selecciona pesos YOLO",
            initialdir=str(self.project_root),
            filetypes=[("PyTorch weights", "*.pt"), ("Todos", "*.*")],
        )
        if selected:
            self.live_weights_var.set(selected)

    def _python_for_jobs(self) -> str:
        try:
            current = Path(sys.executable).resolve()
            if current.name.lower() == "pythonw.exe":
                alt = current.with_name("python.exe")
                if alt.exists():
                    return str(alt)
        except Exception:
            pass
        return sys.executable

    def _start_job(self, key: str, cmd: list[str], log_widget: tk.Text, status_var: tk.StringVar, on_line=None, on_finish=None):
        if key in self.running_jobs and self.running_jobs[key].poll() is None:
            messagebox.showwarning("Proceso activo", f"Ya hay un proceso en ejecución: {key}")
            return

        self._append_log(log_widget, f"\n$ {' '.join(cmd)}\n")
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        popen_kwargs = {
            "cwd": str(self.project_root),
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "bufsize": 1,
            "encoding": "utf-8",
            "errors": "replace",
            "env": env,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = CREATE_NO_WINDOW

        proc = subprocess.Popen(
            cmd,
            **popen_kwargs,
        )
        self.running_jobs[key] = proc
        status_var.set("Running")

        q = queue.Queue()
        self.log_queues[key] = q
        reader_done = False

        def _reader():
            try:
                if proc.stdout is not None:
                    chunk = []
                    while True:
                        ch = proc.stdout.read(1)
                        if ch == "":
                            if chunk:
                                q.put("".join(chunk) + "\n")
                            break
                        if ch in {"\n", "\r"}:
                            if chunk:
                                q.put("".join(chunk) + "\n")
                                chunk = []
                        else:
                            chunk.append(ch)
            finally:
                q.put(None)

        threading.Thread(target=_reader, daemon=True).start()

        def _pump():
            nonlocal reader_done
            lines_batch = []
            while True:
                try:
                    item = q.get_nowait()
                except queue.Empty:
                    break
                if item is None:
                    reader_done = True
                    continue
                lines_batch.append(item)

            if lines_batch:
                self._append_log(log_widget, "".join(lines_batch))
                if on_line is not None:
                    for row in lines_batch:
                        on_line(row)

            if reader_done:
                code = proc.poll()
                if code is None:
                    self.root.after(200, _pump)
                    return
                status_var.set(f"Finalizado (code={code})")
                self.running_jobs.pop(key, None)
                self.log_queues.pop(key, None)
                if on_finish is not None:
                    try:
                        on_finish(code)
                    except Exception:
                        pass
                return

            self.root.after(100, _pump)

        self.root.after(100, _pump)

    def stop_job(self, key: str):
        proc = self.running_jobs.get(key)
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
        except Exception:
            pass

    def _set_capture_button_state(self, running: bool):
        if running:
            self.capture_toggle_btn.configure(text="PARAR", style="ToggleStop.TButton")
        else:
            self.capture_toggle_btn.configure(text="INICIAR", style="ToggleStart.TButton")

    def _set_live_button_state(self, running: bool):
        if running:
            self.live_toggle_btn.configure(text="PARAR", style="ToggleStop.TButton")
        else:
            self.live_toggle_btn.configure(text="INICIAR", style="ToggleStart.TButton")

    def _set_train_button_state(self, running: bool):
        if running:
            self.train_toggle_btn.configure(text="PARAR", style="ToggleStop.TButton")
        else:
            self.train_toggle_btn.configure(text="INICIAR ENTRENAMIENTO", style="ToggleStart.TButton")

    def _find_window_by_pid(self, target_pid: int) -> int | None:
        user32 = ctypes.windll.user32
        found_hwnd = ctypes.c_void_p(0)

        @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _enum_callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if int(pid.value) == int(target_pid):
                found_hwnd.value = hwnd
                return False
            return True

        user32.EnumWindows(_enum_callback, 0)
        return int(found_hwnd.value) if int(found_hwnd.value or 0) else None

    def _get_window_rect(self, hwnd: int):
        rect = RECT()
        ok = ctypes.windll.user32.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(rect))
        if not ok:
            return None
        width = int(rect.right - rect.left)
        height = int(rect.bottom - rect.top)
        if width <= 0 or height <= 0:
            return None
        return {"left": int(rect.left), "top": int(rect.top), "width": width, "height": height}

    def _focus_window(self, hwnd: int) -> bool:
        if not hwnd:
            return False
        user32 = ctypes.windll.user32
        try:
            user32.ShowWindow(ctypes.c_void_p(hwnd), SW_RESTORE)
            return bool(user32.SetForegroundWindow(ctypes.c_void_p(hwnd)))
        except Exception:
            return False

    def _is_capture_key_down(self) -> bool:
        try:
            user32 = ctypes.windll.user32
            key_name = self.capture_key_var.get().strip() if hasattr(self, "capture_key_var") else "Shift"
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

    def _log_async(self, widget: tk.Text, text: str):
        self.root.after(0, lambda: self._append_log(widget, text))

    def _update_live_runtime_params(self):
        try:
            conf = float(self.live_conf_var.get().strip())
        except Exception:
            conf = 0.30
        try:
            fps = float(self.live_fps_var.get().strip())
        except Exception:
            fps = 12.0
        self.live_conf_current = max(0.01, min(0.99, conf))
        self.live_fps_current = max(1.0, min(60.0, fps))

    def _move_window_to_next_monitor(self):
        try:
            self.root.update_idletasks()
            geom = self.root.geometry()
            match = re.match(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", geom)
            if not match:
                return
            width, height, x, y = [int(value) for value in match.groups()]
            cx = x + width // 2
            cy = y + height // 2

            with mss.mss() as sct:
                monitors = sct.monitors[1:]
            if len(monitors) <= 1:
                return

            current_idx = 0
            for idx, mon in enumerate(monitors):
                left = int(mon["left"])
                top = int(mon["top"])
                right = left + int(mon["width"])
                bottom = top + int(mon["height"])
                if left <= cx < right and top <= cy < bottom:
                    current_idx = idx
                    break

            next_idx = (current_idx + 1) % len(monitors)
            target = monitors[next_idx]
            nx = int(target["left"]) + 40
            ny = int(target["top"]) + 40
            self.root.geometry(f"{width}x{height}+{nx}+{ny}")
            self.root.after(120, self._apply_monitor_scaling)
        except Exception:
            pass

    def start_capture_process(self):
        if self.capture_running:
            self.capture_stop_event.set()
            return

        try:
            pid = self._pid_from_combo(self.capture_proc_combo)
            w = int(self.capture_w_var.get().strip())
            h = int(self.capture_h_var.get().strip())
            out_dir = self.capture_output_var.get().strip() or str(self.project_root / "data" / "images" / "raw")
        except Exception as exc:
            messagebox.showerror("Captura", f"Parámetros inválidos: {exc}")
            return

        output_dir = Path(out_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        try:
            hwnd_now = self._find_window_by_pid(pid)
            if hwnd_now:
                self._focus_window(hwnd_now)
            self._move_window_to_next_monitor()
        except Exception:
            pass

        self.capture_stop_event.clear()
        self.capture_running = True
        trigger_name = self.capture_key_var.get().strip() if hasattr(self, "capture_key_var") else "Shift"
        self.capture_status_var.set(f"Capturando ({trigger_name})...")
        self._set_capture_button_state(True)

        def _worker():
            saved = 0
            key_was_down = False
            next_allowed_at = 0.0
            try:
                with mss.mss() as sct:
                    hwnd = self._find_window_by_pid(pid)
                    if hwnd:
                        self._focus_window(hwnd)
                    self._log_async(self.capture_log, f"\n[CAPTURE] PID={pid} | output={output_dir}\n")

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
                        key_down = self._is_capture_key_down()
                        if key_down and (not key_was_down) and now >= next_allowed_at:
                            shot = sct.grab(target)
                            image = Image.frombytes("RGB", shot.size, shot.rgb)
                            if w > 0 and h > 0:
                                image = image.resize((w, h), Image.Resampling.BILINEAR)
                            ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                            out_path = output_dir / f"metin2_{ts}_{self.capture_idx:06d}.jpg"
                            image.save(out_path, format="JPEG", quality=92)
                            self.capture_idx += 1
                            saved += 1
                            next_allowed_at = now + 0.18
                            self._log_async(self.capture_log, f"[CAPTURE] +1 -> {out_path.name}\n")

                        key_was_down = key_down
                        time.sleep(0.01)
            except Exception as exc:
                self.root.after(0, lambda: messagebox.showerror("Captura", f"Error en captura:\n{exc}"))
            finally:
                def _finish():
                    self.capture_running = False
                    self.capture_status_var.set(f"Captura detenida | imágenes: {saved}")
                    self._set_capture_button_state(False)
                self.root.after(0, _finish)

        self.capture_thread = threading.Thread(target=_worker, daemon=True)
        self.capture_thread.start()
        self.save_app_settings()

    def run_split_process(self, move: bool):
        cmd = [self._python_for_jobs(), "-X", "utf8", "-u", "scripts/split_dataset.py", "--root", "."]
        if move:
            cmd.append("--move")

        def _on_split_finish(code: int | None):
            ok = int(code or 0) == 0
            mode_txt = "move" if move else "copy"
            if ok:
                self.train_status_var.set("Split completado")
                self.update_info(f"Split {mode_txt} completado")
                messagebox.showinfo("Split", f"Split {mode_txt} completado correctamente.")
            else:
                self.train_status_var.set(f"Split falló (code={code})")
                messagebox.showerror("Split", "El split falló. Revisa el log en Entrenamiento.")

        self._start_job("split", cmd, self.train_log, self.train_status_var, on_finish=_on_split_finish)

    def start_train_process(self):
        running_train = "train" in self.running_jobs and self.running_jobs["train"].poll() is None
        if running_train:
            self.train_status_var.set("Deteniendo entrenamiento...")
            self.stop_job("train")
            return

        try:
            epochs = int(self.train_epochs_var.get().strip())
            imgsz = int(self.train_imgsz_var.get().strip())
            batch = int(self.train_batch_var.get().strip())
        except Exception as exc:
            messagebox.showerror("Entrenamiento", f"Parámetros inválidos: {exc}")
            return

        if not self._ensure_train_dataset_ready():
            return

        self.train_progress["value"] = 0
        self.train_progress_text_var.set("0%")
        self.train_total_epochs_current = max(1, epochs)
        self.train_started_at = time.time()
        self.train_eta_target_ts = None
        self.train_eta_last_epoch = 0
        self.train_status_var.set("Running | ETA estimando...")
        self._schedule_train_eta_tick()
        self._start_train_progress_animation()
        cmd = [
            self._python_for_jobs(),
            "-X",
            "utf8",
            "-u",
            "scripts/train_yolo.py",
            "--root",
            ".",
            "--model",
            self.train_model_var.get().strip() or "yolo26n.pt",
            "--epochs",
            str(max(1, epochs)),
            "--imgsz",
            str(max(64, imgsz)),
            "--batch",
            str(batch),
            "--project",
            self.train_project_var.get().strip() or "runs",
            "--name",
            self.train_name_var.get().strip() or "metin2_veta_mineral",
        ]
        self._set_train_button_state(True)

        def _on_train_finish(code):
            if int(code or 0) == 0:
                self.train_progress["value"] = 100
                self.train_progress_text_var.set("100%")
            self.train_total_epochs_current = None
            self.train_started_at = None
            self.train_eta_target_ts = None
            self.train_eta_last_epoch = 0
            self._cancel_train_eta_tick()
            self._cancel_train_progress_animation()
            self._set_train_button_state(False)

        self._start_job(
            "train",
            cmd,
            self.train_log,
            self.train_status_var,
            on_line=self._parse_train_line,
            on_finish=_on_train_finish,
        )

    def _count_images_in_folder(self, folder: Path) -> int:
        try:
            if not folder.exists():
                return 0
            return sum(1 for p in folder.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
        except Exception:
            return 0

    def _ensure_train_dataset_ready(self) -> bool:
        images_train = self.project_root / "data" / "images" / "train"
        images_val = self.project_root / "data" / "images" / "val"
        images_raw = self.project_root / "data" / "images" / "raw"
        labels_raw = self.project_root / "data" / "labels" / "raw"

        train_count = self._count_images_in_folder(images_train)
        val_count = self._count_images_in_folder(images_val)
        if train_count > 0 and val_count > 0:
            return True

        raw_count = self._count_images_in_folder(images_raw)
        try:
            label_count = sum(1 for p in labels_raw.iterdir() if p.is_file() and p.suffix.lower() == ".txt")
        except Exception:
            label_count = 0

        if raw_count <= 0 or label_count <= 0:
            messagebox.showerror(
                "Entrenamiento",
                "No hay dataset listo para entrenar.\nEtiqueta imágenes en la pestaña Etiquetado y vuelve a intentarlo.",
            )
            return False

        self._append_log(self.train_log, "\n[TRAIN] train/val vacío. Ejecutando split automático...\n")
        cmd = [sys.executable, "scripts/split_dataset.py", "--root", "."]
        run_kwargs = {
            "cwd": str(self.project_root),
            "capture_output": True,
            "text": True,
        }
        if os.name == "nt":
            run_kwargs["creationflags"] = CREATE_NO_WINDOW

        try:
            proc = subprocess.run(cmd, **run_kwargs)
        except Exception as exc:
            messagebox.showerror("Entrenamiento", f"No se pudo ejecutar split automático:\n{exc}")
            return False

        output = (proc.stdout or "") + (proc.stderr or "")
        if output.strip():
            self._append_log(self.train_log, output + ("\n" if not output.endswith("\n") else ""))

        if proc.returncode != 0:
            messagebox.showerror("Entrenamiento", "Falló el split automático. Revisa el log de entrenamiento.")
            return False

        train_count = self._count_images_in_folder(images_train)
        val_count = self._count_images_in_folder(images_val)
        if train_count <= 0 or val_count <= 0:
            messagebox.showerror("Entrenamiento", "El split automático no generó train/val válidos.")
            return False

        self._append_log(self.train_log, f"[TRAIN] Split automático OK. Train={train_count} | Val={val_count}\n")
        return True

    def _parse_train_line(self, line: str):
        matches = re.findall(r"\b(\d+)\s*/\s*(\d+)\b", line)
        if not matches:
            return

        try:
            selected = None
            expected = int(self.train_total_epochs_current) if self.train_total_epochs_current is not None else None
            for cur_txt, total_txt in matches:
                cur = int(cur_txt)
                total = int(total_txt)
                if expected is not None and total == expected:
                    selected = (cur, total)
                    break

            if selected is None:
                return

            cur, total = selected
            if total <= 0 or cur < 0:
                return

            pct = max(0.0, min(100.0, (cur / total) * 100.0))
            self.train_progress["value"] = pct
            self.train_progress_text_var.set(f"{pct:.0f}%")

            eta_txt = "estimando..."
            should_recalc_eta = (
                cur >= int(self.train_eta_min_epoch_for_calc)
                and (
                    self.train_eta_last_epoch <= 0
                    or (cur - self.train_eta_last_epoch) >= int(self.train_eta_recalc_every_epochs)
                    or cur >= total
                )
            )

            if self.train_started_at is not None and pct > 0.0 and should_recalc_eta:
                elapsed = max(0.0, time.time() - float(self.train_started_at))
                remaining_raw = max(0.0, elapsed * (100.0 - pct) / pct)
                if self.train_eta_target_ts is not None:
                    old_remaining = max(0.0, float(self.train_eta_target_ts) - time.time())
                    remaining = (old_remaining * 0.7) + (remaining_raw * 0.3)
                else:
                    remaining = remaining_raw
                self.train_eta_target_ts = time.time() + remaining
                self.train_eta_last_epoch = cur
                rem_seconds = int(round(remaining))
                if rem_seconds >= 3600:
                    h = rem_seconds // 3600
                    m = (rem_seconds % 3600) // 60
                    s = rem_seconds % 60
                    eta_txt = f"{h:02d}:{m:02d}:{s:02d}"
                else:
                    m = rem_seconds // 60
                    s = rem_seconds % 60
                    eta_txt = f"{m:02d}:{s:02d}"
            elif self.train_eta_target_ts is None:
                eta_txt = f"estimando... ({cur}/{max(1, self.train_eta_min_epoch_for_calc)} epochs)"
            else:
                rem = int(round(float(self.train_eta_target_ts) - time.time()))
                eta_txt = self._format_eta(rem)

            self.train_status_var.set(f"Running | ETA {eta_txt}")
        except Exception:
            pass

    def _format_eta(self, total_seconds: int) -> str:
        total_seconds = max(0, int(total_seconds))
        if total_seconds >= 3600:
            h = total_seconds // 3600
            m = (total_seconds % 3600) // 60
            s = total_seconds % 60
            return f"{h:02d}:{m:02d}:{s:02d}"
        m = total_seconds // 60
        s = total_seconds % 60
        return f"{m:02d}:{s:02d}"

    def _cancel_train_eta_tick(self):
        if self.train_eta_after_id is not None:
            try:
                self.root.after_cancel(self.train_eta_after_id)
            except Exception:
                pass
            self.train_eta_after_id = None

    def _cancel_train_progress_animation(self):
        if self.train_progress_anim_after_id is not None:
            try:
                self.root.after_cancel(self.train_progress_anim_after_id)
            except Exception:
                pass
            self.train_progress_anim_after_id = None

        try:
            style = ttk.Style(self.root)
            style.configure(
                "Train.Horizontal.TProgressbar",
                background=self.train_progress_base_color,
                lightcolor=self.train_progress_base_color,
                darkcolor=self.train_progress_base_color,
            )
        except Exception:
            pass

    def _start_train_progress_animation(self):
        self._cancel_train_progress_animation()
        self.train_progress_anim_phase = 0.0
        self.train_progress_anim_after_id = self.root.after(self.train_progress_anim_interval_ms, self._tick_train_progress_animation)

    def _blend_hex_color(self, c1: str, c2: str, t: float) -> str:
        t = max(0.0, min(1.0, float(t)))
        try:
            c1 = c1.lstrip("#")
            c2 = c2.lstrip("#")
            r1, g1, b1 = int(c1[0:2], 16), int(c1[2:4], 16), int(c1[4:6], 16)
            r2, g2, b2 = int(c2[0:2], 16), int(c2[2:4], 16), int(c2[4:6], 16)
            r = int(round(r1 + (r2 - r1) * t))
            g = int(round(g1 + (g2 - g1) * t))
            b = int(round(b1 + (b2 - b1) * t))
            return f"#{r:02x}{g:02x}{b:02x}"
        except Exception:
            return self.train_progress_base_color

    def _tick_train_progress_animation(self):
        self.train_progress_anim_after_id = None
        running_train = "train" in self.running_jobs and self.running_jobs["train"].poll() is None
        if not running_train:
            self._cancel_train_progress_animation()
            return

        try:
            self.train_progress_anim_phase = (self.train_progress_anim_phase + 0.20) % (2.0 * math.pi)
            eased = 0.5 - (0.5 * math.cos(self.train_progress_anim_phase))
            mix = 0.08 + (0.24 * eased)
            color = self._blend_hex_color(self.train_progress_base_color, self.train_progress_glow_color, mix)
            style = ttk.Style(self.root)
            style.configure(
                "Train.Horizontal.TProgressbar",
                background=color,
                lightcolor=color,
                darkcolor=color,
            )

            pct = int(round(float(self.train_progress["value"])))
            pct = max(0, min(100, pct))
            self.train_progress_text_var.set(f"{pct}%")
        except Exception:
            pass

        self.train_progress_anim_after_id = self.root.after(self.train_progress_anim_interval_ms, self._tick_train_progress_animation)

    def _schedule_train_eta_tick(self):
        self._cancel_train_eta_tick()
        self.train_eta_after_id = self.root.after(1000, self._update_train_eta_tick)

    def _update_train_eta_tick(self):
        self.train_eta_after_id = None
        running_train = "train" in self.running_jobs and self.running_jobs["train"].poll() is None
        if not running_train:
            return

        if self.train_eta_target_ts is not None:
            rem = int(round(float(self.train_eta_target_ts) - time.time()))
            self.train_status_var.set(f"Running | ETA {self._format_eta(rem)}")

        self.train_eta_after_id = self.root.after(1000, self._update_train_eta_tick)

    def start_live_process(self):
        if self.live_running:
            self.live_stop_event.set()
            return

        try:
            pid = self._pid_from_combo(self.live_proc_combo)
            weights = self.live_weights_var.get().strip()
        except Exception as exc:
            messagebox.showerror("Live", f"Parámetros inválidos: {exc}")
            return

        mode = self.live_mode_var.get().strip()
        weights_path = Path(weights)
        if not weights_path.exists():
            messagebox.showerror("Live", f"No existe modelo: {weights_path}")
            return

        try:
            if self.live_model is None or self.live_model_path != str(weights_path):
                self.live_model = YOLO(str(weights_path))
                self.live_model_path = str(weights_path)
        except Exception as exc:
            messagebox.showerror("Live", f"No se pudo cargar modelo:\n{exc}")
            return

        try:
            hwnd_now = self._find_window_by_pid(pid)
            if hwnd_now:
                self._focus_window(hwnd_now)
            self._move_window_to_next_monitor()
        except Exception:
            pass

        self.live_stop_event.clear()
        self.live_running = True
        self._set_live_button_state(True)
        self.live_status_var.set(f"Live {mode}: iniciando...")
        def _worker():
            try:
                with mss.mss() as sct:
                    hwnd = self._find_window_by_pid(pid)
                    if hwnd:
                        self._focus_window(hwnd)

                    while not self.live_stop_event.is_set():
                        loop_start = time.time()
                        conf = float(self.live_conf_current)
                        fps = float(self.live_fps_current)
                        frame_interval = 1.0 / max(1.0, fps)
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
                        frame = np.array(shot, dtype=np.uint8)[:, :, :3]
                        results = self.live_model.predict(source=frame, conf=max(0.01, min(0.99, conf)), verbose=False)
                        plotted = results[0].plot(labels=True, conf=True)

                        if not self.live_ui_update_pending:
                            self.live_ui_update_pending = True
                            self.root.after(0, lambda frm=plotted.copy(), md=mode: self._update_live_preview(frm, md))

                        sleep_for = frame_interval - (time.time() - loop_start)
                        if sleep_for > 0:
                            time.sleep(sleep_for)
            except Exception as exc:
                self.root.after(0, lambda: messagebox.showerror("Live", f"Error en preview live:\n{exc}"))
            finally:
                def _finish():
                    self.live_running = False
                    self._set_live_button_state(False)
                    self.live_status_var.set("Live detenido")
                self.root.after(0, _finish)

        self.live_thread = threading.Thread(target=_worker, daemon=True)
        self.live_thread.start()
        self.save_app_settings()

    def _update_live_preview(self, frame_bgr: np.ndarray, mode: str):
        try:
            rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            max_w = max(320, int(self.tab_live.winfo_width()) - 40)
            max_h = 420
            scale = min(max_w / max(1, w), max_h / max(1, h), 1.0)
            if scale < 1.0:
                nw = max(1, int(w * scale))
                nh = max(1, int(h * scale))
                rgb = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA)

            image = Image.fromarray(rgb)
            self.live_preview_img = ImageTk.PhotoImage(image)
            self.live_preview_label.configure(image=self.live_preview_img, text="")
            self.live_status_var.set(f"Live {mode}: activo")
        finally:
            self.live_ui_update_pending = False

    def _refresh_vram(self):
        try:
            selected_tab = str(self.main_notebook.select())
            should_poll = (
                selected_tab == str(self.tab_train)
                or ("train" in self.running_jobs and self.running_jobs["train"].poll() is None)
            )
        except Exception:
            should_poll = True

        if not should_poll:
            self.root.after(2500, self._refresh_vram)
            return
        if self.vram_refresh_inflight:
            self.root.after(1000, self._refresh_vram)
            return

        self.vram_refresh_inflight = True

        def _worker():
            text = "VRAM: n/a"
            vram_color = "#8ec5ff"
            sys_text = "CPU: n/a | Temp CPU: n/a | Temp GPU: n/a"
            sys_color = "#dbe5f3"
            gpu_temp = None

            def _color_by_ratio(ratio_pct: float) -> str:
                if ratio_pct >= 85.0:
                    return "#ff6b6b"
                if ratio_pct >= 50.0:
                    return "#ffb347"
                return "#31d67b"

            def _color_by_temp(temp_c: float | None, warn: float, danger: float) -> str:
                if temp_c is None:
                    return "#8ec5ff"
                if temp_c >= danger:
                    return "#ff6b6b"
                if temp_c >= warn:
                    return "#ffb347"
                return "#31d67b"

            def _extract_cpu_temp_c() -> float | None:
                try:
                    sensors = psutil.sensors_temperatures(fahrenheit=False)
                except Exception:
                    return None
                if not sensors:
                    return None

                preferred = (
                    "coretemp",
                    "k10temp",
                    "cpu_thermal",
                    "acpitz",
                )

                pools = []
                for key in preferred:
                    if key in sensors:
                        pools.append(sensors.get(key) or [])
                for key, values in sensors.items():
                    if key not in preferred:
                        pools.append(values or [])

                for entries in pools:
                    for entry in entries:
                        temp_val = getattr(entry, "current", None)
                        if temp_val is None:
                            continue
                        try:
                            t = float(temp_val)
                        except Exception:
                            continue
                        if -5.0 <= t <= 130.0:
                            return t
                return None

            try:
                check_kwargs = {
                    "text": True,
                    "stderr": subprocess.DEVNULL,
                    "timeout": 1.2,
                }
                if os.name == "nt":
                    check_kwargs["creationflags"] = CREATE_NO_WINDOW

                out = subprocess.check_output(
                    ["nvidia-smi", "--query-gpu=memory.used,memory.total,temperature.gpu", "--format=csv,noheader,nounits"],
                    **check_kwargs,
                ).strip()
                if out:
                    first = out.splitlines()[0].split(",")
                    used = float(first[0].strip())
                    total = float(first[1].strip())
                    pct = 0.0 if total <= 0 else (used / total) * 100.0
                    text = f"VRAM: {used:.0f}/{total:.0f} MB ({pct:.0f}%)"
                    vram_color = _color_by_ratio(pct)
                    if len(first) >= 3:
                        try:
                            gpu_temp = float(first[2].strip())
                        except Exception:
                            gpu_temp = None
            except Exception:
                pass

            try:
                cpu_pct = float(psutil.cpu_percent(interval=None))
                cpu_temp = _extract_cpu_temp_c()
                cpu_color = _color_by_ratio(cpu_pct)
                cpu_temp_color = _color_by_temp(cpu_temp, warn=70.0, danger=85.0)
                gpu_temp_color = _color_by_temp(gpu_temp, warn=75.0, danger=84.0)

                cpu_temp_txt = f"{cpu_temp:.0f}C" if cpu_temp is not None else "n/a"
                gpu_temp_txt = f"{gpu_temp:.0f}C" if gpu_temp is not None else "n/a"
                sys_text = f"CPU: {cpu_pct:.0f}% | Temp CPU: {cpu_temp_txt} | Temp GPU: {gpu_temp_txt}"
                # Escala de color global por el peor indicador del bloque de sistema.
                severity_rank = {
                    "#31d67b": 0,
                    "#8ec5ff": 0,
                    "#ffb347": 1,
                    "#ff6b6b": 2,
                }
                sys_color = max((cpu_color, cpu_temp_color, gpu_temp_color), key=lambda c: severity_rank.get(c, 0))
            except Exception:
                pass

            def _apply():
                self.vram_var.set(text)
                self.system_stats_var.set(sys_text)
                try:
                    self.vram_label.configure(foreground=vram_color)
                except Exception:
                    pass
                try:
                    self.system_stats_label.configure(foreground=sys_color)
                except Exception:
                    pass
                self.vram_refresh_inflight = False
                self.root.after(2000, self._refresh_vram)

            self.root.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def on_close(self):
        self._cancel_train_eta_tick()
        self._cancel_train_progress_animation()
        self.save_app_settings()
        if self.capture_running:
            self.capture_stop_event.set()
        if self.live_running:
            self.live_stop_event.set()
        for key in list(self.running_jobs.keys()):
            self.stop_job(key)
        self.root.destroy()

    def _set_initial_focus(self):
        try:
            self.main_notebook.focus_set()
        except Exception:
            pass

    def _load_classes(self):
        if not self.classes_file.exists():
            self.classes_file.write_text("veta_mineral\n", encoding="utf-8")
        classes = [x.strip() for x in self.classes_file.read_text(encoding="utf-8").splitlines() if x.strip()]
        return classes or ["veta_mineral"]

    def _load_app_settings(self) -> dict:
        if not self.settings_file.exists():
            return {}
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _apply_loaded_settings(self):
        try:
            geometry = str(self.settings.get("window_geometry", "")).strip()
            if geometry:
                m = re.match(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", geometry)
                if m:
                    w, h, x, y = [int(v) for v in m.groups()]
                    w = max(self.min_window_w, w)
                    h = max(self.min_window_h, h)
                    self.root.geometry(f"{w}x{h}+{x}+{y}")
                else:
                    self.root.geometry(geometry)
        except Exception:
            pass

    def _maximize_on_primary_screen(self):
        try:
            # Place the toplevel on the primary monitor origin before maximizing.
            sw = max(self.min_window_w, int(self.root.winfo_screenwidth()))
            sh = max(self.min_window_h, int(self.root.winfo_screenheight()))
            self.root.geometry(f"{sw}x{sh}+0+0")
            self.root.state("zoomed")
        except Exception:
            pass

        try:
            saved_tab = str(self.settings.get("active_tab", "")).strip().lower()
            tab_map = {
                "captura": self.tab_capture,
                "etiquetado": self.tab_labeler,
                "entrenamiento": self.tab_train,
                "visualizacion": self.tab_live,
                "visualización": self.tab_live,
                "ajustes": self.tab_settings,
            }
            if saved_tab in tab_map:
                self.main_notebook.select(tab_map[saved_tab])
        except Exception:
            pass

        try:
            saved_index = int(self.settings.get("image_index", 0))
            self.index = max(0, saved_index)
        except Exception:
            pass

        try:
            saved_class_idx = int(self.settings.get("class_idx", 0))
            if self.classes:
                self.class_idx = max(0, min(len(self.classes) - 1, saved_class_idx))
                self.class_choice_var.set(self.classes[self.class_idx])
                self.selected_box_class_var.set(self.classes[self.class_idx])
        except Exception:
            pass

    def save_classes_from_editor(self):
        raw = self.classes_text.get("1.0", tk.END)
        parsed = []
        for row in raw.splitlines():
            label = row.strip()
            if label:
                parsed.append(label)

        if not parsed:
            messagebox.showwarning("Etiquetas", "Debes indicar al menos una etiqueta.")
            return

        self.classes = parsed
        self.classes_file.write_text("\n".join(self.classes) + "\n", encoding="utf-8")
        self._sync_classes_widgets()
        self.redraw_boxes()
        self.save_app_settings()
        messagebox.showinfo("Etiquetas", "Etiquetas guardadas correctamente.")

    def _sync_classes_widgets(self):
        if not self.classes:
            self.classes = ["veta_mineral"]

        self.class_idx = max(0, min(self.class_idx, len(self.classes) - 1))
        self.class_combo["values"] = self.classes
        self.selected_box_class_combo["values"] = self.classes
        self.class_choice_var.set(self.classes[self.class_idx])
        self.selected_box_class_var.set(self.classes[self.class_idx])

        target = self.live_target_var.get().strip() if hasattr(self, "live_target_var") else ""
        if not target and hasattr(self, "live_target_var"):
            self.live_target_var.set(self.classes[0])

    def _current_tab_name(self) -> str:
        try:
            selected = str(self.main_notebook.select())
            if selected == str(self.tab_capture):
                return "captura"
            if selected == str(self.tab_labeler):
                return "etiquetado"
            if selected == str(self.tab_train):
                return "entrenamiento"
            if selected == str(self.tab_live):
                return "visualizacion"
            if selected == str(self.tab_settings):
                return "ajustes"
        except Exception:
            pass
        return "captura"

    def save_app_settings(self):
        data = {
            "window_geometry": self.root.geometry(),
            "active_tab": self._current_tab_name(),
            "images_dir": str(self.images_dir),
            "image_index": int(getattr(self, "index", 0)),
            "class_idx": int(getattr(self, "class_idx", 0)),
            "capture_output": self.capture_output_var.get().strip() if hasattr(self, "capture_output_var") else "",
            "capture_w": self.capture_w_var.get().strip() if hasattr(self, "capture_w_var") else "1280",
            "capture_h": self.capture_h_var.get().strip() if hasattr(self, "capture_h_var") else "720",
            "capture_key": self.capture_key_var.get().strip() if hasattr(self, "capture_key_var") else "Shift",
            "capture_process": self.capture_proc_combo.get().strip() if hasattr(self, "capture_proc_combo") else "",
            "train_model": self.train_model_var.get().strip() if hasattr(self, "train_model_var") else "yolo26n.pt",
            "train_epochs": self.train_epochs_var.get().strip() if hasattr(self, "train_epochs_var") else "80",
            "train_imgsz": self.train_imgsz_var.get().strip() if hasattr(self, "train_imgsz_var") else "1280",
            "train_batch": self.train_batch_var.get().strip() if hasattr(self, "train_batch_var") else "32",
            "train_project": self.train_project_var.get().strip() if hasattr(self, "train_project_var") else "runs",
            "train_name": self.train_name_var.get().strip() if hasattr(self, "train_name_var") else "metin2_veta_mineral",
            "live_mode": self.live_mode_var.get().strip() if hasattr(self, "live_mode_var") else "Detect",
            "live_weights": self.live_weights_var.get().strip() if hasattr(self, "live_weights_var") else "",
            "live_conf": self.live_conf_var.get().strip() if hasattr(self, "live_conf_var") else "0.30",
            "live_fps": self.live_fps_var.get().strip() if hasattr(self, "live_fps_var") else "12",
            "live_target": self.live_target_var.get().strip() if hasattr(self, "live_target_var") else "",
            "live_process": self.live_proc_combo.get().strip() if hasattr(self, "live_proc_combo") else "",
            "auto_model": self.auto_model_var.get().strip() if hasattr(self, "auto_model_var") else "",
            "auto_conf": self.auto_conf_var.get().strip() if hasattr(self, "auto_conf_var") else "0.30",
        }
        try:
            self.settings_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            self.settings = data
        except Exception:
            pass

    def _load_images(self):
        if not self.images_dir.exists() or not self.images_dir.is_dir():
            return []
        return [p for p in sorted(self.images_dir.iterdir()) if p.suffix.lower() in IMAGE_EXTS]

    def _find_default_auto_model(self) -> str:
        for name in ["yolo26n.pt", "yolov8n.pt"]:
            path = self.project_root / name
            if path.exists():
                return str(path)
        runs_root = self.project_root / "runs"
        if runs_root.exists():
            best_weights = sorted(runs_root.rglob("best.pt"), key=lambda p: p.stat().st_mtime, reverse=True)
            if best_weights:
                return str(best_weights[0])
        return "yolo26n.pt"

    def pick_auto_model(self):
        selected = filedialog.askopenfilename(
            title="Seleccionar modelo YOLO",
            initialdir=str(self.project_root),
            filetypes=[("PyTorch weights", "*.pt"), ("Todos", "*.*")],
        )
        if selected:
            self.auto_model_var.set(selected)

    def open_images_folder(self):
        self.images_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(self.images_dir))
        except Exception:
            filedialog.askopenfilename(initialdir=str(self.images_dir), title="Carpeta de imágenes raw")

    def pick_images_folder(self):
        selected = filedialog.askdirectory(
            title="Seleccionar carpeta de imágenes para etiquetar",
            initialdir=str(self.images_dir if self.images_dir.exists() else self.project_root),
        )
        if not selected:
            return
        self.images_dir = Path(selected)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.index = 0
        self.reload_images()

    def reload_images(self):
        self.image_paths = self._load_images()
        if not self.image_paths:
            self.canvas.delete("all")
            self.boxes = []
            self.selected_box_idx = None
            self.update_boxes_list()
            self.update_info("Sin imágenes")
            return
        self.index = min(self.index, len(self.image_paths) - 1)
        self._load_current_image()

    def current_image_path(self) -> Path:
        return self.image_paths[self.index]

    def current_label_path(self) -> Path:
        return self.labels_dir / f"{self.current_image_path().stem}.txt"

    def on_current_class_changed(self, _event=None):
        selected_name = self.class_choice_var.get().strip()
        if selected_name in self.classes:
            self.class_idx = self.classes.index(selected_name)
            self.redraw_boxes()

    def set_class(self, idx: int):
        if 0 <= idx < len(self.classes):
            self.class_idx = idx
            self.class_choice_var.set(self.classes[idx])
            self.redraw_boxes()

    def next_class(self):
        self.set_class((self.class_idx + 1) % len(self.classes))

    def _load_current_image(self):
        path = self.current_image_path()
        self.orig_image = Image.open(path).convert("RGB")
        self.orig_w, self.orig_h = self.orig_image.size
        self.zoom_factor = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        self._clear_render_cache()

        self.boxes = self._load_labels_from_file()
        self.selected_box_idx = None
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.edit_start_snapshot = None
        self.edit_start_selected = None
        self.root.update_idletasks()
        self._render_image(reset_view=True)
        self.update_info()

    def on_canvas_configure(self, _event=None):
        if self.orig_image is None:
            return
        if not self._is_labeler_tab_active():
            return
        if self.canvas_resize_after_id is not None:
            try:
                self.root.after_cancel(self.canvas_resize_after_id)
            except Exception:
                pass

        def _rerender_on_resize():
            self.canvas_resize_after_id = None
            self._render_image(reset_view=False, quick=True)
            self.root.after(80, self._schedule_high_quality_render)

        self.canvas_resize_after_id = self.root.after(self.canvas_resize_debounce_ms, _rerender_on_resize)

    def _snapshot_state(self):
        return [tuple(box) for box in self.boxes], self.selected_box_idx

    def _restore_state(self, state_boxes, state_selected):
        self.boxes = [tuple(box) for box in state_boxes]
        if state_selected is None:
            self.selected_box_idx = None
        elif 0 <= state_selected < len(self.boxes):
            self.selected_box_idx = int(state_selected)
        else:
            self.selected_box_idx = len(self.boxes) - 1 if self.boxes else None
        self.redraw_boxes(refresh_list=False, refresh_info=False)

    def _push_undo_snapshot(self, state_boxes, state_selected):
        self.undo_stack.append(([tuple(box) for box in state_boxes], state_selected))
        if len(self.undo_stack) > self.max_history:
            self.undo_stack.pop(0)
        self.redo_stack.clear()

    def on_undo_shortcut(self, _event=None):
        self.undo()
        return "break"

    def on_redo_shortcut(self, _event=None):
        self.redo()
        return "break"

    def undo(self):
        if not self.undo_stack:
            return
        current_boxes, current_selected = self._snapshot_state()
        self.redo_stack.append((current_boxes, current_selected))
        prev_boxes, prev_selected = self.undo_stack.pop()
        self._restore_state(prev_boxes, prev_selected)
        self.update_info("Deshacer")

    def redo(self):
        if not self.redo_stack:
            return
        current_boxes, current_selected = self._snapshot_state()
        self.undo_stack.append((current_boxes, current_selected))
        next_boxes, next_selected = self.redo_stack.pop()
        self._restore_state(next_boxes, next_selected)
        self.update_info("Rehacer")

    def _clear_render_cache(self):
        self.render_cache.clear()
        if self.hq_render_after_id is not None:
            try:
                self.root.after_cancel(self.hq_render_after_id)
            except Exception:
                pass
            self.hq_render_after_id = None

    def _get_cached_or_rendered_image(self, width: int, height: int, quick: bool):
        if quick:
            return ImageTk.PhotoImage(self.orig_image.resize((width, height), Image.Resampling.BILINEAR))

        if self.max_render_cache <= 0:
            return ImageTk.PhotoImage(self.orig_image.resize((width, height), Image.Resampling.LANCZOS))

        key = (width, height)
        cached = self.render_cache.get(key)
        if cached is not None:
            self.render_cache.move_to_end(key)
            return cached

        rendered = ImageTk.PhotoImage(self.orig_image.resize((width, height), Image.Resampling.LANCZOS))
        self.render_cache[key] = rendered
        self.render_cache.move_to_end(key)
        while len(self.render_cache) > self.max_render_cache:
            self.render_cache.popitem(last=False)
        return rendered

    def _schedule_high_quality_render(self):
        if not self._is_labeler_tab_active():
            return
        if self.hq_render_after_id is not None:
            try:
                self.root.after_cancel(self.hq_render_after_id)
            except Exception:
                pass

        def _do_hq_render():
            self.hq_render_after_id = None
            self._render_image(reset_view=False, quick=False)

        self.hq_render_after_id = self.root.after(self.hq_render_delay_ms, _do_hq_render)

    def _render_image(self, reset_view: bool = False, quick: bool = False):
        if self.orig_image is None:
            return

        canvas_w = self.canvas.winfo_width()
        canvas_h = self.canvas.winfo_height()
        if canvas_w <= 1:
            canvas_w = self.display_w
        if canvas_h <= 1:
            canvas_h = self.display_h

        fit_scale = min(canvas_w / max(1, self.orig_w), canvas_h / max(1, self.orig_h))
        self.base_scale = min(1.0, fit_scale)
        render_scale = self.base_scale * self.zoom_factor

        self.view_w = max(1, int(round(self.orig_w * render_scale)))
        self.view_h = max(1, int(round(self.orig_h * render_scale)))

        self.scale_x = self.view_w / max(1, self.orig_w)
        self.scale_y = self.view_h / max(1, self.orig_h)

        if reset_view:
            self.pan_x = 0.0
            self.pan_y = 0.0

        max_pan_x = max(0.0, float(self.view_w - canvas_w))
        max_pan_y = max(0.0, float(self.view_h - canvas_h))
        self.pan_x = max(0.0, min(max_pan_x, self.pan_x))
        self.pan_y = max(0.0, min(max_pan_y, self.pan_y))
        self.viewport_offset_x = max(0.0, (float(canvas_w) - float(self.view_w)) / 2.0)
        self.viewport_offset_y = max(0.0, (float(canvas_h) - float(self.view_h)) / 2.0)

        ox1 = self.pan_x / max(1e-9, self.scale_x)
        oy1 = self.pan_y / max(1e-9, self.scale_y)
        ox2 = min(float(self.orig_w), (self.pan_x + canvas_w) / max(1e-9, self.scale_x))
        oy2 = min(float(self.orig_h), (self.pan_y + canvas_h) / max(1e-9, self.scale_y))

        crop_ox1 = int(max(0, min(self.orig_w - 1, int(ox1))))
        crop_oy1 = int(max(0, min(self.orig_h - 1, int(oy1))))
        crop_ox2 = int(max(crop_ox1 + 1, min(self.orig_w, int(np.ceil(ox2)))))
        crop_oy2 = int(max(crop_oy1 + 1, min(self.orig_h, int(np.ceil(oy2)))))

        cropped = self.orig_image.crop((crop_ox1, crop_oy1, crop_ox2, crop_oy2))
        target_w = max(1, int(round((crop_ox2 - crop_ox1) * self.scale_x)))
        target_h = max(1, int(round((crop_oy2 - crop_oy1) * self.scale_y)))
        resample = Image.Resampling.BILINEAR if quick else Image.Resampling.LANCZOS
        self.tk_img = ImageTk.PhotoImage(cropped.resize((target_w, target_h), resample))

        draw_x = int(round(crop_ox1 * self.scale_x - self.pan_x + self.viewport_offset_x))
        draw_y = int(round(crop_oy1 * self.scale_y - self.pan_y + self.viewport_offset_y))

        self.canvas.delete("all")
        self.canvas.create_image(draw_x, draw_y, anchor=tk.NW, image=self.tk_img, tags="img")

        self.redraw_boxes()

    def _load_labels_from_file(self):
        labels = []
        lbl_path = self.current_label_path()
        if not lbl_path.exists():
            return labels
        for line in lbl_path.read_text(encoding="utf-8").splitlines():
            parts = line.strip().split()
            if len(parts) != 5:
                continue
            cls, cx, cy, w, h = parts
            cls_idx = int(float(cls))
            cx = float(cx) * self.orig_w
            cy = float(cy) * self.orig_h
            bw = float(w) * self.orig_w
            bh = float(h) * self.orig_h
            x1 = cx - bw / 2
            y1 = cy - bh / 2
            x2 = cx + bw / 2
            y2 = cy + bh / 2
            labels.append((cls_idx, x1, y1, x2, y2))
        return labels

    def update_info(self, override: str | None = None):
        if override is not None:
            self.info_var.set(override)
            return
        if not self.image_paths:
            self.info_var.set("Sin imágenes")
            return
        p = self.current_image_path()
        selected_txt = "-" if self.selected_box_idx is None else str(self.selected_box_idx + 1)
        self.info_var.set(
            f"[{self.index + 1}/{len(self.image_paths)}] {p.name} | cajas: {len(self.boxes)} | "
            f"seleccionada: {selected_txt} | zoom: {int(self.zoom_factor * 100)}%"
        )

    def update_boxes_list(self):
        self.boxes_list.delete(0, tk.END)
        for idx, (cls_idx, x1, y1, x2, y2) in enumerate(self.boxes):
            class_name = self.classes[cls_idx] if 0 <= cls_idx < len(self.classes) else str(cls_idx)
            text = f"#{idx + 1:03d} | {class_name} | ({int(x1)},{int(y1)})-({int(x2)},{int(y2)})"
            self.boxes_list.insert(tk.END, text)
        if self.selected_box_idx is not None and 0 <= self.selected_box_idx < len(self.boxes):
            self.boxes_list.selection_set(self.selected_box_idx)
            self.boxes_list.see(self.selected_box_idx)
            sel_class_idx = int(self.boxes[self.selected_box_idx][0])
            if 0 <= sel_class_idx < len(self.classes):
                self.selected_box_class_var.set(self.classes[sel_class_idx])

    def redraw_boxes(self, refresh_list: bool = True, refresh_info: bool = True):
        self.canvas.delete("box")
        for idx, (cls_idx, x1, y1, x2, y2) in enumerate(self.boxes):
            sx1, sy1 = (
                x1 * self.scale_x - self.pan_x + self.viewport_offset_x,
                y1 * self.scale_y - self.pan_y + self.viewport_offset_y,
            )
            sx2, sy2 = (
                x2 * self.scale_x - self.pan_x + self.viewport_offset_x,
                y2 * self.scale_y - self.pan_y + self.viewport_offset_y,
            )

            canvas_w = max(1, self.canvas.winfo_width())
            canvas_h = max(1, self.canvas.winfo_height())
            if sx2 < 0 or sy2 < 0 or sx1 > canvas_w or sy1 > canvas_h:
                continue

            is_selected = idx == self.selected_box_idx
            if is_selected:
                color = "#42e8f4"
                width = 3
            else:
                color = "#31d67b" if cls_idx == self.class_idx else "#ffb347"
                width = 2

            self.canvas.create_rectangle(sx1, sy1, sx2, sy2, outline=color, width=width, tags="box")
            class_name = self.classes[cls_idx] if 0 <= cls_idx < len(self.classes) else str(cls_idx)
            self.canvas.create_text(sx1 + 4, sy1 + 4, text=f"{idx + 1}:{class_name}", fill=color, anchor=tk.NW, tags="box")

            if is_selected:
                hs = 4
                for hx, hy in [(sx1, sy1), (sx2, sy1), (sx1, sy2), (sx2, sy2)]:
                    self.canvas.create_rectangle(
                        hx - hs,
                        hy - hs,
                        hx + hs,
                        hy + hs,
                        fill="#42e8f4",
                        outline="#9ff6ff",
                        tags="box",
                    )

        if self.temp_box is not None:
            tx1, ty1, tx2, ty2 = self.temp_box
            cx1, cy1 = self._image_to_canvas_coords(tx1, ty1)
            cx2, cy2 = self._image_to_canvas_coords(tx2, ty2)
            self.canvas.create_rectangle(
                cx1,
                cy1,
                cx2,
                cy2,
                outline="#42e8f4",
                width=2,
                dash=(4, 2),
                tags="box",
            )

        if refresh_list:
            self.update_boxes_list()
        if refresh_info:
            self.update_info()

    def _select_box_by_point(self, sx: float, sy: float):
        idx = self._find_box_index_by_point(sx, sy)
        self.selected_box_idx = idx
        self.redraw_boxes()

    def _find_box_index_by_point(self, sx: float, sy: float) -> int | None:
        ox = sx / max(1e-9, self.scale_x)
        oy = sy / max(1e-9, self.scale_y)
        candidates = []
        for idx, (_cls_idx, x1, y1, x2, y2) in enumerate(self.boxes):
            if x1 <= ox <= x2 and y1 <= oy <= y2:
                area = max(1e-6, (x2 - x1) * (y2 - y1))
                candidates.append((area, idx))
        if not candidates:
            return None
        candidates.sort(key=lambda t: t[0])
        return candidates[0][1]

    def _screen_to_orig(self, sx: float, sy: float) -> tuple[float, float]:
        return sx / max(1e-9, self.scale_x), sy / max(1e-9, self.scale_y)

    def _orig_to_screen(self, ox: float, oy: float) -> tuple[float, float]:
        return ox * self.scale_x, oy * self.scale_y

    def _event_to_image_coords(self, event) -> tuple[float, float]:
        sx = float(event.x) - self.viewport_offset_x + self.pan_x
        sy = float(event.y) - self.viewport_offset_y + self.pan_y
        sx = max(0.0, min(sx, float(self.view_w)))
        sy = max(0.0, min(sy, float(self.view_h)))
        return sx, sy

    def _image_to_canvas_coords(self, sx: float, sy: float) -> tuple[float, float]:
        return (
            sx - self.pan_x + self.viewport_offset_x,
            sy - self.pan_y + self.viewport_offset_y,
        )

    def on_mouse_wheel(self, event):
        if self.orig_image is None:
            return "break"

        if hasattr(event, "delta") and event.delta != 0:
            direction = 1 if event.delta > 0 else -1
        elif getattr(event, "num", 0) == 4:
            direction = 1
        elif getattr(event, "num", 0) == 5:
            direction = -1
        else:
            return "break"

        step = 1.12
        old_zoom = self.zoom_factor
        new_zoom = min(self.max_zoom, old_zoom * step) if direction > 0 else max(self.min_zoom, old_zoom / step)
        if abs(new_zoom - old_zoom) < 1e-9:
            return "break"

        sx, sy = self._event_to_image_coords(event)
        ox, oy = self._screen_to_orig(sx, sy)

        canvas_w = max(1, self.canvas.winfo_width())
        canvas_h = max(1, self.canvas.winfo_height())

        fit_scale = min(canvas_w / max(1, self.orig_w), canvas_h / max(1, self.orig_h))
        base_scale = min(1.0, fit_scale)
        next_view_w = max(1, int(round(self.orig_w * base_scale * new_zoom)))
        next_view_h = max(1, int(round(self.orig_h * base_scale * new_zoom)))
        next_scale_x = next_view_w / max(1, self.orig_w)
        next_scale_y = next_view_h / max(1, self.orig_h)

        nsx = ox * next_scale_x
        nsy = oy * next_scale_y

        self.zoom_factor = new_zoom
        self.pan_x = nsx - (event.x - self.viewport_offset_x)
        self.pan_y = nsy - (event.y - self.viewport_offset_y)
        self.pan_x = max(0.0, min(max(0.0, float(next_view_w - canvas_w)), self.pan_x))
        self.pan_y = max(0.0, min(max(0.0, float(next_view_h - canvas_h)), self.pan_y))

        self._render_image(reset_view=False, quick=True)
        self._schedule_high_quality_render()

        return "break"

    def on_pan_start(self, event):
        if self.orig_image is None:
            return
        self.is_panning = True
        self.canvas.configure(cursor="fleur")
        self.pan_start_x = int(event.x)
        self.pan_start_y = int(event.y)
        self.pan_origin_x = self.pan_x
        self.pan_origin_y = self.pan_y

    def on_pan_move(self, event):
        if not self.is_panning:
            return
        dx = float(event.x - self.pan_start_x)
        dy = float(event.y - self.pan_start_y)
        canvas_w = max(1, self.canvas.winfo_width())
        canvas_h = max(1, self.canvas.winfo_height())
        max_pan_x = max(0.0, float(self.view_w - canvas_w))
        max_pan_y = max(0.0, float(self.view_h - canvas_h))
        self.pan_x = max(0.0, min(max_pan_x, self.pan_origin_x - dx))
        self.pan_y = max(0.0, min(max_pan_y, self.pan_origin_y - dy))
        self._render_image(reset_view=False, quick=True)

    def on_pan_end(self, _event):
        if not self.is_panning:
            return
        self.is_panning = False
        self.canvas.configure(cursor="")
        self._schedule_high_quality_render()

    def _point_in_selected_box(self, sx: float, sy: float) -> bool:
        if self.selected_box_idx is None or not (0 <= self.selected_box_idx < len(self.boxes)):
            return False
        _cls_idx, x1, y1, x2, y2 = self.boxes[self.selected_box_idx]
        ox, oy = self._screen_to_orig(sx, sy)
        return x1 <= ox <= x2 and y1 <= oy <= y2

    def _detect_resize_handle(self, sx: float, sy: float) -> str:
        if self.selected_box_idx is None or not (0 <= self.selected_box_idx < len(self.boxes)):
            return ""
        _cls_idx, x1, y1, x2, y2 = self.boxes[self.selected_box_idx]
        corners = {
            "nw": self._orig_to_screen(x1, y1),
            "ne": self._orig_to_screen(x2, y1),
            "sw": self._orig_to_screen(x1, y2),
            "se": self._orig_to_screen(x2, y2),
        }
        threshold = 10.0
        best = ""
        best_d2 = 10_000.0
        for key, (cx, cy) in corners.items():
            dx = sx - cx
            dy = sy - cy
            d2 = dx * dx + dy * dy
            if d2 <= (threshold * threshold) and d2 < best_d2:
                best = key
                best_d2 = d2
        return best

    def on_listbox_select(self, _event=None):
        sel = self.boxes_list.curselection()
        if not sel:
            return
        idx = int(sel[0])
        if 0 <= idx < len(self.boxes):
            self.selected_box_idx = idx
            self.redraw_boxes()

    def on_mouse_down(self, event):
        if self.orig_image is None:
            return
        self.start_x, self.start_y = self._event_to_image_coords(event)
        self.drag_distance = 0
        self.interaction_mode = "draw"
        self.resize_handle = ""

        handle = self._detect_resize_handle(self.start_x, self.start_y)
        if handle:
            self.edit_start_snapshot, self.edit_start_selected = self._snapshot_state()
            self.interaction_mode = "resize"
            self.resize_handle = handle
            return

        clicked_idx = self._find_box_index_by_point(self.start_x, self.start_y)
        if clicked_idx is not None and clicked_idx != self.selected_box_idx:
            self.selected_box_idx = clicked_idx
            self.redraw_boxes()

        if self._point_in_selected_box(self.start_x, self.start_y):
            self.edit_start_snapshot, self.edit_start_selected = self._snapshot_state()
            self.interaction_mode = "move"
            _cls_idx, x1, y1, _x2, _y2 = self.boxes[self.selected_box_idx]
            ox, oy = self._screen_to_orig(self.start_x, self.start_y)
            self.move_offset_x = ox - x1
            self.move_offset_y = oy - y1
            return

        self.temp_box = None

    def on_mouse_move(self, event):
        if self.start_x is None or self.start_y is None:
            return

        cur_x, cur_y = self._event_to_image_coords(event)

        if self.interaction_mode == "move" and self.selected_box_idx is not None and 0 <= self.selected_box_idx < len(self.boxes):
            cls_idx, x1, y1, x2, y2 = self.boxes[self.selected_box_idx]
            width = x2 - x1
            height = y2 - y1
            ox, oy = self._screen_to_orig(cur_x, cur_y)
            new_x1 = ox - self.move_offset_x
            new_y1 = oy - self.move_offset_y
            new_x1 = max(0.0, min(float(self.orig_w) - width, new_x1))
            new_y1 = max(0.0, min(float(self.orig_h) - height, new_y1))
            self.boxes[self.selected_box_idx] = (cls_idx, new_x1, new_y1, new_x1 + width, new_y1 + height)
            self.redraw_boxes(refresh_list=False, refresh_info=False)
            return

        if self.interaction_mode == "resize" and self.selected_box_idx is not None and 0 <= self.selected_box_idx < len(self.boxes):
            cls_idx, x1, y1, x2, y2 = self.boxes[self.selected_box_idx]
            ox, oy = self._screen_to_orig(cur_x, cur_y)
            min_w = 4.0
            min_h = 4.0

            if self.resize_handle == "nw":
                x1 = min(max(0.0, ox), x2 - min_w)
                y1 = min(max(0.0, oy), y2 - min_h)
            elif self.resize_handle == "ne":
                x2 = max(min(float(self.orig_w), ox), x1 + min_w)
                y1 = min(max(0.0, oy), y2 - min_h)
            elif self.resize_handle == "sw":
                x1 = min(max(0.0, ox), x2 - min_w)
                y2 = max(min(float(self.orig_h), oy), y1 + min_h)
            elif self.resize_handle == "se":
                x2 = max(min(float(self.orig_w), ox), x1 + min_w)
                y2 = max(min(float(self.orig_h), oy), y1 + min_h)

            self.boxes[self.selected_box_idx] = (cls_idx, x1, y1, x2, y2)
            self.redraw_boxes(refresh_list=False, refresh_info=False)
            return

        self.drag_distance = max(self.drag_distance, abs(cur_x - self.start_x) + abs(cur_y - self.start_y))
        self.temp_box = (self.start_x, self.start_y, cur_x, cur_y)
        self.redraw_boxes(refresh_list=False, refresh_info=False)

    def on_mouse_up(self, event):
        if self.start_x is None or self.start_y is None:
            return

        end_x, end_y = self._event_to_image_coords(event)

        x1, x2 = sorted([self.start_x, end_x])
        y1, y2 = sorted([self.start_y, end_y])

        if self.interaction_mode in {"move", "resize"}:
            if self.edit_start_snapshot is not None:
                if self.edit_start_snapshot != [tuple(box) for box in self.boxes]:
                    self._push_undo_snapshot(self.edit_start_snapshot, self.edit_start_selected)
            self.edit_start_snapshot = None
            self.edit_start_selected = None
            self.redraw_boxes()
            self.start_x = None
            self.start_y = None
            self.interaction_mode = ""
            self.resize_handle = ""
            self.update_info()
            return

        is_click = self.drag_distance < 8
        if is_click:
            self._select_box_by_point(end_x, end_y)
        else:
            if abs(x2 - x1) >= 6 and abs(y2 - y1) >= 6:
                before_boxes, before_selected = self._snapshot_state()
                ox1 = x1 / self.scale_x
                oy1 = y1 / self.scale_y
                ox2 = x2 / self.scale_x
                oy2 = y2 / self.scale_y
                self.boxes.append((self.class_idx, ox1, oy1, ox2, oy2))
                self.selected_box_idx = len(self.boxes) - 1
                self._push_undo_snapshot(before_boxes, before_selected)
            self.redraw_boxes()

        self.temp_box = None

        self.start_x = None
        self.start_y = None
        self.interaction_mode = ""
        self.resize_handle = ""

    def delete_last_box(self):
        if not self.boxes:
            return
        before_boxes, before_selected = self._snapshot_state()
        self.boxes.pop()
        if self.selected_box_idx is not None and self.selected_box_idx >= len(self.boxes):
            self.selected_box_idx = len(self.boxes) - 1 if self.boxes else None
        self._push_undo_snapshot(before_boxes, before_selected)
        self.redraw_boxes()

    def delete_current_image(self):
        if not self.image_paths:
            return

        img_path = self.current_image_path()
        lbl_path = self.current_label_path()
        if not messagebox.askyesno(
            "Borrar imagen",
            f"¿Eliminar imagen actual?\n\n{img_path.name}\n\nTambién se borrará su etiqueta asociada si existe.",
        ):
            return

        try:
            if lbl_path.exists():
                lbl_path.unlink()
            img_path.unlink()
        except Exception as exc:
            messagebox.showerror("Borrar imagen", f"No se pudo borrar:\n{exc}")
            return

        deleted_name = img_path.name
        self.image_paths = self._load_images()
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.edit_start_snapshot = None
        self.edit_start_selected = None

        if not self.image_paths:
            self.orig_image = None
            self.canvas.delete("all")
            self.boxes = []
            self.selected_box_idx = None
            self.update_boxes_list()
            self.update_info(f"Imagen borrada: {deleted_name} | Sin imágenes")
            return

        self.index = min(self.index, len(self.image_paths) - 1)
        self._load_current_image()
        self.update_info(f"Imagen borrada: {deleted_name}")

    def delete_selected_box(self):
        if self.selected_box_idx is None:
            return
        before_boxes, before_selected = self._snapshot_state()
        if 0 <= self.selected_box_idx < len(self.boxes):
            self.boxes.pop(self.selected_box_idx)
        if self.selected_box_idx >= len(self.boxes):
            self.selected_box_idx = len(self.boxes) - 1 if self.boxes else None
        self._push_undo_snapshot(before_boxes, before_selected)
        self.redraw_boxes()

    def clear_boxes(self):
        if not self.boxes:
            return
        if not messagebox.askyesno("Confirmar", "¿Borrar todas las cajas de esta imagen?"):
            return
        before_boxes, before_selected = self._snapshot_state()
        self.boxes = []
        self.selected_box_idx = None
        self._push_undo_snapshot(before_boxes, before_selected)
        self.redraw_boxes()

    def apply_class_to_selected(self):
        if self.selected_box_idx is None or not (0 <= self.selected_box_idx < len(self.boxes)):
            return
        class_name = self.selected_box_class_var.get().strip()
        if class_name not in self.classes:
            return
        cls_idx = self.classes.index(class_name)
        _old, x1, y1, x2, y2 = self.boxes[self.selected_box_idx]
        if int(_old) == int(cls_idx):
            return
        before_boxes, before_selected = self._snapshot_state()
        self.boxes[self.selected_box_idx] = (cls_idx, x1, y1, x2, y2)
        self._push_undo_snapshot(before_boxes, before_selected)
        self.redraw_boxes()

    def save_current_labels(self):
        if not self.image_paths:
            return
        rows = []
        for cls_idx, x1, y1, x2, y2 in self.boxes:
            x1 = max(0.0, min(float(self.orig_w), x1))
            x2 = max(0.0, min(float(self.orig_w), x2))
            y1 = max(0.0, min(float(self.orig_h), y1))
            y2 = max(0.0, min(float(self.orig_h), y2))
            bw = max(1e-6, x2 - x1)
            bh = max(1e-6, y2 - y1)
            cx = x1 + bw / 2.0
            cy = y1 + bh / 2.0
            rows.append(f"{int(cls_idx)} {cx / self.orig_w:.6f} {cy / self.orig_h:.6f} {bw / self.orig_w:.6f} {bh / self.orig_h:.6f}")
        self.current_label_path().write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
        self.update_info("Guardado")

    def _iou(self, box1, box2) -> float:
        _c1, x1a, y1a, x2a, y2a = box1
        _c2, x1b, y1b, x2b, y2b = box2
        inter_x1 = max(x1a, x1b)
        inter_y1 = max(y1a, y1b)
        inter_x2 = min(x2a, x2b)
        inter_y2 = min(y2a, y2b)
        iw = max(0.0, inter_x2 - inter_x1)
        ih = max(0.0, inter_y2 - inter_y1)
        inter = iw * ih
        if inter <= 0:
            return 0.0
        area_a = max(1e-6, (x2a - x1a) * (y2a - y1a))
        area_b = max(1e-6, (x2b - x1b) * (y2b - y1b))
        return inter / max(1e-6, area_a + area_b - inter)

    def _resolve_model_source(self) -> str | None:
        value = self.auto_model_var.get().strip()
        if not value:
            return None
        simple_name = Path(value).name.lower()
        if simple_name in {"yolo26n.pt", "yolov8n.pt"} and simple_name == value.lower():
            return value

        path = Path(value)
        if path.is_absolute() or ("/" in value) or ("\\" in value):
            resolved = path if path.is_absolute() else (self.project_root / path).resolve()
            if resolved.exists():
                return str(resolved)
            if simple_name in {"yolo26n.pt", "yolov8n.pt"}:
                return simple_name
            return str(resolved)

        return value

    def _is_explicit_file_source(self, source: str) -> bool:
        return ("/" in source) or ("\\" in source) or Path(source).is_absolute()

    def _parse_auto_conf(self) -> float:
        try:
            conf = float(self.auto_conf_var.get().strip())
        except Exception:
            conf = 0.30
        conf = max(0.01, min(0.99, conf))
        self.auto_conf_var.set(f"{conf:.2f}")
        return conf

    def _ensure_auto_model_loaded(self, model_source: str):
        if self.auto_model is None or self.auto_model_path != str(model_source):
            self.auto_model = YOLO(str(model_source))
            self.auto_model_path = str(model_source)

    def _person_model_candidates(self) -> list[str]:
        candidates = ["yolo16n.pt", "yolo26n.pt", "yolov8n.pt"]
        seen = set()
        ordered = []
        for item in candidates:
            key = item.strip().lower()
            if key and key not in seen:
                seen.add(key)
                ordered.append(item)
        return ordered

    def _try_load_first_available_model(self, candidates: list[str]) -> tuple[str | None, str | None]:
        last_error = None
        for source in candidates:
            if self._is_explicit_file_source(source) and not Path(source).exists():
                continue
            try:
                self._ensure_auto_model_loaded(source)
                return source, None
            except Exception as exc:
                last_error = str(exc)
        return None, last_error

    def _collect_boxes_for_target_ids(self, target_ids: set[int], conf: float) -> int:
        image_np = np.array(self.orig_image)
        results = self.auto_model.predict(source=image_np, conf=conf, verbose=False)
        result = results[0]
        if result.boxes is None or len(result.boxes) == 0:
            return 0

        added = 0
        for box in result.boxes:
            cls_id = int(box.cls[0].item())
            if cls_id not in target_ids:
                continue

            x1, y1, x2, y2 = [float(v) for v in box.xyxy[0].tolist()]
            x1 = max(0.0, min(float(self.orig_w), x1))
            x2 = max(0.0, min(float(self.orig_w), x2))
            y1 = max(0.0, min(float(self.orig_h), y1))
            y2 = max(0.0, min(float(self.orig_h), y2))
            if (x2 - x1) < 6 or (y2 - y1) < 6:
                continue

            new_box = (self.class_idx, x1, y1, x2, y2)
            duplicate = False
            for existing in self.boxes:
                if int(existing[0]) != self.class_idx:
                    continue
                if self._iou(new_box, existing) >= 0.90:
                    duplicate = True
                    break
            if not duplicate:
                self.boxes.append(new_box)
                added += 1

        return added

    def auto_label_current_class(self):
        if not self.image_paths or self.orig_image is None:
            return
        model_source = self._resolve_model_source()
        if model_source is None:
            messagebox.showerror("Auto-etiquetado", "Modelo no encontrado. Ajusta 'Modelo auto'.")
            return
        if self._is_explicit_file_source(model_source) and not Path(model_source).exists():
            messagebox.showerror("Auto-etiquetado", "Modelo no encontrado. Ajusta 'Modelo auto'.")
            return
        conf = self._parse_auto_conf()
        class_name = self.classes[self.class_idx].strip().lower()

        try:
            self._ensure_auto_model_loaded(model_source)
        except Exception as exc:
            messagebox.showerror("Auto-etiquetado", f"No se pudo cargar modelo:\n{exc}")
            return

        names = getattr(self.auto_model.model, "names", {})
        target_ids = [int(idx) for idx, name in names.items() if str(name).strip().lower() == class_name]
        if not target_ids:
            messagebox.showwarning("Auto-etiquetado", f"La clase '{self.classes[self.class_idx]}' no existe en el modelo actual.")
            return

        try:
            before_boxes, before_selected = self._snapshot_state()
            added = self._collect_boxes_for_target_ids(set(target_ids), conf)
        except Exception as exc:
            messagebox.showerror("Auto-etiquetado", f"Error en inferencia:\n{exc}")
            return

        if added == 0:
            self.update_info(f"Sin detecciones para {self.classes[self.class_idx]} con conf {conf:.2f}")
            return

        if self.boxes:
            self.selected_box_idx = len(self.boxes) - 1
        self._push_undo_snapshot(before_boxes, before_selected)
        self.redraw_boxes()
        self.update_info(f"Auto-etiquetado: añadidas {added} cajas para {self.classes[self.class_idx]}")

    def auto_label_person_to_current_class(self):
        if not self.image_paths or self.orig_image is None:
            return

        person_candidates = self._person_model_candidates()
        loaded_source, load_error = self._try_load_first_available_model(person_candidates)
        if loaded_source is None:
            detail = f"\nÚltimo error: {load_error}" if load_error else ""
            messagebox.showerror(
                "Auto PERSONA",
                f"No se pudo cargar ningún modelo para PERSONA ({', '.join(person_candidates)}).{detail}",
            )
            return

        conf = self._parse_auto_conf()

        names = getattr(self.auto_model.model, "names", {})
        person_ids = {
            int(idx)
            for idx, name in names.items()
            if str(name).strip().lower() in self.person_label_candidates
        }
        if not person_ids:
            messagebox.showwarning(
                "Auto PERSONA",
                "El modelo actual no tiene clase 'person/persona'. Usa un modelo general (ej: yolo16n.pt o yolo26n.pt).",
            )
            return

        try:
            before_boxes, before_selected = self._snapshot_state()
            added = self._collect_boxes_for_target_ids(person_ids, conf)
        except Exception as exc:
            messagebox.showerror("Auto PERSONA", f"Error en inferencia:\n{exc}")
            return

        if added == 0:
            self.update_info(f"Auto PERSONA: sin detecciones con conf {conf:.2f}")
            return

        if self.boxes:
            self.selected_box_idx = len(self.boxes) - 1
        self._push_undo_snapshot(before_boxes, before_selected)
        self.redraw_boxes()
        self.update_info(
            f"Auto PERSONA -> '{self.classes[self.class_idx]}': añadidas {added}"
        )

    def next_image(self):
        if not self.image_paths:
            return
        self.save_current_labels()
        self.index = (self.index + 1) % len(self.image_paths)
        self._load_current_image()

    def prev_image(self):
        if not self.image_paths:
            return
        self.save_current_labels()
        self.index = (self.index - 1) % len(self.image_paths)
        self._load_current_image()


def main() -> None:
    def _set_dpi_awareness_windows():
        if os.name != "nt":
            return
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            return
        except Exception:
            pass
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
            return
        except Exception:
            pass
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    def _is_admin() -> bool:
        if os.name != "nt":
            return True
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def _elevate_self() -> bool:
        if os.name != "nt":
            return True
        try:
            if getattr(sys, "frozen", False):
                executable = str(Path(sys.executable).resolve())
                params = " ".join(f'"{arg}"' for arg in sys.argv[1:])
            else:
                executable = sys.executable
                script = str(Path(__file__).resolve())
                params = " ".join([f'"{script}"'] + [f'"{arg}"' for arg in sys.argv[1:]])
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", executable, params, None, 1)
            return int(rc) > 32
        except Exception:
            return False

    if os.name == "nt" and not _is_admin():
        ok = _elevate_self()
        if not ok:
            print("No se pudo solicitar permisos de administrador o fue cancelado.")
        return

    _set_dpi_awareness_windows()

    if getattr(sys, "frozen", False):
        project_root = Path(sys.executable).resolve().parent
    else:
        project_root = Path(__file__).resolve().parents[1]
    root = tk.Tk()
    YoloLabelerApp(root, project_root)
    root.mainloop()


if __name__ == "__main__":
    main()
