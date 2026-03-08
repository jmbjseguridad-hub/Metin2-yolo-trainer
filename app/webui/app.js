let timerId = null;
let capturePollId = null;
let captureLogSeq = 0;
let clockTimerId = null;
let captureProcItems = [];
let captureProcValue = "";
let captureKeyValue = "Shift";
let confirmResolve = null;

function pctColor(value) {
  if (value == null || Number.isNaN(value)) return "#56a1ff";
  if (value >= 85) return "#ef5b5b";
  if (value >= 50) return "#f0ab3d";
  return "#2fd18b";
}

function setMeter(barId, pct) {
  const el = document.getElementById(barId);
  if (!el) return;
  const safe = Math.max(0, Math.min(100, Number(pct || 0)));
  el.style.width = `${safe}%`;
  el.style.background = pctColor(safe);
}

function setText(id, text) {
  const el = document.getElementById(id);
  if (el) el.textContent = text;
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function runBadge(hasBest) {
  if (hasBest) return '<span class="badge ok">best.pt</span>';
  return '<span class="badge">sin best.pt</span>';
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function closeConfirmModal() {
  const modal = document.getElementById("confirm-modal");
  if (modal) {
    modal.classList.remove("open");
    modal.setAttribute("aria-hidden", "true");
  }
}

function openConfirmModal(message) {
  const modal = document.getElementById("confirm-modal");
  const txt = document.getElementById("confirm-text");
  if (!modal || !txt) {
    return Promise.resolve(false);
  }

  txt.textContent = String(message || "Confirmar accion");
  modal.classList.add("open");
  modal.setAttribute("aria-hidden", "false");

  return new Promise((resolve) => {
    confirmResolve = resolve;
  });
}

function resolveConfirm(value) {
  if (typeof confirmResolve === "function") {
    const fn = confirmResolve;
    confirmResolve = null;
    closeConfirmModal();
    fn(!!value);
  } else {
    closeConfirmModal();
  }
}

function activateTab(tabName) {
  const target = String(tabName || "resumen");
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-tab") === target);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${target}`);
  });
}

function startClockTicker() {
  const tick = () => {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    setText("clock-now", `Hora: ${hh}:${mm}:${ss}`);
  };

  if (clockTimerId != null) {
    clearInterval(clockTimerId);
  }
  tick();
  clockTimerId = setInterval(tick, 1000);
}

async function refreshSnapshot() {
  if (!window.pywebview || !window.pywebview.api) {
    setText("status-text", "Esperando puente Python...");
    return;
  }

  try {
    const snap = await window.pywebview.api.get_snapshot();

    setText("cpu-val", `${snap.cpu_percent ?? "--"}%`);
    setText("ram-val", `${snap.ram_percent ?? "--"}%`);
    setText("cpu-temp", snap.cpu_temp_c == null ? "n/a" : `${snap.cpu_temp_c.toFixed(1)} C`);
    setMeter("cpu-bar", snap.cpu_percent);
    setMeter("ram-bar", snap.ram_percent);

    if (snap.gpu && snap.gpu.available) {
      setText("gpu-name", snap.gpu.name || "GPU");
      setText("gpu-util", `${snap.gpu.util_percent ?? "--"}%`);
      setText("gpu-vram", `${snap.gpu.mem_used_mb ?? "--"}/${snap.gpu.mem_total_mb ?? "--"} MB`);
      setText("gpu-temp", snap.gpu.temp_c == null ? "n/a" : `${snap.gpu.temp_c.toFixed(1)} C`);
      setMeter("gpu-util-bar", snap.gpu.util_percent);
      setMeter("gpu-vram-bar", snap.gpu.mem_percent);
    } else {
      setText("gpu-name", "nvidia-smi no disponible");
      setText("gpu-util", "n/a");
      setText("gpu-vram", "n/a");
      setText("gpu-temp", "n/a");
      setMeter("gpu-util-bar", 0);
      setMeter("gpu-vram-bar", 0);
    }

    setText("images-raw", String(snap.counts.images_raw ?? 0));
    setText("images-train", String(snap.counts.images_train ?? 0));
    setText("images-val", String(snap.counts.images_val ?? 0));
    setText("labels-raw", String(snap.counts.labels_raw ?? 0));
    setText("labels-train", String(snap.counts.labels_train ?? 0));
    setText("labels-val", String(snap.counts.labels_val ?? 0));

    const runs = Array.isArray(snap.runs) ? snap.runs : [];
    const runsNode = document.getElementById("runs-list");
    if (runsNode) {
      if (runs.length === 0) {
        runsNode.innerHTML = '<div class="run-item"><span>No hay runs aun</span><span class="badge">vacio</span></div>';
      } else {
        runsNode.innerHTML = runs
          .slice(0, 100)
          .map((r) => {
            const safeName = escapeHtml(r.name);
            const encodedName = encodeURIComponent(String(r.name || ""));
            return `<div class="run-item">
              <div class="run-main"><span class="run-name" title="${safeName}">${safeName}</span>${runBadge(!!r.has_best)}</div>
              <div class="run-actions"><button type="button" class="btn-run-delete" data-run-name="${encodedName}">Borrar</button></div>
            </div>`;
          })
          .join("");

        runsNode.querySelectorAll(".btn-run-delete[data-run-name]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const encoded = String(btn.getAttribute("data-run-name") || "").trim();
            const name = decodeURIComponent(encoded || "").trim();
            if (!name) return;
            const ok = await openConfirmModal(`Quieres borrar la run '${name}'? Esta accion no se puede deshacer.`);
            if (!ok) return;

            const row = btn.closest(".run-item");
            if (row) {
              row.classList.add("deleting");
            }
            try {
              const res = await window.pywebview.api.delete_run(name);
              if (!res?.ok) {
                if (row) {
                  row.classList.remove("deleting");
                }
                setText("status-text", `No se pudo borrar run: ${res?.error || "error"}`);
                return;
              }

              if (row) {
                row.classList.remove("deleting");
                row.classList.add("removing");
                await sleep(340);
              }

              setText("status-text", `Run borrada: ${name}`);
              await refreshSnapshot();
            } catch (err) {
              if (row) {
                row.classList.remove("deleting");
              }
              setText("status-text", `Error borrando run: ${String(err)}`);
            }
          });
        });
      }
    }

    setText("status-text", "Conectado con backend Python");
    setText("last-update", `Actualizacion: ${snap.time || "--:--:--"}`);
  } catch (err) {
    setText("status-text", `Error: ${String(err)}`);
  }
}

async function openFolder(key) {
  try {
    const res = await window.pywebview.api.open_folder(key);
    if (!res || !res.ok) {
      setText("status-text", `No se pudo abrir: ${res?.error || "error"}`);
      return;
    }
    setText("status-text", `Abierto: ${res.path}`);
  } catch (err) {
    setText("status-text", `No se pudo abrir carpeta: ${String(err)}`);
  }
}

async function openTkApp() {
  try {
    const res = await window.pywebview.api.open_tk_labeler();
    if (!res || !res.ok) {
      setText("status-text", `Error al abrir app actual: ${res?.error || "error"}`);
      return;
    }
    setText("status-text", "App Tkinter abierta en paralelo");
  } catch (err) {
    setText("status-text", `Error al abrir app: ${String(err)}`);
  }
}

function startPolling() {
  if (timerId != null) {
    clearInterval(timerId);
  }
  timerId = setInterval(refreshSnapshot, 2000);
}

function captureButtonSetRunning(running) {
  const btn = document.getElementById("btn-capture-toggle");
  if (!btn) return;
  btn.textContent = running ? "PARAR" : "INICIAR";
  btn.classList.toggle("btn-danger", !!running);
  btn.classList.toggle("btn-success", !running);
}

function closeAllDropdowns() {
  document.querySelectorAll(".dd.open").forEach((el) => el.classList.remove("open"));
}

function renderProcDropdown() {
  const btn = document.getElementById("capture-proc-btn");
  const menu = document.getElementById("capture-proc-menu");
  if (!btn || !menu) return;

  if (!Array.isArray(captureProcItems) || captureProcItems.length === 0) {
    captureProcValue = "";
    btn.textContent = "(sin procesos detectados)";
    menu.innerHTML = '<button type="button" class="dd-item">(sin procesos detectados)</button>';
    return;
  }

  if (!captureProcItems.some((x) => String(x.pid) === String(captureProcValue))) {
    captureProcValue = String(captureProcItems[0].pid);
  }

  const selected = captureProcItems.find((x) => String(x.pid) === String(captureProcValue));
  btn.textContent = selected ? `${selected.name} (${selected.pid})` : "(sin procesos detectados)";

  menu.innerHTML = captureProcItems
    .map((it) => {
      const active = String(it.pid) === String(captureProcValue) ? " active" : "";
      const label = `${it.name} (${it.pid})`;
      return `<button type="button" class="dd-item${active}" data-pid="${it.pid}">${label}</button>`;
    })
    .join("");

  menu.querySelectorAll(".dd-item[data-pid]").forEach((node) => {
    node.addEventListener("click", () => {
      captureProcValue = String(node.getAttribute("data-pid") || "");
      renderProcDropdown();
      closeAllDropdowns();
    });
  });
}

function renderKeyDropdown() {
  const btn = document.getElementById("capture-key-btn");
  const menu = document.getElementById("capture-key-menu");
  if (!btn || !menu) return;

  const keys = ["Shift", "Alt", "Ctrl", "Space"];
  if (!keys.includes(captureKeyValue)) {
    captureKeyValue = "Shift";
  }
  btn.textContent = captureKeyValue;

  menu.innerHTML = keys
    .map((k) => `<button type="button" class="dd-item${k === captureKeyValue ? " active" : ""}" data-key="${k}">${k}</button>`)
    .join("");

  menu.querySelectorAll(".dd-item[data-key]").forEach((node) => {
    node.addEventListener("click", () => {
      captureKeyValue = String(node.getAttribute("data-key") || "Shift");
      renderKeyDropdown();
      closeAllDropdowns();
    });
  });
}

function appendCaptureLog(text) {
  const log = document.getElementById("capture-log");
  if (!log) return;
  log.textContent += String(text || "");
  if (log.textContent.length > 45000) {
    log.textContent = log.textContent.slice(-30000);
  }
  log.scrollTop = log.scrollHeight;
}

async function refreshProcessList() {
  if (!window.pywebview?.api) return;

  const prev = captureProcValue;
  try {
    const res = await window.pywebview.api.list_game_processes();
    const items = Array.isArray(res?.items) ? res.items : [];
    if (!res?.ok || items.length === 0) {
      captureProcItems = [];
      captureProcValue = "";
      renderProcDropdown();
      return;
    }

    captureProcItems = items;
    captureProcValue = prev && items.some((it) => String(it.pid) === String(prev)) ? String(prev) : String(items[0].pid);
    renderProcDropdown();
  } catch (err) {
    setText("status-text", `Error listando procesos: ${String(err)}`);
  }
}

async function captureToggle() {
  if (!window.pywebview?.api) return;
  try {
    const state = await window.pywebview.api.get_capture_state();
    if (state?.running) {
      await window.pywebview.api.stop_capture();
      setText("status-text", "Deteniendo captura...");
      return;
    }

    const pid = Number(captureProcValue || 0);
    const width = Number(document.getElementById("capture-width")?.value || 1280);
    const height = Number(document.getElementById("capture-height")?.value || 720);
    const key = String(captureKeyValue || "Shift");
    const output_dir = String(document.getElementById("capture-output")?.value || "").trim();

    const res = await window.pywebview.api.start_capture({
      pid,
      width,
      height,
      key,
      output_dir,
    });
    if (!res?.ok) {
      setText("status-text", `No se pudo iniciar captura: ${res?.error || "error"}`);
      return;
    }
    setText("status-text", "Captura iniciada");
  } catch (err) {
    setText("status-text", `Error captura: ${String(err)}`);
  }
}

async function pollCapture() {
  if (!window.pywebview?.api) return;
  try {
    const res = await window.pywebview.api.poll_capture_log(captureLogSeq);
    if (!res?.ok) return;

    const lines = Array.isArray(res.lines) ? res.lines : [];
    lines.forEach((item) => {
      appendCaptureLog(item.line || "");
    });
    captureLogSeq = Number(res.next_seq || captureLogSeq || 0);

    setText("capture-status", res.status || "Idle");
    setText("capture-saved", `Imagenes: ${res.saved ?? 0}`);
    captureButtonSetRunning(!!res.running);
  } catch (err) {
    setText("status-text", `Error polling captura: ${String(err)}`);
  }
}

function startCapturePolling() {
  if (capturePollId != null) {
    clearInterval(capturePollId);
  }
  capturePollId = setInterval(pollCapture, 350);
}

window.addEventListener("pywebviewready", async () => {
  document.getElementById("btn-refresh")?.addEventListener("click", refreshSnapshot);
  document.getElementById("btn-open-tk")?.addEventListener("click", openTkApp);
  document.getElementById("btn-refresh-procs")?.addEventListener("click", refreshProcessList);
  document.getElementById("btn-capture-toggle")?.addEventListener("click", captureToggle);
  document.getElementById("btn-open-capture-folder")?.addEventListener("click", () => openFolder("images_raw"));

  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => activateTab(btn.getAttribute("data-tab")));
  });

  document.querySelectorAll("[data-open]").forEach((btn) => {
    btn.addEventListener("click", () => openFolder(btn.getAttribute("data-open")));
  });

  document.querySelectorAll(".dd-btn").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const parent = btn.closest(".dd");
      if (!parent) return;
      const isOpen = parent.classList.contains("open");
      closeAllDropdowns();
      if (!isOpen) {
        parent.classList.add("open");
      }
    });
  });

  document.addEventListener("click", () => closeAllDropdowns());
  document.getElementById("confirm-cancel")?.addEventListener("click", () => resolveConfirm(false));
  document.getElementById("confirm-accept")?.addEventListener("click", () => resolveConfirm(true));
  document.getElementById("confirm-modal")?.addEventListener("click", (ev) => {
    if (ev.target && ev.target.id === "confirm-modal") {
      resolveConfirm(false);
    }
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      resolveConfirm(false);
    }
  });
  renderKeyDropdown();

  activateTab("resumen");
  startClockTicker();
  await refreshProcessList();
  await refreshSnapshot();
  await pollCapture();
  startPolling();
  startCapturePolling();
});
