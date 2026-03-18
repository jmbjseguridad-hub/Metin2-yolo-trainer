let timerId = null;
let capturePollId = null;
let trainPollId = null;
let clockTimerId = null;

let captureLogSeq = 0;
let trainLogSeq = 0;

let captureProcItems = [];
let captureProcValue = "";
let captureKeyValue = "Shift";

let labelImageItems = [];
let labelImageValue = "";

let confirmResolve = null;
let runsLastSignature = "";
let runsRenderPauseUntil = 0;

let labelCanvasImage = null;
let labelCanvasBoxes = [];
let labelCanvasDrawing = null;
let labelCanvasSelectedClass = 0;
let labelCanvasSelectedBox = -1;
let labelCanvasView = { zoom: 1, panX: 0, panY: 0 };
let labelCanvasRender = { drawScale: 1, originX: 0, originY: 0, cw: 1, ch: 1, iw: 1, ih: 1 };
let labelCanvasPan = null;

let vizCanvasImage = null;
let vizCanvasBoxes = [];
let vizLiveEnabled = false;
let vizLiveTimerId = null;
let vizStreamSeq = 0;
let vizProcItems = [];
let vizProcValue = "";
let vizPollBusy = false;
let vizAutoModelPath = "";

let labelCanvasEdit = null;
let labelUndoStack = [];
let labelRedoStack = [];
let labelCanvasHoverBox = -1;
let labelCanvasHoverHandle = "";
let labelNavBusy = false;
let labelLoadToken = 0;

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

function pctColor(value) {
  if (value == null || Number.isNaN(value)) return "#56a1ff";
  if (value >= 85) return "#ef5b5b";
  if (value >= 50) return "#f0ab3d";
  return "#2fd18b";
}

function progressColor(value) {
  if (value == null || Number.isNaN(value)) return "#56a1ff";
  if (value >= 100) return "#2fd18b";
  if (value >= 70) return "#39d98a";
  if (value >= 35) return "#4ab6ff";
  return "#56a1ff";
}

function setMeter(barId, pct, mode = "alert") {
  const el = document.getElementById(barId);
  if (!el) return;
  const safe = Math.max(0, Math.min(100, Number(pct || 0)));
  el.style.width = `${safe}%`;
  el.style.background = mode === "progress" ? progressColor(safe) : pctColor(safe);
}

function runBadge(hasBest) {
  if (hasBest) return '<span class="badge ok">best.pt</span>';
  return '<span class="badge">sin best.pt</span>';
}

function buildRunsSignature(runs) {
  if (!Array.isArray(runs) || runs.length === 0) return "empty";
  return runs.map((r) => `${String(r.name || "")}:${r.has_best ? 1 : 0}`).join("|");
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function clamp01(v) {
  const n = Number(v);
  if (Number.isNaN(n)) return 0;
  return Math.max(0, Math.min(1, n));
}

function parseYoloText(text) {
  const rows = [];
  String(text || "").split(/\r?\n/).forEach((raw) => {
    const line = raw.trim();
    if (!line) return;
    const p = line.split(/\s+/);
    if (p.length < 5) return;
    const class_id = Math.max(0, Math.floor(Number(p[0]) || 0));
    const x = clamp01(p[1]);
    const y = clamp01(p[2]);
    const w = clamp01(p[3]);
    const h = clamp01(p[4]);
    if (w <= 0 || h <= 0) return;
    rows.push({ class_id, x, y, w, h });
  });
  return rows;
}

function yoloTextFromBoxes(boxes) {
  return (boxes || [])
    .map((b) => {
      const cls = Math.max(0, Math.floor(Number(b.class_id) || 0));
      const x = clamp01(b.x).toFixed(6);
      const y = clamp01(b.y).toFixed(6);
      const w = clamp01(b.w).toFixed(6);
      const h = clamp01(b.h).toFixed(6);
      return `${cls} ${x} ${y} ${w} ${h}`;
    })
    .join("\n");
}

function resolveClassName(classId, classes) {
  const idx = Math.max(0, Math.floor(Number(classId) || 0));
  if (!Array.isArray(classes)) return String(idx);
  return String(classes[idx] || idx);
}

function normBoxFromPoints(x0, y0, x1, y1) {
  const left = Math.min(x0, x1);
  const right = Math.max(x0, x1);
  const top = Math.min(y0, y1);
  const bottom = Math.max(y0, y1);
  const w = right - left;
  const h = bottom - top;
  if (w < 0.004 || h < 0.004) return null;
  return {
    class_id: Math.max(0, Math.floor(Number(labelCanvasSelectedClass) || 0)),
    x: left + w / 2,
    y: top + h / 2,
    w,
    h,
  };
}

function getCanvasCtx(canvasId) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return null;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  return { canvas, ctx };
}

function setCanvasEmpty(canvasId, message) {
  const pair = getCanvasCtx(canvasId);
  if (!pair) return;
  const { canvas, ctx } = pair;
  canvas.width = 1200;
  canvas.height = 700;
  ctx.fillStyle = "#0a1629";
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.fillStyle = "#8ea7c8";
  ctx.font = "16px Segoe UI";
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText(String(message || "Sin imagen"), canvas.width / 2, canvas.height / 2);
}

function drawBoxesOnCanvas(canvasId, imageObj, boxes, classes, draftBox) {
  const pair = getCanvasCtx(canvasId);
  if (!pair) return;
  const { canvas, ctx } = pair;

  if (!imageObj) {
    setCanvasEmpty(canvasId, "Sin imagen");
    return;
  }

  canvas.width = Math.max(1, Number(imageObj.width || 1));
  canvas.height = Math.max(1, Number(imageObj.height || 1));
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(imageObj, 0, 0, canvas.width, canvas.height);

  const all = Array.isArray(boxes) ? boxes.slice() : [];
  if (draftBox) all.push(draftBox);

  all.forEach((b, idx) => {
    const x = (b.x - b.w / 2) * canvas.width;
    const y = (b.y - b.h / 2) * canvas.height;
    const w = b.w * canvas.width;
    const h = b.h * canvas.height;
    const isDraft = idx === all.length - 1 && !!draftBox;

    ctx.lineWidth = isDraft ? 2 : 2.5;
    ctx.strokeStyle = isDraft ? "#ffd873" : "#2fd18b";
    ctx.fillStyle = isDraft ? "rgba(255,216,115,0.16)" : "rgba(47,209,139,0.16)";
    ctx.fillRect(x, y, w, h);
    ctx.strokeRect(x, y, w, h);

    const className = resolveClassName(b.class_id, classes);
    const tag = `${className} [${Math.max(0, Number(b.class_id) || 0)}]`;
    ctx.font = "12px Segoe UI";
    const tw = Math.ceil(ctx.measureText(tag).width) + 10;
    const tx = Math.max(0, x);
    const ty = Math.max(0, y - 18);
    ctx.fillStyle = isDraft ? "#a46e0a" : "#1f7e5b";
    ctx.fillRect(tx, ty, tw, 16);
    ctx.fillStyle = "#ffffff";
    ctx.fillText(tag, tx + 5, ty + 12);

    if (isSelected) {
      const pts = [
        [rc.x, rc.y],
        [rc.x + rc.w / 2, rc.y],
        [rc.x + rc.w, rc.y],
        [rc.x + rc.w, rc.y + rc.h / 2],
        [rc.x + rc.w, rc.y + rc.h],
        [rc.x + rc.w / 2, rc.y + rc.h],
        [rc.x, rc.y + rc.h],
        [rc.x, rc.y + rc.h / 2],
      ];
      ctx.fillStyle = "#58b8ff";
      pts.forEach(([hx, hy]) => {
        ctx.fillRect(hx - 4, hy - 4, 8, 8);
      });
    }
  });
}

function getNormalizedPointer(ev, canvas) {
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  const nx = clamp01((ev.clientX - rect.left) / rect.width);
  const ny = clamp01((ev.clientY - rect.top) / rect.height);
  return { x: nx, y: ny };
}

function setLabelCanvasMeta(text) {
  setText("label-canvas-meta", text);
}

function setVizCanvasMeta(text) {
  setText("viz-canvas-meta", text);
}

function refreshLabelClassSelector(classes) {
  const select = document.getElementById("label-class-id");
  if (!select) return;
  const arr = Array.isArray(classes) ? classes : [];
  select.innerHTML = arr
    .map((name, idx) => `<option value="${idx}">${idx}: ${escapeHtml(name)}</option>`)
    .join("");
  if (!arr.length) {
    select.innerHTML = '<option value="0">0: class_0</option>';
  }
  const maxIdx = Math.max(0, arr.length - 1);
  labelCanvasSelectedClass = Math.max(0, Math.min(maxIdx, Number(labelCanvasSelectedClass) || 0));
  select.value = String(labelCanvasSelectedClass);
}

function syncLabelCountersForItem(imageName, nextLabeled) {
  if (!Array.isArray(labelImageItems) || !imageName) return;
  const row = labelImageItems.find((x) => String(x.image || "") === String(imageName));
  if (!row) return;

  const prev = !!row.labeled;
  const next = !!nextLabeled;
  if (prev === next) return;

  row.labeled = next;

  const totalEl = document.getElementById("label-total");
  const doneEl = document.getElementById("label-done");
  const pendingEl = document.getElementById("label-pending");
  if (!doneEl || !pendingEl) return;

  const total = Math.max(0, Number(totalEl?.textContent || 0) || 0);
  let done = Math.max(0, Number(doneEl.textContent || 0) || 0);
  let pending = Math.max(0, Number(pendingEl.textContent || 0) || 0);

  if (next) {
    done += 1;
    pending = Math.max(0, pending - 1);
  } else {
    done = Math.max(0, done - 1);
    pending += 1;
  }

  // Keep sanity if counters drifted.
  if (total > 0 && done + pending !== total) {
    pending = Math.max(0, total - done);
  }

  doneEl.textContent = String(done);
  pendingEl.textContent = String(pending);
}

function syncCurrentLabelCountersFromBoxes() {
  if (!labelImageValue) return;
  const hasLabels = Array.isArray(labelCanvasBoxes) && labelCanvasBoxes.length > 0;
  syncLabelCountersForItem(labelImageValue, hasLabels);
  renderLabelImageDropdown();
}

function getLabelClasses() {
  const classesTxt = document.getElementById("classes-editor")?.value || "";
  return classesTxt.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
}

function clampLabelZoom(v) {
  return Math.max(0.25, Math.min(8.0, Number(v) || 1));
}

function resetLabelView() {
  labelCanvasView.zoom = 1;
  labelCanvasView.panX = 0;
  labelCanvasView.panY = 0;
}

function getCanvasPointerPx(ev, canvas) {
  const rect = canvas.getBoundingClientRect();
  if (!rect.width || !rect.height) return null;
  return {
    x: (ev.clientX - rect.left) * (canvas.width / rect.width),
    y: (ev.clientY - rect.top) * (canvas.height / rect.height),
  };
}

function canvasPxToNorm(px, py) {
  const r = labelCanvasRender;
  const ix = (px - r.originX) / r.drawScale;
  const iy = (py - r.originY) / r.drawScale;
  if (ix < 0 || iy < 0 || ix > r.iw || iy > r.ih) return null;
  return {
    x: clamp01(ix / r.iw),
    y: clamp01(iy / r.ih),
  };
}

function canvasPxToNormClamped(px, py) {
  const r = labelCanvasRender;
  const ix = (px - r.originX) / r.drawScale;
  const iy = (py - r.originY) / r.drawScale;
  return {
    x: clamp01(ix / r.iw),
    y: clamp01(iy / r.ih),
  };
}

function normBoxToCanvasRect(b) {
  const r = labelCanvasRender;
  const x = (b.x - b.w / 2) * r.iw;
  const y = (b.y - b.h / 2) * r.ih;
  const w = b.w * r.iw;
  const h = b.h * r.ih;
  return {
    x: r.originX + x * r.drawScale,
    y: r.originY + y * r.drawScale,
    w: w * r.drawScale,
    h: h * r.drawScale,
  };
}

function hitTestLabelBoxes(px, py) {
  let best = -1;
  let bestArea = Number.POSITIVE_INFINITY;
  for (let i = labelCanvasBoxes.length - 1; i >= 0; i -= 1) {
    const rc = normBoxToCanvasRect(labelCanvasBoxes[i]);
    if (px < rc.x || py < rc.y || px > rc.x + rc.w || py > rc.y + rc.h) continue;
    const area = Math.max(1, rc.w * rc.h);
    if (area < bestArea || (Math.abs(area - bestArea) < 0.01 && i > best)) {
      best = i;
      bestArea = area;
    }
  }
  return best;
}

function getSelectedDeleteRect() {
  if (labelCanvasSelectedBox < 0 || labelCanvasSelectedBox >= labelCanvasBoxes.length) return null;
  const rc = normBoxToCanvasRect(labelCanvasBoxes[labelCanvasSelectedBox]);
  const size = 18;
  const x = rc.x + rc.w - (size * 0.5);
  const y = Math.max(2, rc.y - size - 6);
  return { x, y, w: size, h: size };
}

function isOverSelectedDelete(px, py) {
  const r = getSelectedDeleteRect();
  if (!r) return false;
  return px >= r.x && py >= r.y && px <= (r.x + r.w) && py <= (r.y + r.h);
}

function boxToRectNorm(b) {
  return {
    left: b.x - (b.w / 2),
    top: b.y - (b.h / 2),
    right: b.x + (b.w / 2),
    bottom: b.y + (b.h / 2),
  };
}

function rectNormToBox(rect, classId) {
  let left = clamp01(rect.left);
  let top = clamp01(rect.top);
  let right = clamp01(rect.right);
  let bottom = clamp01(rect.bottom);
  if (right < left) [left, right] = [right, left];
  if (bottom < top) [top, bottom] = [bottom, top];

  const w = Math.max(0.0015, right - left);
  const h = Math.max(0.0015, bottom - top);
  return {
    class_id: Math.max(0, Math.floor(Number(classId) || 0)),
    x: clamp01(left + (w / 2)),
    y: clamp01(top + (h / 2)),
    w: clamp01(w),
    h: clamp01(h),
  };
}

function getResizeHandleAt(index, px, py) {
  if (index < 0 || index >= labelCanvasBoxes.length) return "";
  const rc = normBoxToCanvasRect(labelCanvasBoxes[index]);
  const hs = Math.max(10, Math.min(16, rc.w * 0.04, rc.h * 0.04));
  const near = (x, y) => Math.abs(px - x) <= hs && Math.abs(py - y) <= hs;
  if (near(rc.x, rc.y)) return "nw";
  if (near(rc.x + rc.w / 2, rc.y)) return "n";
  if (near(rc.x + rc.w, rc.y)) return "ne";
  if (near(rc.x + rc.w, rc.y + rc.h / 2)) return "e";
  if (near(rc.x + rc.w, rc.y + rc.h)) return "se";
  if (near(rc.x + rc.w / 2, rc.y + rc.h)) return "s";
  if (near(rc.x, rc.y + rc.h)) return "sw";
  if (near(rc.x, rc.y + rc.h / 2)) return "w";
  return "";
}

function syncLabelTextFromBoxes() {
  const txt = document.getElementById("label-text-editor");
  if (txt) txt.value = yoloTextFromBoxes(labelCanvasBoxes);
}

function cursorForHandle(handle) {
  const h = String(handle || "");
  if (h === "move") return "move";
  if (h === "n" || h === "s") return "ns-resize";
  if (h === "e" || h === "w") return "ew-resize";
  if (h === "ne" || h === "sw") return "nesw-resize";
  if (h === "nw" || h === "se") return "nwse-resize";
  return "crosshair";
}

function updateLabelCanvasCursor(px, py) {
  const canvas = document.getElementById("label-canvas");
  if (!canvas) return;
  const prevHoverBox = labelCanvasHoverBox;
  const prevHoverHandle = labelCanvasHoverHandle;
  labelCanvasHoverBox = -1;
  labelCanvasHoverHandle = "";

  const syncHoverRender = () => {
    if (prevHoverBox !== labelCanvasHoverBox || prevHoverHandle !== labelCanvasHoverHandle) {
      renderLabelCanvas();
    }
  };

  if (labelCanvasPan) {
    canvas.style.cursor = "grabbing";
    syncHoverRender();
    return;
  }
  if (labelCanvasEdit) {
    canvas.style.cursor = cursorForHandle(labelCanvasEdit.handle);
    syncHoverRender();
    return;
  }
  if (!labelCanvasImage) {
    canvas.style.cursor = "crosshair";
    syncHoverRender();
    return;
  }

  if (isOverSelectedDelete(px, py)) {
    labelCanvasHoverBox = labelCanvasSelectedBox;
    labelCanvasHoverHandle = "delete";
    canvas.style.cursor = "pointer";
    syncHoverRender();
    return;
  }

  if (labelCanvasSelectedBox >= 0) {
    const h = getResizeHandleAt(labelCanvasSelectedBox, px, py);
    if (h) {
      labelCanvasHoverBox = labelCanvasSelectedBox;
      labelCanvasHoverHandle = h;
      canvas.style.cursor = cursorForHandle(h);
      syncHoverRender();
      return;
    }
  }

  const hit = hitTestLabelBoxes(px, py);
  if (hit >= 0) {
    const h2 = getResizeHandleAt(hit, px, py);
    labelCanvasHoverBox = hit;
    labelCanvasHoverHandle = h2 || "";
    canvas.style.cursor = h2 ? cursorForHandle(h2) : "pointer";
    syncHoverRender();
    return;
  }
  canvas.style.cursor = "crosshair";
  syncHoverRender();
}

function pushLabelHistory() {
  const snap = {
    boxes: labelCanvasBoxes.map((b) => ({ ...b })),
    selected: labelCanvasSelectedBox,
  };
  labelUndoStack.push(snap);
  if (labelUndoStack.length > 120) labelUndoStack = labelUndoStack.slice(-90);
  labelRedoStack = [];
}

function clearLabelHistory() {
  labelUndoStack = [];
  labelRedoStack = [];
}

function undoLabelEdit() {
  if (!labelUndoStack.length) return;
  const current = {
    boxes: labelCanvasBoxes.map((b) => ({ ...b })),
    selected: labelCanvasSelectedBox,
  };
  const prev = labelUndoStack.pop();
  labelRedoStack.push(current);
  labelCanvasBoxes = (prev?.boxes || []).map((b) => ({ ...b }));
  labelCanvasSelectedBox = Number(prev?.selected ?? -1);
  syncLabelTextFromBoxes();
  renderLabelCanvas();
}

function redoLabelEdit() {
  if (!labelRedoStack.length) return;
  const current = {
    boxes: labelCanvasBoxes.map((b) => ({ ...b })),
    selected: labelCanvasSelectedBox,
  };
  const next = labelRedoStack.pop();
  labelUndoStack.push(current);
  labelCanvasBoxes = (next?.boxes || []).map((b) => ({ ...b }));
  labelCanvasSelectedBox = Number(next?.selected ?? -1);
  syncLabelTextFromBoxes();
  renderLabelCanvas();
}

function isLabelTabActive() {
  const active = document.querySelector('.tab-btn.active');
  return String(active?.getAttribute('data-tab') || '') === 'etiquetado';
}

async function autosaveCurrentLabelBoxes({ silent = true } = {}) {
  if (!labelImageValue || !window.pywebview?.api) return true;
  try {
    const res = await window.pywebview.api.save_label_boxes(labelImageValue, labelCanvasBoxes || []);
    if (!res?.ok) {
      setText("status-text", `No se pudo autoguardar ${labelImageValue}: ${res?.error || "error"}`);
      return false;
    }

    const editor = document.getElementById("label-text-editor");
    if (editor) editor.value = String(res.text || "").trim();

    // Keep overview badges + counters in sync without full refresh.
    const savedHasLabels = String(res.text || "").trim().length > 0;
    syncLabelCountersForItem(labelImageValue, savedHasLabels);
    renderLabelImageDropdown();
    if (!silent) {
      setText("status-text", `Autoguardado: ${labelImageValue}`);
    }
    return true;
  } catch (err) {
    setText("status-text", `Error autoguardando ${labelImageValue}: ${String(err)}`);
    return false;
  }
}

async function stepLabelImage(delta) {
  if (labelNavBusy) return;
  if (!Array.isArray(labelImageItems) || !labelImageItems.length) return;
  const names = labelImageItems.map((x) => String(x.image || "")).filter(Boolean);
  if (!names.length) return;

  labelNavBusy = true;
  try {
    const ok = await autosaveCurrentLabelBoxes({ silent: true });
    if (!ok) return;

    let idx = names.indexOf(String(labelImageValue || ""));
    if (idx < 0) idx = 0;
    const len = names.length;
    const step = Number(delta || 0);
    idx = (((idx + step) % len) + len) % len;
    labelImageValue = names[idx];
    renderLabelImageDropdown();
    await loadLabelCanvasPayload();
  } finally {
    labelNavBusy = false;
  }
}

async function jumpToLastUnlabeledImage() {
  if (labelNavBusy) return;
  if (!Array.isArray(labelImageItems) || !labelImageItems.length) return;

  let target = "";
  for (let i = labelImageItems.length - 1; i >= 0; i -= 1) {
    const row = labelImageItems[i] || {};
    if (!row.labeled) {
      target = String(row.image || "");
      break;
    }
  }

  if (!target) {
    setText("status-text", "No hay imagenes pendientes de etiquetar");
    return;
  }
  if (target === labelImageValue) {
    setText("status-text", "Ya estas en la ultima imagen sin etiquetar");
    return;
  }

  labelNavBusy = true;
  try {
    const ok = await autosaveCurrentLabelBoxes({ silent: true });
    if (!ok) return;
    labelImageValue = target;
    renderLabelImageDropdown();
    await loadLabelCanvasPayload();
  } finally {
    labelNavBusy = false;
  }
}

function nextLabelClass() {
  const classes = getLabelClasses();
  const maxIdx = Math.max(0, classes.length - 1);
  labelCanvasSelectedClass = (labelCanvasSelectedClass + 1) % (maxIdx + 1 || 1);
  const sel = document.getElementById("label-class-id");
  if (sel) sel.value = String(labelCanvasSelectedClass);
  if (labelCanvasSelectedBox >= 0 && labelCanvasSelectedBox < labelCanvasBoxes.length) {
    pushLabelHistory();
    labelCanvasBoxes[labelCanvasSelectedBox].class_id = labelCanvasSelectedClass;
    syncLabelTextFromBoxes();
    renderLabelCanvas();
  }
}

function renderLabelCanvas() {
  const pair = getCanvasCtx("label-canvas");
  if (!pair) return;
  const { canvas, ctx } = pair;
  const wrap = document.getElementById("label-canvas-wrap");
  const cw = Math.max(100, Math.floor(wrap?.clientWidth || 1000));
  const ch = Math.max(120, Math.floor(wrap?.clientHeight || 600));
  if (canvas.width !== cw || canvas.height !== ch) {
    canvas.width = cw;
    canvas.height = ch;
  }

  ctx.fillStyle = "#0a1629";
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  if (!labelCanvasImage) {
    ctx.fillStyle = "#8ea7c8";
    ctx.font = "15px Segoe UI";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("Selecciona una imagen", canvas.width / 2, canvas.height / 2);
    return;
  }

  const iw = Math.max(1, Number(labelCanvasImage.width || 1));
  const ih = Math.max(1, Number(labelCanvasImage.height || 1));
  const baseFit = Math.min(canvas.width / iw, canvas.height / ih);
  const drawScale = baseFit * clampLabelZoom(labelCanvasView.zoom);
  const originX = ((canvas.width - iw * drawScale) / 2) + labelCanvasView.panX;
  const originY = ((canvas.height - ih * drawScale) / 2) + labelCanvasView.panY;

  labelCanvasRender = { drawScale, originX, originY, cw: canvas.width, ch: canvas.height, iw, ih };

  ctx.drawImage(labelCanvasImage, originX, originY, iw * drawScale, ih * drawScale);

  const classes = getLabelClasses();
  const all = Array.isArray(labelCanvasBoxes) ? labelCanvasBoxes.slice() : [];
  if (labelCanvasDrawing) {
    const draft = normBoxFromPoints(labelCanvasDrawing.x0, labelCanvasDrawing.y0, labelCanvasDrawing.x1, labelCanvasDrawing.y1);
    if (draft) all.push(draft);
  }

  all.forEach((b, idx) => {
    const isDraft = !!labelCanvasDrawing && idx === all.length - 1;
    const isSelected = !isDraft && idx === labelCanvasSelectedBox;
    const isHover = !isDraft && idx === labelCanvasHoverBox && !isSelected;
    const rc = normBoxToCanvasRect(b);

    ctx.lineWidth = isSelected ? 3 : (isHover ? 2.8 : (isDraft ? 2 : 2.2));
    ctx.strokeStyle = isSelected ? "#58b8ff" : (isHover ? "#ffbf47" : (isDraft ? "#ffd873" : "#2fd18b"));
    ctx.fillStyle = isSelected
      ? "rgba(88,184,255,0.17)"
      : (isHover ? "rgba(255,191,71,0.18)" : (isDraft ? "rgba(255,216,115,0.16)" : "rgba(47,209,139,0.14)"));
    ctx.fillRect(rc.x, rc.y, rc.w, rc.h);
    ctx.strokeRect(rc.x, rc.y, rc.w, rc.h);

    const className = resolveClassName(b.class_id, classes);
    const tag = `${className} [${Math.max(0, Number(b.class_id) || 0)}]`;
    ctx.font = "12px Segoe UI";
    const tw = Math.ceil(ctx.measureText(tag).width) + 10;
    const tx = Math.max(0, rc.x);
    const ty = Math.max(0, rc.y - 18);
    ctx.fillStyle = isSelected ? "#2b6e9e" : (isDraft ? "#a46e0a" : "#1f7e5b");
    ctx.fillRect(tx, ty, tw, 16);
    ctx.fillStyle = "#ffffff";
    ctx.fillText(tag, tx + 5, ty + 12);

    if (isSelected) {
      const hs = 6;
      const points = [
        [rc.x, rc.y],
        [rc.x + rc.w / 2, rc.y],
        [rc.x + rc.w, rc.y],
        [rc.x + rc.w, rc.y + rc.h / 2],
        [rc.x + rc.w, rc.y + rc.h],
        [rc.x + rc.w / 2, rc.y + rc.h],
        [rc.x, rc.y + rc.h],
        [rc.x, rc.y + rc.h / 2],
      ];
      points.forEach(([hx, hy]) => {
        ctx.fillStyle = "#58b8ff";
        ctx.fillRect(hx - hs, hy - hs, hs * 2, hs * 2);
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.4;
        ctx.strokeRect(hx - hs, hy - hs, hs * 2, hs * 2);
      });

      const del = getSelectedDeleteRect();
      if (del) {
        ctx.fillStyle = labelCanvasHoverHandle === "delete" ? "#d94848" : "#b62f2f";
        ctx.fillRect(del.x, del.y, del.w, del.h);
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.2;
        ctx.strokeRect(del.x, del.y, del.w, del.h);
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 1.8;
        ctx.beginPath();
        ctx.moveTo(del.x + 5, del.y + 5);
        ctx.lineTo(del.x + del.w - 5, del.y + del.h - 5);
        ctx.moveTo(del.x + del.w - 5, del.y + 5);
        ctx.lineTo(del.x + 5, del.y + del.h - 5);
        ctx.stroke();
      }
    }
  });
}

function activateTab(tabName) {
  const target = String(tabName || "resumen");
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-tab") === target);
  });
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.classList.toggle("active", panel.id === `tab-${target}`);
  });

  if (target === "visualizacion") {
    void refreshVizLatestModel(false);
  }
  if (target === "etiquetado") {
    void refreshAutoLabelModel();
  }
  if (target === "bot") {
    void refreshBotLatestModel();
    void refreshBotProcessList();
  }
  if (target === "fish") {
    void refreshFishLatestModel();
    void refreshFishProcessList();
  }
}

async function refreshVizLatestModel(force = false) {
  try {
    const input = document.getElementById("viz-model");
    if (!input || !window.pywebview?.api) return;

    const current = String(input.value || "").trim();
    const canAutoUpdate = force || !current || current === vizAutoModelPath;
    if (!canAutoUpdate) return;

    const mdl = await window.pywebview.api.get_latest_best_model();
    if (!mdl?.ok || !mdl?.path) return;

    const latest = String(mdl.path || "").trim();
    if (!latest) return;
    input.value = latest;
    vizAutoModelPath = latest;
  } catch (_err) {
    // Non-fatal.
  }
}

let autoLabelAutoModelPath = "";

async function refreshAutoLabelModel() {
  try {
    const input = document.getElementById("autolabel-model");
    if (!input || !window.pywebview?.api) return;
    const current = String(input.value || "").trim();
    if (current && current !== autoLabelAutoModelPath) return;
    const mdl = await window.pywebview.api.get_latest_best_model();
    if (!mdl?.ok || !mdl?.path) return;
    const latest = String(mdl.path || "").trim();
    if (!latest) return;
    input.value = latest;
    autoLabelAutoModelPath = latest;
  } catch (_err) { }
}

function startClockTicker() {
  const tick = () => {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    setText("clock-now", `Hora: ${hh}:${mm}:${ss}`);
  };

  if (clockTimerId != null) clearInterval(clockTimerId);
  tick();
  clockTimerId = setInterval(tick, 1000);
}

function closeAllDropdowns() {
  document.querySelectorAll(".dd.open").forEach((el) => el.classList.remove("open"));
}

function closeConfirmModal() {
  const modal = document.getElementById("confirm-modal");
  if (!modal) return;
  modal.classList.remove("open");
  modal.setAttribute("aria-hidden", "true");
}

function openConfirmModal(message) {
  const modal = document.getElementById("confirm-modal");
  const txt = document.getElementById("confirm-text");
  if (!modal || !txt) return Promise.resolve(false);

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
    return;
  }
  closeConfirmModal();
}

async function openFolder(key) {
  try {
    const res = await window.pywebview.api.open_folder(key);
    if (!res?.ok) {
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
    if (!res?.ok) {
      setText("status-text", `Error al abrir app actual: ${res?.error || "error"}`);
      return;
    }
    setText("status-text", "App Tkinter abierta en paralelo");
  } catch (err) {
    setText("status-text", `Error al abrir app: ${String(err)}`);
  }
}

async function wireRunDeleteButtons(container) {
  if (!container) return;
  container.querySelectorAll(".btn-run-delete[data-run-name]").forEach((btn) => {
    if (btn.dataset.boundDelete === "1") return;
    btn.dataset.boundDelete = "1";

    btn.addEventListener("click", async () => {
      const encoded = String(btn.getAttribute("data-run-name") || "").trim();
      const name = decodeURIComponent(encoded || "").trim();
      if (!name) return;

      const ok = await openConfirmModal(`Quieres borrar la run '${name}'? Esta accion no se puede deshacer.`);
      if (!ok) return;

      const row = btn.closest(".run-item");
      runsRenderPauseUntil = Date.now() + 1400;
      if (row) row.classList.add("deleting");

      try {
        const res = await window.pywebview.api.delete_run(name);
        if (!res?.ok) {
          if (row) row.classList.remove("deleting");
          setText("status-text", `No se pudo borrar run: ${res?.error || "error"}`);
          return;
        }

        if (row) {
          row.classList.remove("deleting");
          row.classList.add("removing");
          await sleep(360);
        }

        runsLastSignature = "";
        setText("status-text", `Run borrada: ${name}`);
        await refreshSnapshot();
      } catch (err) {
        if (row) row.classList.remove("deleting");
        setText("status-text", `Error borrando run: ${String(err)}`);
      }
    });
  });
}

async function refreshSnapshot() {
  if (!window.pywebview?.api) {
    setText("status-text", "Esperando puente Python...");
    return;
  }

  try {
    const snap = await window.pywebview.api.get_snapshot();

    setText("cpu-val", `${snap.cpu_percent ?? "--"}%`);
    setText("ram-val", `${snap.ram_percent ?? "--"}%`);
    if (snap.cpu_temp_c == null) {
      const src = String(snap.cpu_temp_source || "none");
      const note = src === "none" ? "n/a (sin sensor)" : `n/a (${src})`;
      setText("cpu-temp", note);
      setText("settings-cpu-temp", "n/a");
    } else {
      setText("cpu-temp", `${snap.cpu_temp_c.toFixed(1)} C`);
      setText("settings-cpu-temp", `${snap.cpu_temp_c.toFixed(1)} C`);
    }
    setText("settings-cpu-source", String(snap.cpu_temp_source || "none"));

    setMeter("cpu-bar", snap.cpu_percent);
    setMeter("ram-bar", snap.ram_percent);

    if (snap.gpu?.available) {
      setText("gpu-name", snap.gpu.name || "GPU");
      setText("settings-gpu-name", snap.gpu.name || "GPU");
      setText("gpu-util", `${snap.gpu.util_percent ?? "--"}%`);
      setText("gpu-vram", `${snap.gpu.mem_used_mb ?? "--"}/${snap.gpu.mem_total_mb ?? "--"} MB`);
      setText("gpu-temp", snap.gpu.temp_c == null ? "n/a" : `${snap.gpu.temp_c.toFixed(1)} C`);
      setMeter("gpu-util-bar", snap.gpu.util_percent);
      setMeter("gpu-vram-bar", snap.gpu.mem_percent);
    } else {
      setText("gpu-name", "nvidia-smi no disponible");
      setText("settings-gpu-name", "n/a");
      setText("gpu-util", "n/a");
      setText("gpu-vram", "n/a");
      setText("gpu-temp", "n/a");
      setMeter("gpu-util-bar", 0);
      setMeter("gpu-vram-bar", 0);
    }

    setText("images-raw", String(snap.counts?.images_raw ?? 0));
    setText("images-train", String(snap.counts?.images_train ?? 0));
    setText("images-val", String(snap.counts?.images_val ?? 0));
    setText("labels-raw", String(snap.counts?.labels_raw ?? 0));
    setText("labels-train", String(snap.counts?.labels_train ?? 0));
    setText("labels-val", String(snap.counts?.labels_val ?? 0));

    const runs = (Array.isArray(snap.runs) ? snap.runs : []).slice().sort((a, b) =>
      String(a?.name || "").localeCompare(String(b?.name || ""), "es", { sensitivity: "base", numeric: true })
    );
    const runsNode = document.getElementById("runs-list");
    if (runsNode) {
      const sig = buildRunsSignature(runs);
      const paused = Date.now() < runsRenderPauseUntil;
      if (!paused && sig !== runsLastSignature) {
        if (runs.length === 0) {
          runsNode.innerHTML = '<div class="run-item"><span>No hay runs aun</span><span class="badge">vacio</span></div>';
        } else {
          runsNode.innerHTML = runs
            .slice(0, 150)
            .map((r) => {
              const safeName = escapeHtml(r.name);
              const encodedName = encodeURIComponent(String(r.name || ""));
              return `<div class="run-item">
                <div class="run-main"><span class="run-name" title="${safeName}">${safeName}</span>${runBadge(!!r.has_best)}</div>
                <div class="run-actions"><button type="button" class="btn-run-delete" data-run-name="${encodedName}">Borrar</button></div>
              </div>`;
            })
            .join("");
          await wireRunDeleteButtons(runsNode);
        }
        runsLastSignature = sig;
      }
    }

    setText("status-text", "Conectado con backend Python");
    setText("last-update", `Actualizacion: ${snap.time || "--:--:--"}`);
  } catch (err) {
    setText("status-text", `Error: ${String(err)}`);
  }
}

function captureButtonSetRunning(running) {
  const btn = document.getElementById("btn-capture-toggle");
  if (!btn) return;
  btn.textContent = running ? "PARAR" : "INICIAR";
  btn.classList.toggle("btn-danger", !!running);
  btn.classList.toggle("btn-success", !running);
}

function appendCaptureLog(text) {
  const log = document.getElementById("capture-log");
  if (!log) return;
  log.textContent += String(text || "");
  if (log.textContent.length > 60000) log.textContent = log.textContent.slice(-42000);
  log.scrollTop = log.scrollHeight;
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
      return `<button type="button" class="dd-item${active}" data-pid="${it.pid}">${escapeHtml(it.name)} (${it.pid})</button>`;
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
  if (!keys.includes(captureKeyValue)) captureKeyValue = "Shift";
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
      vizProcItems = [];
      vizProcValue = "";
      renderVizProcDropdown();
      botProcItems = [];
      botProcValue = "";
      renderBotProcDropdown();
      fishProcItems = [];
      fishProcValue = "";
      renderFishProcDropdown();
      return;
    }
    captureProcItems = items;
    captureProcValue = prev && items.some((it) => String(it.pid) === String(prev)) ? String(prev) : String(items[0].pid);
    renderProcDropdown();

    const prevViz = vizProcValue;
    vizProcItems = items.slice();
    vizProcValue = prevViz && vizProcItems.some((it) => String(it.pid) === String(prevViz)) ? String(prevViz) : String(vizProcItems[0].pid);
    renderVizProcDropdown();

    const prevBot = botProcValue;
    botProcItems = items.slice();
    botProcValue = prevBot && botProcItems.some((it) => String(it.pid) === String(prevBot)) ? String(prevBot) : String(botProcItems[0].pid);
    renderBotProcDropdown();

    const prevFish = fishProcValue;
    fishProcItems = items.slice();
    fishProcValue = prevFish && fishProcItems.some((it) => String(it.pid) === String(prevFish)) ? String(prevFish) : String(fishProcItems[0].pid);
    renderFishProcDropdown();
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

    const res = await window.pywebview.api.start_capture({ pid, width, height, key, output_dir });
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
    lines.forEach((item) => appendCaptureLog(item.line || ""));
    captureLogSeq = Number(res.next_seq || captureLogSeq || 0);

    setText("capture-status", res.status || "Idle");
    setText("capture-saved", `Imagenes: ${res.saved ?? 0}`);
    captureButtonSetRunning(!!res.running);
  } catch (err) {
    setText("status-text", `Error polling captura: ${String(err)}`);
  }
}

function startCapturePolling() {
  if (capturePollId != null) clearInterval(capturePollId);
  capturePollId = setInterval(pollCapture, 350);
}

function renderLabelImageDropdown() {
  const btn = document.getElementById("label-image-btn");
  const menu = document.getElementById("label-image-menu");
  if (!btn || !menu) return;

  if (!Array.isArray(labelImageItems) || labelImageItems.length === 0) {
    labelImageValue = "";
    btn.textContent = "(sin imagenes)";
    menu.innerHTML = '<button type="button" class="dd-item">(sin imagenes)</button>';
    return;
  }

  if (!labelImageItems.some((x) => x.image === labelImageValue)) {
    labelImageValue = labelImageItems[0].image;
  }

  const selected = labelImageItems.find((x) => x.image === labelImageValue);
  btn.textContent = selected ? selected.image : "(sin imagenes)";
  menu.innerHTML = labelImageItems
    .map((it) => {
      const active = it.image === labelImageValue ? " active" : "";
      const badge = it.labeled ? "[ok]" : "[ ]";
      return `<button type="button" class="dd-item${active}" data-img="${encodeURIComponent(it.image)}">${badge} ${escapeHtml(it.image)}</button>`;
    })
    .join("");

  menu.querySelectorAll(".dd-item[data-img]").forEach((node) => {
    node.addEventListener("click", async () => {
      if (labelNavBusy) {
        closeAllDropdowns();
        return;
      }
      const nextName = decodeURIComponent(String(node.getAttribute("data-img") || ""));
      if (!nextName || nextName === labelImageValue) {
        closeAllDropdowns();
        return;
      }

      labelNavBusy = true;
      try {
        const ok = await autosaveCurrentLabelBoxes({ silent: true });
        if (!ok) {
          closeAllDropdowns();
          return;
        }

        labelImageValue = nextName;
        renderLabelImageDropdown();
        closeAllDropdowns();
        await loadLabelCanvasPayload();
      } finally {
        labelNavBusy = false;
      }
    });
  });
}

async function loadLabelCanvasPayload() {
  const requestedImage = String(labelImageValue || "");
  const loadToken = ++labelLoadToken;

  if (!labelImageValue) {
    labelCanvasImage = null;
    labelCanvasBoxes = [];
    labelCanvasSelectedBox = -1;
    clearLabelHistory();
    resetLabelView();
    setCanvasEmpty("label-canvas", "Selecciona una imagen");
    setLabelCanvasMeta("Canvas: sin imagen");
    return;
  }

  try {
    const res = await window.pywebview.api.get_label_canvas_payload(requestedImage);
    if (loadToken !== labelLoadToken || requestedImage !== String(labelImageValue || "")) return;
    if (!res?.ok) {
      setLabelCanvasMeta(`Canvas: ${res?.error || "error"}`);
      setCanvasEmpty("label-canvas", "No se pudo cargar imagen");
      return;
    }

    const img = new Image();
    img.onload = () => {
      if (loadToken !== labelLoadToken || requestedImage !== String(labelImageValue || "")) return;
      labelCanvasImage = img;
      labelCanvasBoxes = Array.isArray(res.boxes) ? res.boxes : [];
      labelCanvasSelectedBox = -1;
      clearLabelHistory();
      resetLabelView();
      renderLabelCanvas();
      setLabelCanvasMeta(`${res.image} | ${img.width}x${img.height} | cajas: ${labelCanvasBoxes.length}`);

      const txt = document.getElementById("label-text-editor");
      if (txt) txt.value = yoloTextFromBoxes(labelCanvasBoxes);
    };
    img.onerror = () => {
      setCanvasEmpty("label-canvas", "Imagen no compatible");
      setLabelCanvasMeta("Canvas: error de imagen");
    };
    img.src = String(res.data_url || "");
  } catch (err) {
    setLabelCanvasMeta(`Canvas: ${String(err)}`);
    setCanvasEmpty("label-canvas", "Error cargando imagen");
  }
}

function bindLabelCanvasInteractions() {
  const canvas = document.getElementById("label-canvas");
  if (!canvas || canvas.dataset.bound === "1") return;
  canvas.dataset.bound = "1";

  canvas.addEventListener("contextmenu", (ev) => {
    ev.preventDefault();
  });

  canvas.addEventListener("auxclick", (ev) => {
    if (ev.button === 1) ev.preventDefault();
  });

  canvas.addEventListener("wheel", (ev) => {
    if (!labelCanvasImage) return;
    ev.preventDefault();
    const p = getCanvasPointerPx(ev, canvas);
    if (!p) return;

    const before = canvasPxToNorm(p.x, p.y);
    const factor = ev.deltaY < 0 ? 1.12 : 0.89;
    const nextZoom = clampLabelZoom(labelCanvasView.zoom * factor);
    if (Math.abs(nextZoom - labelCanvasView.zoom) < 0.0001) return;

    labelCanvasView.zoom = nextZoom;
    renderLabelCanvas();

    if (before) {
      const r = labelCanvasRender;
      const targetX = before.x * r.iw;
      const targetY = before.y * r.ih;
      const fitX = (r.cw - r.iw * r.drawScale) / 2;
      const fitY = (r.ch - r.ih * r.drawScale) / 2;
      labelCanvasView.panX = p.x - fitX - (targetX * r.drawScale);
      labelCanvasView.panY = p.y - fitY - (targetY * r.drawScale);
      renderLabelCanvas();
    }
  }, { passive: false });

  canvas.addEventListener("mousedown", (ev) => {
    if (!labelCanvasImage) return;
    const p = getCanvasPointerPx(ev, canvas);
    if (!p) return;

    if (ev.button === 2 || ev.button === 1) {
      labelCanvasPan = {
        startX: p.x,
        startY: p.y,
        panX: labelCanvasView.panX,
        panY: labelCanvasView.panY,
      };
      updateLabelCanvasCursor(p.x, p.y);
      return;
    }

    if (ev.button !== 0) return;

    if (isOverSelectedDelete(p.x, p.y)) {
      deleteSelectedLabelBox();
      updateLabelCanvasCursor(p.x, p.y);
      return;
    }

    if (labelCanvasSelectedBox >= 0) {
      const selectedHandle = getResizeHandleAt(labelCanvasSelectedBox, p.x, p.y);
      if (selectedHandle) {
        const nSel = canvasPxToNormClamped(p.x, p.y);
        pushLabelHistory();
        labelCanvasEdit = {
          mode: selectedHandle === "move" ? "move" : "resize",
          handle: selectedHandle,
          index: labelCanvasSelectedBox,
          startNorm: nSel,
          origBox: { ...labelCanvasBoxes[labelCanvasSelectedBox] },
        };
        renderLabelCanvas();
        updateLabelCanvasCursor(p.x, p.y);
        return;
      }
    }

    const hit = hitTestLabelBoxes(p.x, p.y);
    labelCanvasSelectedBox = hit;
    if (hit >= 0) {
      const selClass = Number(labelCanvasBoxes[hit]?.class_id || 0);
      labelCanvasSelectedClass = Math.max(0, selClass);
      const sel = document.getElementById("label-class-id");
      if (sel) sel.value = String(labelCanvasSelectedClass);

      const handle = getResizeHandleAt(hit, p.x, p.y);
      if (handle) {
        const n = canvasPxToNormClamped(p.x, p.y);
        pushLabelHistory();
        labelCanvasEdit = {
          mode: handle === "move" ? "move" : "resize",
          handle,
          index: hit,
          startNorm: n,
          origBox: { ...labelCanvasBoxes[hit] },
        };
        renderLabelCanvas();
        updateLabelCanvasCursor(p.x, p.y);
        return;
      }

      if (ev.shiftKey) {
        const n = canvasPxToNormClamped(p.x, p.y);
        pushLabelHistory();
        labelCanvasEdit = {
          mode: "move",
          handle: "move",
          index: hit,
          startNorm: n,
          origBox: { ...labelCanvasBoxes[hit] },
        };
        renderLabelCanvas();
        updateLabelCanvasCursor(p.x, p.y);
        return;
      }
    }

    const n = canvasPxToNorm(p.x, p.y);
    if (!n) {
      renderLabelCanvas();
      return;
    }

    labelCanvasEdit = null;
    labelCanvasDrawing = { x0: n.x, y0: n.y, x1: n.x, y1: n.y };
    renderLabelCanvas();
    updateLabelCanvasCursor(p.x, p.y);
  });

  canvas.addEventListener("mousemove", (ev) => {
    if (!labelCanvasImage) return;
    const p = getCanvasPointerPx(ev, canvas);
    if (!p) return;

    if (labelCanvasPan) {
      labelCanvasView.panX = labelCanvasPan.panX + (p.x - labelCanvasPan.startX);
      labelCanvasView.panY = labelCanvasPan.panY + (p.y - labelCanvasPan.startY);
      renderLabelCanvas();
      updateLabelCanvasCursor(p.x, p.y);
      return;
    }

    if (labelCanvasEdit) {
      const n = canvasPxToNormClamped(p.x, p.y);

      const idx = Number(labelCanvasEdit.index);
      if (idx < 0 || idx >= labelCanvasBoxes.length) return;

      if (labelCanvasEdit.mode === "move") {
        const src = labelCanvasEdit.origBox;
        const dx = n.x - labelCanvasEdit.startNorm.x;
        const dy = n.y - labelCanvasEdit.startNorm.y;
        const next = {
          class_id: src.class_id,
          w: src.w,
          h: src.h,
          x: clamp01(src.x + dx),
          y: clamp01(src.y + dy),
        };
        next.x = Math.max(next.w / 2, Math.min(1 - (next.w / 2), next.x));
        next.y = Math.max(next.h / 2, Math.min(1 - (next.h / 2), next.y));
        labelCanvasBoxes[idx] = next;
      } else if (labelCanvasEdit.mode === "resize") {
        const src = labelCanvasEdit.origBox;
        const handle = String(labelCanvasEdit.handle || "");
        const rect = boxToRectNorm(src);
        let left = rect.left;
        let top = rect.top;
        let right = rect.right;
        let bottom = rect.bottom;

        if (handle.includes("w")) left = n.x;
        if (handle.includes("e")) right = n.x;
        if (handle.includes("n")) top = n.y;
        if (handle.includes("s")) bottom = n.y;
        if (handle === "n") top = n.y;
        if (handle === "s") bottom = n.y;
        if (handle === "w") left = n.x;
        if (handle === "e") right = n.x;

        const next = rectNormToBox({ left, top, right, bottom }, src.class_id);
        labelCanvasBoxes[idx] = next;
      }

      renderLabelCanvas();
      updateLabelCanvasCursor(p.x, p.y);
      return;
    }

    if (!labelCanvasDrawing) {
      updateLabelCanvasCursor(p.x, p.y);
      return;
    }
    const n = canvasPxToNorm(p.x, p.y);
    if (!n) {
      updateLabelCanvasCursor(p.x, p.y);
      return;
    }
    labelCanvasDrawing.x1 = n.x;
    labelCanvasDrawing.y1 = n.y;
    renderLabelCanvas();
    updateLabelCanvasCursor(p.x, p.y);
  });

  const finalize = () => {
    if (labelCanvasPan) {
      labelCanvasPan = null;
      updateLabelCanvasCursor(-1, -1);
      return;
    }
    if (labelCanvasEdit) {
      labelCanvasEdit = null;
      syncLabelTextFromBoxes();
      renderLabelCanvas();
      updateLabelCanvasCursor(-1, -1);
      return;
    }
    if (!labelCanvasImage || !labelCanvasDrawing) return;
    const box = normBoxFromPoints(
      labelCanvasDrawing.x0,
      labelCanvasDrawing.y0,
      labelCanvasDrawing.x1,
      labelCanvasDrawing.y1
    );
    labelCanvasDrawing = null;
    if (box) {
      pushLabelHistory();
      labelCanvasBoxes.push(box);
      labelCanvasSelectedBox = labelCanvasBoxes.length - 1;
      syncLabelTextFromBoxes();
      syncCurrentLabelCountersFromBoxes();
    }
    renderLabelCanvas();
    setLabelCanvasMeta(`${labelImageValue} | cajas: ${labelCanvasBoxes.length}`);
    updateLabelCanvasCursor(-1, -1);
  };

  canvas.addEventListener("mouseup", finalize);
  canvas.addEventListener("mouseleave", finalize);

  window.addEventListener("resize", () => {
    renderLabelCanvas();
  });
}

function undoLabelBox() {
  if (!labelCanvasBoxes.length) return;
  pushLabelHistory();
  labelCanvasBoxes.pop();
  labelCanvasSelectedBox = Math.min(labelCanvasSelectedBox, labelCanvasBoxes.length - 1);
  syncLabelTextFromBoxes();
  syncCurrentLabelCountersFromBoxes();
  renderLabelCanvas();
  setLabelCanvasMeta(`${labelImageValue} | cajas: ${labelCanvasBoxes.length}`);
}

function deleteSelectedLabelBox() {
  if (labelCanvasSelectedBox < 0 || labelCanvasSelectedBox >= labelCanvasBoxes.length) return;
  pushLabelHistory();
  labelCanvasBoxes.splice(labelCanvasSelectedBox, 1);
  labelCanvasSelectedBox = Math.min(labelCanvasSelectedBox, labelCanvasBoxes.length - 1);
  syncLabelTextFromBoxes();
  syncCurrentLabelCountersFromBoxes();
  renderLabelCanvas();
  setLabelCanvasMeta(`${labelImageValue} | cajas: ${labelCanvasBoxes.length}`);
}

async function autoLabelCurrent() {
  if (!labelImageValue) {
    setText("status-text", "Selecciona una imagen primero");
    return;
  }
  const model = String(document.getElementById("autolabel-model")?.value || "").trim();
  const conf = parseFloat(document.getElementById("autolabel-conf")?.value) || 0.30;
  setText("status-text", "Auto-etiquetando...");
  try {
    const res = await window.pywebview.api.auto_label_image(labelImageValue, { model, conf });
    if (!res?.ok) {
      setText("status-text", `Auto-etiquetado error: ${res?.error || "error"}`);
      return;
    }
    const newBoxes = Array.isArray(res.boxes) ? res.boxes : [];
    if (newBoxes.length === 0) {
      setText("status-text", "Auto-etiquetado: 0 detecciones");
      return;
    }
    pushLabelHistory();
    labelCanvasBoxes = labelCanvasBoxes.concat(newBoxes);
    labelCanvasSelectedBox = -1;
    syncLabelTextFromBoxes();
    syncCurrentLabelCountersFromBoxes();
    renderLabelCanvas();
    setText("status-text", `Auto-etiquetado: +${newBoxes.length} cajas (${res.model || model})`);
  } catch (err) {
    setText("status-text", `Auto-etiquetado error: ${String(err)}`);
  }
}

async function autoLabelAllPending() {
  const pendingItems = labelImageItems.filter(it => !it.labeled);
  if (pendingItems.length === 0) {
    setText("status-text", "No hay imagenes pendientes");
    return;
  }
  const model = String(document.getElementById("autolabel-model")?.value || "").trim();
  const conf = parseFloat(document.getElementById("autolabel-conf")?.value) || 0.30;
  let done = 0;
  let failed = 0;
  for (const item of pendingItems) {
    setText("status-text", `Auto-etiquetando ${done + 1}/${pendingItems.length}...`);
    try {
      const res = await window.pywebview.api.auto_label_image(item.image, { model, conf });
      if (res?.ok && Array.isArray(res.boxes) && res.boxes.length > 0) {
        const saveRes = await window.pywebview.api.save_label_boxes(item.image, res.boxes);
        if (saveRes?.ok) { done++; continue; }
      }
      failed++;
    } catch { failed++; }
  }
  setText("status-text", `Auto-etiquetado masivo: ${done} etiquetadas, ${failed} sin detecciones`);
  await refreshLabelingOverview();
  if (labelImageValue) loadLabelCanvasPayload();
}

async function saveCanvasBoxes() {
  if (!labelImageValue) {
    setText("status-text", "Selecciona una imagen primero");
    return;
  }
  try {
    const res = await window.pywebview.api.save_label_boxes(labelImageValue, labelCanvasBoxes);
    if (!res?.ok) {
      setText("status-text", `No se pudieron guardar cajas: ${res?.error || "error"}`);
      return;
    }
    const editor = document.getElementById("label-text-editor");
    if (editor) editor.value = String(res.text || "").trim();
    setText("status-text", `Cajas guardadas: ${labelImageValue}`);
    await refreshLabelingOverview();
  } catch (err) {
    setText("status-text", `Error guardando cajas: ${String(err)}`);
  }
}

async function refreshVizLiveFrame() {
  if (vizPollBusy) return;
  vizPollBusy = true;
  try {
    const res = await window.pywebview.api.poll_live_visualization(vizStreamSeq);
    if (!res?.ok) {
      setVizCanvasMeta(`Live: ${res?.error || "error"}`);
      setCanvasEmpty("viz-canvas", "No se pudo cargar stream");
      return;
    }

    setText("viz-status", String(res.status || (res.running ? "Running" : "Idle")));
    vizToggleButtonSetRunning(!!res.running);
    const meta = res.meta || {};
    setText("viz-out", `Detecciones: ${Number(meta.detections || 0)}`);
    const procLabel = meta.process ? `${meta.process} (${meta.pid})` : (meta.pid ? `PID ${meta.pid}` : "sin proceso");
    setVizCanvasMeta(`${procLabel} | ${Number(meta.fps || 0).toFixed(1)} FPS (target ${Number(meta.target_fps || 0).toFixed(1)}) | ${meta.time || "--:--:--"}`);

    if (res.next_seq != null) vizStreamSeq = Number(res.next_seq || vizStreamSeq || 0);
    const frame = String(res.frame || "").trim();
    if (!frame) return;

    const img = new Image();
    img.onload = () => {
      vizCanvasImage = img;
      vizCanvasBoxes = [];
      drawBoxesOnCanvas("viz-canvas", vizCanvasImage, [], []);
    };
    img.onerror = () => {
      setCanvasEmpty("viz-canvas", "Frame no disponible");
      setVizCanvasMeta("Live: error de frame");
    };
    img.src = frame;
  } catch (err) {
    setVizCanvasMeta(`Live: ${String(err)}`);
  } finally {
    vizPollBusy = false;
  }
}

async function pushVizRuntimeParams() {
  try {
    const conf = Number(document.getElementById("viz-conf")?.value || 0.30);
    const fps = Number(document.getElementById("viz-fps")?.value || 8);
    const res = await window.pywebview.api.update_live_visualization({ conf, fps });
    if (!res?.ok) return;
  } catch (_err) {
    // Non-blocking runtime update.
  }
}

function setVizLive(on) {
  vizLiveEnabled = !!on;
  const btn = document.getElementById("btn-viz-live");
  if (btn) {
    btn.textContent = vizLiveEnabled ? "Auto ON" : "Auto OFF";
    btn.classList.toggle("btn-success", vizLiveEnabled);
    btn.classList.toggle("btn-soft", !vizLiveEnabled);
  }
  if (vizLiveTimerId != null) {
    clearInterval(vizLiveTimerId);
    vizLiveTimerId = null;
  }
  if (vizLiveEnabled) {
    const fpsInput = Number(document.getElementById("viz-fps")?.value || 30);
    const fpsSafe = Math.max(1, Math.min(240, fpsInput));
    const pollMs = Math.max(10, Math.min(80, Math.floor(1000 / fpsSafe)));
    void refreshVizLiveFrame();
    vizLiveTimerId = setInterval(refreshVizLiveFrame, pollMs);
  }
}

function renderVizProcDropdown() {
  const btn = document.getElementById("viz-proc-btn");
  const menu = document.getElementById("viz-proc-menu");
  if (!btn || !menu) return;

  if (!Array.isArray(vizProcItems) || vizProcItems.length === 0) {
    vizProcValue = "";
    btn.textContent = "(sin procesos detectados)";
    menu.innerHTML = '<button type="button" class="dd-item">(sin procesos detectados)</button>';
    return;
  }

  if (!vizProcItems.some((x) => String(x.pid) === String(vizProcValue))) {
    vizProcValue = String(vizProcItems[0].pid);
  }

  const selected = vizProcItems.find((x) => String(x.pid) === String(vizProcValue));
  btn.textContent = selected ? `${selected.name} (${selected.pid})` : "(sin procesos detectados)";
  menu.innerHTML = vizProcItems
    .map((it) => {
      const active = String(it.pid) === String(vizProcValue) ? " active" : "";
      return `<button type="button" class="dd-item${active}" data-pid="${it.pid}">${escapeHtml(it.name)} (${it.pid})</button>`;
    })
    .join("");

  menu.querySelectorAll(".dd-item[data-pid]").forEach((node) => {
    node.addEventListener("click", () => {
      vizProcValue = String(node.getAttribute("data-pid") || "");
      renderVizProcDropdown();
      closeAllDropdowns();
    });
  });
}

async function refreshVizProcessList() {
  try {
    await refreshProcessList();
  } catch (err) {
    setText("status-text", `Error listando procesos live: ${String(err)}`);
  }
}

function vizToggleButtonSetRunning(running) {
  const btn = document.getElementById("btn-viz-live-toggle");
  if (!btn) return;
  btn.textContent = running ? "PARAR LIVE" : "INICIAR LIVE";
  btn.classList.toggle("btn-danger", !!running);
  btn.classList.toggle("btn-success", !running);
}

async function vizLiveToggle() {
  try {
    const current = await window.pywebview.api.poll_live_visualization(vizStreamSeq);
    if (current?.running) {
      const stopped = await window.pywebview.api.stop_live_visualization();
      if (!stopped?.ok) {
        setText("status-text", `No se pudo detener live: ${stopped?.error || "error"}`);
        return;
      }
      vizToggleButtonSetRunning(false);
      setText("status-text", "Deteniendo stream live...");
      return;
    }

    const pid = Number(vizProcValue || 0);
    let weights = String(document.getElementById("viz-model")?.value || "").trim();
    if (!weights) {
      await refreshVizLatestModel(true);
      weights = String(document.getElementById("viz-model")?.value || "").trim();
    }
    const conf = Number(document.getElementById("viz-conf")?.value || 0.30);
    const fps = Number(document.getElementById("viz-fps")?.value || 8);
    await window.pywebview.api.update_live_visualization({ conf, fps });
    const res = await window.pywebview.api.start_live_visualization({ pid, weights, conf, fps });
    if (!res?.ok) {
      setText("status-text", `No se pudo iniciar live: ${res?.error || "error"}`);
      return;
    }

    vizStreamSeq = 0;
    vizToggleButtonSetRunning(true);
    setText("status-text", "Stream live iniciado");
    setVizLive(true);
  } catch (err) {
    setText("status-text", `Error live: ${String(err)}`);
  }
}

async function refreshLabelingOverview() {
  try {
    const res = await window.pywebview.api.get_labeling_overview();
    if (!res?.ok) {
      setText("status-text", `Error etiquetado: ${res?.error || "error"}`);
      return;
    }
    setText("label-total", String(res.total_images ?? 0));
    setText("label-done", String(res.labeled_images ?? 0));
    setText("label-pending", String(res.pending_images ?? 0));
    labelImageItems = Array.isArray(res.items) ? res.items : [];
    renderLabelImageDropdown();

    const classesEditor = document.getElementById("classes-editor");
    const classes = Array.isArray(res.classes) ? res.classes : [];
    if (classesEditor) {
      classesEditor.value = classes.join("\n");
    }
    refreshLabelClassSelector(classes);

    if (labelImageValue) {
      await loadLabelCanvasPayload();
    } else {
      setCanvasEmpty("label-canvas", "Selecciona una imagen");
      setLabelCanvasMeta("Canvas: sin imagen");
    }
  } catch (err) {
    setText("status-text", `Error overview etiquetado: ${String(err)}`);
  }
}

async function loadSelectedLabelText() {
  if (!labelImageValue) {
    setText("status-text", "Selecciona una imagen primero");
    return;
  }
  try {
    const res = await window.pywebview.api.get_label_text(labelImageValue);
    if (!res?.ok) {
      setText("status-text", `No se pudo cargar label: ${res?.error || "error"}`);
      return;
    }
    const editor = document.getElementById("label-text-editor");
    if (editor) editor.value = String(res.text || "");
    labelCanvasBoxes = parseYoloText(String(res.text || ""));
    labelCanvasSelectedBox = -1;
    syncCurrentLabelCountersFromBoxes();
    renderLabelCanvas();
    setText("status-text", `Label cargado: ${labelImageValue}`);
  } catch (err) {
    setText("status-text", `Error cargando label: ${String(err)}`);
  }
}

async function saveSelectedLabelText() {
  if (!labelImageValue) {
    setText("status-text", "Selecciona una imagen primero");
    return;
  }
  const editor = document.getElementById("label-text-editor");
  const text = editor ? editor.value : "";
  try {
    const res = await window.pywebview.api.save_label_text(labelImageValue, text);
    if (!res?.ok) {
      setText("status-text", `No se pudo guardar label: ${res?.error || "error"}`);
      return;
    }
    setText("status-text", `Label guardado: ${labelImageValue}`);
    labelCanvasBoxes = parseYoloText(text);
    labelCanvasSelectedBox = -1;
    syncCurrentLabelCountersFromBoxes();
    renderLabelCanvas();
    await refreshLabelingOverview();
  } catch (err) {
    setText("status-text", `Error guardando label: ${String(err)}`);
  }
}

async function saveClassesFile() {
  const editor = document.getElementById("classes-editor");
  const text = editor ? editor.value : "";
  try {
    const res = await window.pywebview.api.save_classes(text);
    if (!res?.ok) {
      setText("status-text", `No se pudo guardar classes: ${res?.error || "error"}`);
      return;
    }
    setText("status-text", "classes.txt guardado");
    await refreshLabelingOverview();
  } catch (err) {
    setText("status-text", `Error classes: ${String(err)}`);
  }
}

function trainButtonSetRunning(running) {
  const btn = document.getElementById("btn-train-toggle");
  if (!btn) return;
  btn.textContent = running ? "PARAR" : "INICIAR";
  btn.classList.toggle("btn-danger", !!running);
  btn.classList.toggle("btn-success", !running);
}

function appendTrainLog(text) {
  const log = document.getElementById("train-log");
  if (!log) return;
  log.textContent += String(text || "");
  if (log.textContent.length > 80000) log.textContent = log.textContent.slice(-52000);
  log.scrollTop = log.scrollHeight;
}

function setTrainMetric(id, value, digits = 4) {
  const el = document.getElementById(id);
  if (!el) return;
  if (value == null || Number.isNaN(Number(value))) {
    el.textContent = "-";
    return;
  }
  el.textContent = Number(value).toFixed(digits);
}

function renderTrainMetrics(metrics) {
  const m = metrics || {};
  const epochEl = document.getElementById("train-m-epoch");
  if (epochEl) {
    epochEl.textContent = (m.epoch == null || Number.isNaN(Number(m.epoch))) ? "-" : String(Math.max(0, Math.floor(Number(m.epoch))));
  }
  setTrainMetric("train-m-box", m.box_loss, 4);
  setTrainMetric("train-m-cls", m.cls_loss, 4);
  setTrainMetric("train-m-dfl", m.dfl_loss, 4);
  setTrainMetric("train-m-prec", m.precision, 4);
  setTrainMetric("train-m-rec", m.recall, 4);
  setTrainMetric("train-m-map50", m.map50, 4);
  setTrainMetric("train-m-map5095", m.map5095, 4);
}

// ── Mining Bot ──────────────────────────────────────────────────────────

let botProcItems = [];
let botProcValue = "";
let botPollId = null;
let botLogSeq = 0;

function renderBotProcDropdown() {
  const btn = document.getElementById("bot-proc-btn");
  const menu = document.getElementById("bot-proc-menu");
  if (!btn || !menu) return;
  if (!Array.isArray(botProcItems) || botProcItems.length === 0) {
    botProcValue = "";
    btn.textContent = "(sin procesos)";
    menu.innerHTML = '<button type="button" class="dd-item">(sin procesos)</button>';
    return;
  }
  if (!botProcItems.some(x => String(x.pid) === String(botProcValue))) {
    botProcValue = String(botProcItems[0].pid);
  }
  const selected = botProcItems.find(x => String(x.pid) === String(botProcValue));
  btn.textContent = selected ? `${selected.name} (${selected.pid})` : "(sin procesos)";
  menu.innerHTML = botProcItems
    .map(it => {
      const active = String(it.pid) === String(botProcValue) ? " active" : "";
      return `<button type="button" class="dd-item${active}" data-pid="${it.pid}">${escapeHtml(it.name)} (${it.pid})</button>`;
    }).join("");
  menu.querySelectorAll(".dd-item[data-pid]").forEach(node => {
    node.addEventListener("click", () => {
      botProcValue = String(node.getAttribute("data-pid") || "");
      renderBotProcDropdown();
      closeAllDropdowns();
    });
  });
}

async function refreshBotProcessList() {
  try {
    await refreshProcessList();
  } catch (_) {}
}

function botToggleButtonSetRunning(running) {
  const btn = document.getElementById("btn-bot-toggle");
  if (!btn) return;
  btn.textContent = running ? "PARAR BOT" : "INICIAR BOT";
  btn.classList.toggle("btn-danger", !!running);
  btn.classList.toggle("btn-success", !running);
}

function updateBotStateDots(state) {
  const map = { idle: "bot-dot-idle", mining: "bot-dot-mining", wait_respawn: "bot-dot-wait", picking: "bot-dot-picking" };
  for (const [s, id] of Object.entries(map)) {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("active", state === s);
  }
  setText("bot-state-label", `Estado: ${state}`);
}

async function pollBotStatus() {
  try {
    const res = await window.pywebview.api.poll_mining_bot(botLogSeq);
    if (!res?.ok) return;
    setText("bot-status", String(res.status || "Idle"));
    botToggleButtonSetRunning(!!res.running);
    updateBotStateDots(String(res.state || "idle"));
    setText("bot-state-label", `Estado: ${res.state || "idle"} | Motion: ${res.motion ?? 0}`);
    if (Array.isArray(res.lines) && res.lines.length > 0) {
      const log = document.getElementById("bot-log");
      if (log) {
        const prev = log.textContent || "";
        log.textContent = prev + (prev ? "\n" : "") + res.lines.join("\n");
        log.scrollTop = log.scrollHeight;
      }
    }
    botLogSeq = Number(res.seq || botLogSeq);
    if (!res.running && botPollId) {
      clearInterval(botPollId);
      botPollId = null;
    }
  } catch (_) {}
}

async function botToggle() {
  try {
    const current = await window.pywebview.api.poll_mining_bot(botLogSeq);
    if (current?.running) {
      await window.pywebview.api.stop_mining_bot();
      setText("status-text", "Deteniendo bot...");
      return;
    }
    const pid = Number(botProcValue || 0);
    if (!pid) {
      setText("status-text", "Selecciona un proceso de Metin2 primero");
      return;
    }
    const payload = {
      pid,
      weights: String(document.getElementById("bot-model")?.value || ""),
      conf: Number(document.getElementById("bot-conf")?.value || 0.50),
      mine_key: String(document.getElementById("bot-mine-key")?.value || "space"),
      pick_key: String(document.getElementById("bot-pick-key")?.value || "z"),
      mine_cooldown: Number(document.getElementById("bot-mine-cooldown")?.value || 2.0),
      pick_cooldown: Number(document.getElementById("bot-pick-cooldown")?.value || 2.0),
      vote_window: Number(document.getElementById("bot-vote-window")?.value || 8),
      vote_threshold: Number(document.getElementById("bot-vote-threshold")?.value || 5),
      motion_threshold: Number(document.getElementById("bot-motion-threshold")?.value || 8),
    };
    const res = await window.pywebview.api.start_mining_bot(payload);
    if (!res?.ok) {
      setText("status-text", `No se pudo iniciar bot: ${res?.error || "error"}`);
      return;
    }
    const log = document.getElementById("bot-log");
    if (log) log.textContent = "";
    botLogSeq = 0;
    if (botPollId) clearInterval(botPollId);
    botPollId = setInterval(pollBotStatus, 500);
    setText("status-text", "Bot de mineria iniciado");
  } catch (err) {
    setText("status-text", `Error bot: ${String(err)}`);
  }
}

async function refreshBotLatestModel() {
  try {
    const input = document.getElementById("bot-model");
    if (!input || !window.pywebview?.api) return;
    const current = String(input.value || "").trim();
    if (current) return;
    const mdl = await window.pywebview.api.get_latest_best_model();
    if (mdl?.ok && mdl?.path) input.value = String(mdl.path);
  } catch (_) {}
}

// ── Fishing Bot ──────────────────────────────────────────────────────────

let fishProcItems = [];
let fishProcValue = "";
let fishPollId = null;
let fishLogSeq = 0;

function renderFishProcDropdown() {
  const btn = document.getElementById("fish-proc-btn");
  const menu = document.getElementById("fish-proc-menu");
  if (!btn || !menu) return;
  if (!Array.isArray(fishProcItems) || fishProcItems.length === 0) {
    fishProcValue = "";
    btn.textContent = "(sin procesos)";
    menu.innerHTML = '<button type="button" class="dd-item">(sin procesos)</button>';
    return;
  }
  if (!fishProcItems.some(x => String(x.pid) === String(fishProcValue))) {
    fishProcValue = String(fishProcItems[0].pid);
  }
  const selected = fishProcItems.find(x => String(x.pid) === String(fishProcValue));
  btn.textContent = selected ? `${selected.name} (${selected.pid})` : "(sin procesos)";
  menu.innerHTML = fishProcItems
    .map(it => {
      const active = String(it.pid) === String(fishProcValue) ? " active" : "";
      return `<button type="button" class="dd-item${active}" data-pid="${it.pid}">${escapeHtml(it.name)} (${it.pid})</button>`;
    }).join("");
  menu.querySelectorAll(".dd-item[data-pid]").forEach(node => {
    node.addEventListener("click", () => {
      fishProcValue = String(node.getAttribute("data-pid") || "");
      renderFishProcDropdown();
      closeAllDropdowns();
    });
  });
}

async function refreshFishProcessList() {
  try {
    await refreshProcessList();
  } catch (_) {}
}

function fishToggleButtonSetRunning(running) {
  const btn = document.getElementById("btn-fish-toggle");
  if (!btn) return;
  btn.textContent = running ? "PARAR BOT" : "INICIAR BOT";
  btn.classList.toggle("btn-danger", !!running);
  btn.classList.toggle("btn-success", !running);
}

function updateFishStateDots(state) {
  const map = { idle: "fish-dot-idle", bait: "fish-dot-bait", casting: "fish-dot-casting", waiting: "fish-dot-waiting", catching: "fish-dot-catching" };
  for (const [s, id] of Object.entries(map)) {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("active", state === s);
  }
  setText("fish-state-label", `Estado: ${state}`);
}

async function pollFishStatus() {
  try {
    const res = await window.pywebview.api.poll_fishing_bot(fishLogSeq);
    if (!res?.ok) return;
    setText("fish-status", String(res.status || "Idle"));
    fishToggleButtonSetRunning(!!res.running);
    updateFishStateDots(String(res.state || "idle"));
    setText("fish-state-label", `Estado: ${res.state || "idle"}`);
    if (Array.isArray(res.lines) && res.lines.length > 0) {
      const log = document.getElementById("fish-log");
      if (log) {
        const prev = log.textContent || "";
        log.textContent = prev + (prev ? "\n" : "") + res.lines.join("\n");
        log.scrollTop = log.scrollHeight;
      }
    }
    fishLogSeq = Number(res.seq || fishLogSeq);
    if (!res.running && fishPollId) {
      clearInterval(fishPollId);
      fishPollId = null;
    }
  } catch (_) {}
}

async function fishToggle() {
  try {
    const current = await window.pywebview.api.poll_fishing_bot(fishLogSeq);
    if (current?.running) {
      await window.pywebview.api.stop_fishing_bot();
      setText("status-text", "Deteniendo bot de pesca...");
      return;
    }
    const pid = Number(fishProcValue || 0);
    if (!pid) {
      setText("status-text", "Selecciona un proceso de Metin2 primero");
      return;
    }
    const payload = {
      pid,
      weights: String(document.getElementById("fish-model")?.value || ""),
      conf: Number(document.getElementById("fish-conf")?.value || 0.50),
      bait_key: String(document.getElementById("fish-bait-key")?.value || "f1"),
      cast_key: String(document.getElementById("fish-cast-key")?.value || "space"),
    };
    const res = await window.pywebview.api.start_fishing_bot(payload);
    if (!res?.ok) {
      setText("status-text", `No se pudo iniciar bot pesca: ${res?.error || "error"}`);
      return;
    }
    const log = document.getElementById("fish-log");
    if (log) log.textContent = "";
    fishLogSeq = 0;
    if (fishPollId) clearInterval(fishPollId);
    fishPollId = setInterval(pollFishStatus, 500);
    setText("status-text", "Bot de pesca iniciado");
  } catch (err) {
    setText("status-text", `Error bot pesca: ${String(err)}`);
  }
}

async function refreshFishLatestModel() {
  try {
    const input = document.getElementById("fish-model");
    if (!input || !window.pywebview?.api) return;
    const current = String(input.value || "").trim();
    if (current) return;
    const mdl = await window.pywebview.api.get_latest_best_model();
    if (mdl?.ok && mdl?.path) input.value = String(mdl.path);
  } catch (_) {}
}

async function trainToggle() {
  try {
    const current = await window.pywebview.api.poll_training_log(trainLogSeq);
    if (current?.running) {
      const resStop = await window.pywebview.api.stop_training();
      if (!resStop?.ok) {
        setText("status-text", `No se pudo detener: ${resStop?.error || "error"}`);
      } else {
        setText("status-text", "Deteniendo entrenamiento...");
      }
      return;
    }

    const payload = {
      model: String(document.getElementById("train-model")?.value || "yolo26n.pt"),
      epochs: Number(document.getElementById("train-epochs")?.value || 80),
      imgsz: Number(document.getElementById("train-imgsz")?.value || 1280),
      batch: Number(document.getElementById("train-batch")?.value || 32),
      workers: Number(document.getElementById("train-workers")?.value || 0),
      project: String(document.getElementById("train-project")?.value || "runs"),
      name: String(document.getElementById("train-name")?.value || "metin2_veta_mineral"),
      cls: Number(document.getElementById("train-cls")?.value || 1.5),
      close_mosaic: Number(document.getElementById("train-close-mosaic")?.value || 20),
      label_smoothing: Number(document.getElementById("train-label-smoothing")?.value || 0.1),
      mixup: Number(document.getElementById("train-mixup")?.value || 0.15),
      copy_paste: Number(document.getElementById("train-copy-paste")?.value || 0.1),
      dropout: Number(document.getElementById("train-dropout")?.value || 0.1),
    };

    const res = await window.pywebview.api.start_training(payload);
    if (!res?.ok) {
      setText("status-text", `No se pudo iniciar entrenamiento: ${res?.error || "error"}`);
      return;
    }
    const log = document.getElementById("train-log");
    if (log) log.textContent = "";
    trainLogSeq = 0;
    renderTrainMetrics({});
    setText("status-text", "Entrenamiento iniciado");
    trainButtonSetRunning(true);
  } catch (err) {
    setText("status-text", `Error entrenamiento: ${String(err)}`);
  }
}

async function runSplit(mode) {
  try {
    setText("status-text", `Ejecutando split (${mode})...`);
    const res = await window.pywebview.api.run_split(mode);
    if (!res?.ok) {
      setText("status-text", `Split fallo: ${res?.error || "error"}`);
      return;
    }
    appendTrainLog(`[SPLIT] ${res.output || "Split completado"}\n`);
    setText("status-text", `Split ${mode} completado`);
    await refreshSnapshot();
  } catch (err) {
    setText("status-text", `Error split: ${String(err)}`);
  }
}

async function pollTraining() {
  try {
    const res = await window.pywebview.api.poll_training_log(trainLogSeq);
    if (!res?.ok) return;

    const lines = Array.isArray(res.lines) ? res.lines : [];
    lines.forEach((row) => appendTrainLog(row.line || ""));
    trainLogSeq = Number(res.next_seq || trainLogSeq || 0);

    const pct = Number(res.progress || 0);
    setMeter("train-meter-bar", pct, "progress");
    setText("train-status", String(res.status || "Idle"));
    setText("train-eta", `ETA ${String(res.eta || "--:--")}`);
    renderTrainMetrics(res.metrics || {});
    trainButtonSetRunning(!!res.running);
  } catch (err) {
    setText("status-text", `Error polling train: ${String(err)}`);
  }
}

function startTrainPolling() {
  if (trainPollId != null) clearInterval(trainPollId);
  trainPollId = setInterval(pollTraining, 450);
}

async function runVizInference() {
  await vizLiveToggle();
}

function startPolling() {
  if (timerId != null) clearInterval(timerId);
  timerId = setInterval(refreshSnapshot, 2000);
}

window.addEventListener("pywebviewready", async () => {
  document.getElementById("btn-refresh")?.addEventListener("click", refreshSnapshot);
  document.getElementById("btn-open-tk")?.addEventListener("click", openTkApp);

  document.getElementById("btn-refresh-procs")?.addEventListener("click", refreshProcessList);
  document.getElementById("btn-open-capture-folder")?.addEventListener("click", () => openFolder("images_raw"));
  document.getElementById("btn-capture-toggle")?.addEventListener("click", captureToggle);

  document.getElementById("btn-label-refresh")?.addEventListener("click", refreshLabelingOverview);
  document.getElementById("btn-label-open-raw")?.addEventListener("click", () => openFolder("images_raw"));
  document.getElementById("btn-label-open-tk")?.addEventListener("click", openTkApp);
  document.getElementById("btn-label-prev")?.addEventListener("click", () => stepLabelImage(-1));
  document.getElementById("btn-label-next")?.addEventListener("click", () => stepLabelImage(1));
  document.getElementById("btn-label-last-unlabeled")?.addEventListener("click", jumpToLastUnlabeledImage);
  document.getElementById("btn-classes-save")?.addEventListener("click", saveClassesFile);
  document.getElementById("btn-label-load")?.addEventListener("click", loadSelectedLabelText);
  document.getElementById("btn-label-save")?.addEventListener("click", saveSelectedLabelText);
  document.getElementById("btn-label-box-undo")?.addEventListener("click", undoLabelBox);
  document.getElementById("btn-label-box-delete")?.addEventListener("click", deleteSelectedLabelBox);
  document.getElementById("btn-label-view-reset")?.addEventListener("click", () => {
    resetLabelView();
    renderLabelCanvas();
  });
  document.getElementById("btn-label-box-save")?.addEventListener("click", saveCanvasBoxes);
  document.getElementById("btn-autolabel")?.addEventListener("click", autoLabelCurrent);
  document.getElementById("btn-autolabel-all")?.addEventListener("click", autoLabelAllPending);
  document.getElementById("label-class-id")?.addEventListener("change", (ev) => {
    labelCanvasSelectedClass = Math.max(0, Number(ev?.target?.value || 0) || 0);
    if (labelCanvasSelectedBox >= 0 && labelCanvasSelectedBox < labelCanvasBoxes.length) {
      pushLabelHistory();
      labelCanvasBoxes[labelCanvasSelectedBox].class_id = labelCanvasSelectedClass;
      syncLabelTextFromBoxes();
      renderLabelCanvas();
    }
  });
  document.getElementById("classes-editor")?.addEventListener("input", () => {
    const classes = getLabelClasses();
    refreshLabelClassSelector(classes);
    renderLabelCanvas();
  });

  document.getElementById("btn-train-toggle")?.addEventListener("click", trainToggle);
  document.getElementById("btn-train-split-copy")?.addEventListener("click", () => runSplit("copy"));
  document.getElementById("btn-train-split-move")?.addEventListener("click", () => runSplit("move"));

  document.getElementById("btn-viz-open-runs")?.addEventListener("click", () => openFolder("runs"));
  document.getElementById("btn-viz-live-toggle")?.addEventListener("click", vizLiveToggle);
  document.getElementById("btn-viz-refresh-procs")?.addEventListener("click", refreshVizProcessList);
  document.getElementById("btn-viz-refresh-preview")?.addEventListener("click", refreshVizLiveFrame);
  document.getElementById("btn-viz-live")?.addEventListener("click", () => setVizLive(!vizLiveEnabled));
  document.getElementById("viz-fps")?.addEventListener("input", () => {
    void pushVizRuntimeParams();
    if (vizLiveEnabled) setVizLive(true);
  });
  document.getElementById("viz-conf")?.addEventListener("input", () => { void pushVizRuntimeParams(); });

  document.getElementById("btn-bot-toggle")?.addEventListener("click", botToggle);
  document.getElementById("btn-bot-refresh-procs")?.addEventListener("click", refreshBotProcessList);

  document.getElementById("btn-fish-toggle")?.addEventListener("click", fishToggle);
  document.getElementById("btn-fish-refresh-procs")?.addEventListener("click", refreshFishProcessList);

  document.getElementById("btn-settings-refresh")?.addEventListener("click", refreshSnapshot);
  document.getElementById("btn-open-project")?.addEventListener("click", () => openFolder("project"));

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
      if (!isOpen) parent.classList.add("open");
    });
  });

  document.addEventListener("click", () => closeAllDropdowns());

  document.getElementById("confirm-cancel")?.addEventListener("click", () => resolveConfirm(false));
  document.getElementById("confirm-accept")?.addEventListener("click", () => resolveConfirm(true));
  document.getElementById("confirm-modal")?.addEventListener("click", (ev) => {
    if (ev.target && ev.target.id === "confirm-modal") resolveConfirm(false);
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") resolveConfirm(false);

    const activeTag = String(document.activeElement?.tagName || "").toLowerCase();
    const typing = activeTag === "textarea" || activeTag === "input";

    if (isLabelTabActive()) {
      if (ev.ctrlKey && (ev.key === "s" || ev.key === "S")) {
        ev.preventDefault();
        void saveCanvasBoxes();
      }
      if (ev.ctrlKey && (ev.key === "z" || ev.key === "Z") && ev.shiftKey) {
        ev.preventDefault();
        redoLabelEdit();
      } else if (ev.ctrlKey && (ev.key === "z" || ev.key === "Z")) {
        ev.preventDefault();
        undoLabelEdit();
      }

      if (!typing) {
        const k = String(ev.key || "").toLowerCase();
        if (k === "n") {
          ev.preventDefault();
          stepLabelImage(1);
        } else if (k === "p") {
          ev.preventDefault();
          stepLabelImage(-1);
        } else if (k === "x") {
          ev.preventDefault();
          undoLabelBox();
        } else if (k === "c") {
          ev.preventDefault();
          nextLabelClass();
        } else if (/^[0-9]$/.test(k)) {
          const idx = Number(k);
          labelCanvasSelectedClass = idx;
          const sel = document.getElementById("label-class-id");
          if (sel) sel.value = String(idx);
          if (labelCanvasSelectedBox >= 0 && labelCanvasSelectedBox < labelCanvasBoxes.length) {
            pushLabelHistory();
            labelCanvasBoxes[labelCanvasSelectedBox].class_id = idx;
            syncLabelTextFromBoxes();
            renderLabelCanvas();
          }
        }
      }
    }

    if (ev.key === "Delete" || ev.key === "Backspace") {
      if (!typing) {
        deleteSelectedLabelBox();
      }
    }
  });

  renderKeyDropdown();
  bindLabelCanvasInteractions();
  setCanvasEmpty("label-canvas", "Selecciona una imagen");
  setCanvasEmpty("viz-canvas", "Sin preview");
  activateTab("resumen");
  startClockTicker();

  await refreshProcessList();
  await refreshVizProcessList();
  await refreshVizLatestModel(true);
  await refreshLabelingOverview();
  await refreshSnapshot();
  await pollCapture();
  await pollTraining();
  await refreshVizLiveFrame();

  startPolling();
  startCapturePolling();
  startTrainPolling();
  setVizLive(true);
});
