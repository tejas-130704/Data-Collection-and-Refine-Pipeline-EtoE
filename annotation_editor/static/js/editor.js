/**
 * Annotation Editor – editor.js (Struct2)
 * Client-side engine for Struct2 grouped annotation format.
 */

"use strict";

// ---------------------------------------------------------------------------
// URL prefix support  (set by the template when running behind a proxy)
// BASE is '' when running standalone, '/editor' when behind FastAPI proxy.
// ---------------------------------------------------------------------------
const BASE = (typeof window.EDITOR_BASE === "string") ? window.EDITOR_BASE : "";
function apiUrl(path) {
  // path must start with /
  return BASE + path;
}

const state = {
  frameIndices: [],
  currentPos: 0,
  currentFramePos: 0,
  renderItems: [],
  selectedIds: new Set(),
  tool: "select",
  concepts: [],
  classColors: {},
  geometry: { line_xyxy: null, line_equirect_xyxy: null, width_m: null, encroachment: false },
  geometrySelected: false,
  canvas: null,
  ctx: null,
  img: new Image(),
  imgLoaded: false,
  imgNatW: 1,
  imgNatH: 1,
  scale: 1,
  offX: 0,
  offY: 0,
  drag: null,
  drawStart: null,
  drawRect: null,
  lineDrawStart: null,
  lineDrawCurrent: null,
  lineDrag: null,
  dirty: false,
  taskMode: null,
  logPath: null,
  savedFramePositions: [],
  lastModifiedFramePos: null,
  history: { undo: {}, redo: {} },
  globalHistory: { undo: [], redo: [] },
  historyApplying: false,
};

const MAX_HISTORY = 50;
const DRAW_EXTRA_CLASSES = ["drainage", "flyover", "cement patch"];
const LABEL_ALIASES = { "cement patch": "cemented patch on road" };
const LABEL_DISPLAY = { "cemented patch on road": "cement patch" };

function canonicalLabel(label) {
  const key = (label || "").trim().toLowerCase();
  return LABEL_ALIASES[key] || (label || "").trim();
}

function displayLabel(label) {
  return LABEL_DISPLAY[label] || label;
}

function isSelected(id) {
  return state.selectedIds.has(id);
}

function clearSelection() {
  state.selectedIds.clear();
}

function setSingleSelection(id) {
  state.selectedIds.clear();
  if (id) state.selectedIds.add(id);
}

function toggleSelection(id) {
  if (state.selectedIds.has(id)) state.selectedIds.delete(id);
  else state.selectedIds.add(id);
}

function getPrimarySelection() {
  const ids = [...state.selectedIds];
  return ids.length ? ids[0] : null;
}

window.addEventListener("DOMContentLoaded", () => {
  state.canvas = document.getElementById("main-canvas");
  state.ctx = state.canvas.getContext("2d");

  // New survey-list flow: show the survey screen on load.
  // The old setup modal remains in the DOM but is hidden.
  document.getElementById("survey-screen").classList.remove("hidden");
  document.getElementById("setup-modal").classList.add("hidden");
  loadSurveyList();

  document.querySelectorAll("#setup-frames, #setup-json, #setup-output, #setup-logpath").forEach(input => {
    input.addEventListener("keydown", e => {
      if (e.key === "Enter") submitSetup();
    });
  });

  bindCanvasEvents();
  bindKeyboard();
  initGeometryPanelState();
  window.addEventListener("resize", onResize);
});

function selectMode(mode) {
  state.taskMode = mode;
  document.getElementById("mode-picker").classList.add("hidden");
  document.getElementById("modal-actions").classList.remove("hidden");
  document.getElementById("setup-error").classList.add("hidden");

  const sub = document.getElementById("modal-sub");
  if (mode === "new") {
    sub.textContent = "Configure your dataset paths to start a new task";
    sub.style.color = "";
    document.getElementById("new-task-fields").classList.remove("hidden");
    document.getElementById("continue-task-fields").classList.add("hidden");
    document.getElementById("btn-load-text").textContent = "Start New Task";
    setTimeout(() => document.getElementById("setup-frames").focus(), 50);
  } else {
    sub.textContent = "Provide the log file path to resume where you left off";
    sub.style.color = "var(--green)";
    document.getElementById("continue-task-fields").classList.remove("hidden");
    document.getElementById("new-task-fields").classList.add("hidden");
    document.getElementById("btn-load-text").textContent = "Resume Task";
    setTimeout(() => document.getElementById("setup-logpath").focus(), 50);
  }
}

function backToModePicker() {
  state.taskMode = null;
  document.getElementById("mode-picker").classList.remove("hidden");
  document.getElementById("modal-actions").classList.add("hidden");
  document.getElementById("new-task-fields").classList.add("hidden");
  document.getElementById("continue-task-fields").classList.add("hidden");
  document.getElementById("setup-error").classList.add("hidden");
  document.getElementById("continue-info").classList.add("hidden");
  const sub = document.getElementById("modal-sub");
  sub.textContent = "Choose how you want to start";
  sub.style.color = "";
}

function showSetup() {
  state.taskMode = null;
  document.getElementById("mode-picker").classList.remove("hidden");
  document.getElementById("modal-actions").classList.add("hidden");
  document.getElementById("new-task-fields").classList.add("hidden");
  document.getElementById("continue-task-fields").classList.add("hidden");
  document.getElementById("setup-error").classList.add("hidden");
  document.getElementById("continue-info").classList.add("hidden");
  document.getElementById("modal-sub").textContent = "Choose how you want to start";
  document.getElementById("setup-modal").classList.remove("hidden");
}

async function submitSetup() {
  if (state.taskMode === "new") await startNewTask();
  else if (state.taskMode === "continue") await continueTask();
}

async function startNewTask() {
  const framesDir = document.getElementById("setup-frames").value.trim();
  const jsonPath = document.getElementById("setup-json").value.trim();
  const outputDir = document.getElementById("setup-output").value.trim();
  const errEl = document.getElementById("setup-error");
  const btn = document.getElementById("btn-load-dataset");
  const btnText = document.getElementById("btn-load-text");
  const btnSpinner = document.getElementById("btn-load-spinner");

  errEl.classList.add("hidden");
  btn.disabled = true;
  btnText.textContent = "Loading\u2026";
  btnSpinner.classList.remove("hidden");

  let data;
  try {
    const res = await fetch(apiUrl("/api/new_task"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ frames_dir: framesDir, json_path: jsonPath, output_dir: outputDir }),
    });
    data = await res.json();
  } catch (err) {
    data = { ok: false, errors: ["Network error: " + err.message] };
  }

  btn.disabled = false;
  btnText.textContent = "Start New Task";
  btnSpinner.classList.add("hidden");

  if (!data.ok) {
    errEl.textContent = "\u26A0 " + data.errors.join(" \u00B7 ");
    errEl.classList.remove("hidden");
    shakeModal();
    return;
  }

  state.logPath = data.log_path || null;
  state.savedFramePositions = [];
  state.taskMode = "new";
  applySetupData(data);
  hideResumeBanner();
  showLogBadge(!!state.logPath);
  document.getElementById("setup-modal").classList.add("hidden");
  document.getElementById("main-layout").classList.remove("hidden");
  loadFrame(0);
  toast("New task started \u2014 log active", "success");
}

async function continueTask() {
  const logPath = document.getElementById("setup-logpath").value.trim();
  const errEl = document.getElementById("setup-error");
  const btn = document.getElementById("btn-load-dataset");
  const btnText = document.getElementById("btn-load-text");
  const btnSpinner = document.getElementById("btn-load-spinner");

  errEl.classList.add("hidden");
  btn.disabled = true;
  btnText.textContent = "Loading\u2026";
  btnSpinner.classList.remove("hidden");

  let data;
  try {
    const res = await fetch(apiUrl("/api/continue_task"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ log_path: logPath }),
    });
    data = await res.json();
  } catch (err) {
    data = { ok: false, errors: ["Network error: " + err.message] };
  }

  btn.disabled = false;
  btnText.textContent = "Resume Task";
  btnSpinner.classList.add("hidden");

  if (!data.ok) {
    errEl.textContent = "\u26A0 " + data.errors.join(" \u00B7 ");
    errEl.classList.remove("hidden");
    shakeModal();
    return;
  }

  state.logPath = data.log_path || null;
  state.savedFramePositions = data.saved_frame_indices || [];
  state.taskMode = "continue";
  applySetupData(data);
  showLogBadge(!!state.logPath);
  document.getElementById("setup-modal").classList.add("hidden");
  document.getElementById("main-layout").classList.remove("hidden");

  const lastModified = data.last_saved_frame;
  const checkpointSource = data.checkpoint_source;
  const totalCount = state.frameIndices.length;

  let resumePos = 0;
  if (lastModified !== null && lastModified !== undefined) {
    const lastModPos = state.frameIndices.indexOf(lastModified);
    if (lastModPos === -1) {
      resumePos = Math.min(lastModified + 1, totalCount - 1);
    } else if (lastModPos >= totalCount - 1) {
      resumePos = totalCount - 1;
    } else {
      resumePos = lastModPos + 1;
    }
  }

  const sourceLabel = checkpointSource === "json_diff"
    ? "\uD83D\uDCC2 checkpoint from file comparison"
    : checkpointSource === "log"
    ? "\uD83D\uDCCB checkpoint from log"
    : "";

  const isComplete = lastModified !== null && lastModified >= totalCount - 1;

  showResumeBanner(
    isComplete
      ? `All ${totalCount} frames already processed \u2014 task complete! ${sourceLabel}`
      : lastModified === null || lastModified === undefined
      ? `No previous export found \u2014 starting from frame #${resumePos}`
      : `Resumed \u2014 last edited frame #${lastModified}, continuing from #${resumePos}  ${sourceLabel}`
  );

  loadFrame(resumePos);
  toast(isComplete ? "Task already complete!" : `Resumed from frame #${resumePos}`, "success");
}

function shakeModal() {
  const box = document.querySelector(".modal-box");
  box.style.animation = "none";
  requestAnimationFrame(() => { box.style.animation = "shake 0.4s ease"; });
}

function applySetupData(data) {
  state.frameIndices = data.frame_indices || [];
  state.concepts = data.concepts || [];
  state.classColors = data.class_colors || {};
  document.getElementById("nav-total").textContent = state.frameIndices.length;
  populateDrawClassSelect(state.concepts);
  populateClassSelect("sel-class-change", state.concepts);
}

/**
 * Bridge called by surveys.js → openSurvey() after a successful
 * /api/open_survey response. Mirrors the success path of startNewTask().
 * state.logPath stays null so old /api/log_frame_saved calls are skipped.
 */
function _editorOpenSurvey(data) {
  state.logPath = null;   // survey workflow never uses the old log route
  state.savedFramePositions = [];
  state.taskMode = "survey";
  applySetupData(data);
  hideResumeBanner();

  const gotoFrame = (data._gotoFrame !== undefined && data._gotoFrame !== null)
    ? data._gotoFrame : 0;

  if (data.resumed) {
    const status = data.status || "";
    let shortTag = "Saved state";
    let fullMsg = `Resumed ${data.vid} — continuing from last saved state`;

    if (status === "Complete") {
      shortTag = "Complete ✔";
      fullMsg = `Resumed ${data.vid} — Complete ✔ (opening last frame)`;
    } else if (status === "Incomplete" && gotoFrame > 0) {
      shortTag = `Frame ${gotoFrame}`;
      fullMsg = `Resumed ${data.vid} — Resuming at frame ${gotoFrame}`;
    }

    showResumeBanner({
      vid: data.vid,
      tag: shortTag,
      fullMsg: fullMsg,
    });
  }

  showLogBadge(false);  // event log is server-side; no client log badge needed
  document.getElementById("survey-screen").classList.add("hidden");
  document.getElementById("setup-modal").classList.add("hidden");
  document.getElementById("main-layout").classList.remove("hidden");
  loadFrame(gotoFrame);
}

function populateDrawClassSelect(concepts) {
  populateClassSelect("draw-class", concepts);
}

let _resumeBannerTimer = null;

function showResumeBanner(msg) {
  const banner = document.getElementById("resume-banner");
  const vidEl = document.getElementById("resume-vid");
  const tagEl = document.getElementById("resume-tag");
  const textEl = document.getElementById("resume-text");

  if (!banner) return;

  if (typeof msg === "object" && msg !== null) {
    if (vidEl) vidEl.textContent = msg.vid || "";
    if (tagEl) tagEl.textContent = msg.tag || "";
    if (textEl) textEl.textContent = msg.fullMsg || msg.vid || "";
    banner.title = msg.fullMsg || "";
  } else {
    if (textEl) textEl.textContent = msg;
    if (vidEl) vidEl.textContent = msg;
    banner.title = msg;
  }

  banner.classList.remove("hidden");

  // Auto-dismiss smoothly after 7 seconds
  if (_resumeBannerTimer) clearTimeout(_resumeBannerTimer);
  _resumeBannerTimer = setTimeout(() => {
    hideResumeBanner();
  }, 7000);
}

function hideResumeBanner() {
  const banner = document.getElementById("resume-banner");
  if (banner) banner.classList.add("hidden");
  if (_resumeBannerTimer) {
    clearTimeout(_resumeBannerTimer);
    _resumeBannerTimer = null;
  }
}

function showLogBadge(visible) {
  document.getElementById("log-badge").classList.toggle("hidden", !visible);
}

function openBulkDeleteModal() {
  if (state.frameIndices.length === 0) {
    toast("Load a dataset first", "error");
    return;
  }

  populateClassSelect("bulk-delete-class", state.concepts);
  const maxFrame = state.frameIndices[state.frameIndices.length - 1];
  const fromEl = document.getElementById("bulk-delete-from");
  const toEl = document.getElementById("bulk-delete-to");
  fromEl.max = maxFrame;
  toEl.max = maxFrame;
  fromEl.value = state.currentFramePos;
  toEl.value = maxFrame;

  document.getElementById("bulk-delete-error").classList.add("hidden");
  document.getElementById("bulk-delete-hint").textContent =
    `Valid frame range: 0 to ${maxFrame}. Deletes every matching object in that range.`;
  document.getElementById("bulk-delete-modal").classList.remove("hidden");
  setTimeout(() => fromEl.focus(), 50);
}

function closeBulkDeleteModal() {
  document.getElementById("bulk-delete-modal").classList.add("hidden");
  document.getElementById("bulk-delete-error").classList.add("hidden");
  const progressWrap = document.getElementById("bulk-delete-progress-wrap");
  if (progressWrap) progressWrap.classList.add("hidden");
  const btn = document.getElementById("btn-bulk-delete-confirm");
  if (btn) {
    btn.disabled = false;
    btn.textContent = "Delete";
  }
  const cancelBtn = document.getElementById("btn-bulk-delete-cancel");
  if (cancelBtn) cancelBtn.disabled = false;
}

async function submitBulkDelete() {
  const label = document.getElementById("bulk-delete-class").value;
  const fromFrame = parseInt(document.getElementById("bulk-delete-from").value, 10);
  const toFrame = parseInt(document.getElementById("bulk-delete-to").value, 10);
  const errEl = document.getElementById("bulk-delete-error");
  const btn = document.getElementById("btn-bulk-delete-confirm");
  const cancelBtn = document.getElementById("btn-bulk-delete-cancel");
  const progressWrap = document.getElementById("bulk-delete-progress-wrap");
  const progressBar = document.getElementById("bulk-delete-progress-bar");
  const progressLabel = document.getElementById("bulk-delete-progress-label");
  const progressPercent = document.getElementById("bulk-delete-progress-percent");
  const maxFrame = state.frameIndices[state.frameIndices.length - 1];

  errEl.classList.add("hidden");

  if (!label) {
    errEl.textContent = "Select a class to delete.";
    errEl.classList.remove("hidden");
    return;
  }
  if (Number.isNaN(fromFrame) || Number.isNaN(toFrame)) {
    errEl.textContent = "Enter valid from and to frame numbers.";
    errEl.classList.remove("hidden");
    return;
  }
  if (fromFrame < 0 || toFrame < 0 || fromFrame > maxFrame || toFrame > maxFrame) {
    errEl.textContent = `Frame numbers must be between 0 and ${maxFrame}.`;
    errEl.classList.remove("hidden");
    return;
  }

  // Set loading state + show progress bar
  btn.disabled = true;
  if (cancelBtn) cancelBtn.disabled = true;
  btn.textContent = "Deleting\u2026";

  if (progressWrap && progressBar && progressLabel && progressPercent) {
    progressWrap.classList.remove("hidden");
    progressBar.className = "bulk-progress-bar indeterminate";
    progressLabel.textContent = `Deleting "${displayLabel(label)}" across frames ${fromFrame}\u2013${toFrame}\u2026`;
    progressPercent.textContent = "In progress";
  }

  let data;
  try {
    const res = await fetch(apiUrl("/api/detection/bulk_delete"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ label, from_frame: fromFrame, to_frame: toFrame }),
    });

    const contentType = res.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      data = await res.json();
    } else {
      const text = await res.text();
      let errorMsg = `Server error (${res.status})`;
      if (res.status === 504) {
        errorMsg = "Gateway timeout (504): operation took longer than expected.";
      } else if (res.status === 502) {
        errorMsg = "Bad gateway (502): Editor service unavailable.";
      } else if (text) {
        errorMsg = text.slice(0, 150);
      }
      data = { ok: false, error: errorMsg };
    }
  } catch (err) {
    data = { ok: false, error: "Network error: " + err.message };
  }

  if (!data.ok) {
    if (progressWrap) progressWrap.classList.add("hidden");
    btn.disabled = false;
    if (cancelBtn) cancelBtn.disabled = false;
    btn.textContent = "Delete";
    errEl.textContent = data.error || "Bulk delete failed.";
    errEl.classList.remove("hidden");
    return;
  }

  // Success state on progress bar
  if (progressWrap && progressBar && progressLabel && progressPercent) {
    progressBar.className = "bulk-progress-bar success";
    progressBar.style.width = "100%";
    progressLabel.textContent = data.deleted_count > 0
      ? `Deleted ${data.deleted_count} object(s) across ${data.frames_affected} frame(s)!`
      : `No "${displayLabel(label)}" objects found.`;
    progressPercent.textContent = "100%";
    btn.textContent = "Done!";
  }

  // Brief pause so user can see the 100% success bar
  await new Promise((r) => setTimeout(r, 600));

  btn.disabled = false;
  if (cancelBtn) cancelBtn.disabled = false;
  btn.textContent = "Delete";

  const start = data.from_frame;
  const end = data.to_frame;

  if (data.deleted_count > 0 && data.snapshots) {
    state.globalHistory.undo.push({
      type: "bulk_delete",
      label: canonicalLabel(label),
      from_frame: start,
      to_frame: end,
      snapshots: data.snapshots,
    });
    state.globalHistory.redo.length = 0;
  }

  if (state.currentFramePos >= start && state.currentFramePos <= end) {
    if (state.lastModifiedFramePos === null || end > state.lastModifiedFramePos) {
      state.lastModifiedFramePos = end;
    }
    clearSelection();
    closeBulkDeleteModal();
    await loadFrame(state.currentPos);
  } else if (data.deleted_count > 0) {
    if (state.lastModifiedFramePos === null || end > state.lastModifiedFramePos) {
      state.lastModifiedFramePos = end;
    }
    closeBulkDeleteModal();
  } else {
    closeBulkDeleteModal();
  }

  updateHistoryButtons();

  if (data.deleted_count > 0) {
    toast(
      `Deleted ${data.deleted_count} "${displayLabel(label)}" object(s) across ${data.frames_affected} frame(s)`,
      "success"
    );
  } else {
    toast(`No "${displayLabel(label)}" objects found in frames ${start}\u2013${end}`, "error");
  }
}

function populateClassSelect(id, concepts) {
  const el = document.getElementById(id);
  el.innerHTML = "";
  const seen = new Set();
  const merged = [...concepts];
  if (id === "draw-class" || id === "sel-class-change" || id === "bulk-delete-class") {
    DRAW_EXTRA_CLASSES.forEach(label => {
      const canonical = canonicalLabel(label);
      if (!merged.includes(canonical)) merged.push(canonical);
    });
  }
  merged.sort((a, b) => displayLabel(a).localeCompare(displayLabel(b)));
  merged.forEach(c => {
    const canonical = canonicalLabel(c);
    const display = displayLabel(canonical);
    const key = display.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    const opt = document.createElement("option");
    opt.value = canonical;
    opt.textContent = display;
    el.appendChild(opt);
  });
}

async function loadFrame(pos) {
  if (state.frameIndices.length === 0) return;
  pos = Math.max(0, Math.min(pos, state.frameIndices.length - 1));
  state.currentPos = pos;
  state.currentFramePos = state.frameIndices[pos];
  clearSelection();
  state.geometrySelected = false;
  state.drag = null;
  state.lineDrag = null;
  state.drawRect = null;
  state.lineDrawStart = null;
  state.lineDrawCurrent = null;
  state.dirty = false;

  document.getElementById("nav-current").textContent = state.currentFramePos;
  const pct = state.frameIndices.length > 1
    ? (pos / (state.frameIndices.length - 1) * 100).toFixed(1)
    : 100;
  document.getElementById("progress-bar").style.width = pct + "%";
  document.getElementById("nav-jump").value = state.currentFramePos;
  updateInfoBar(null);
  updateGeometryPanel();
  updateHistoryButtons();
  showOverlay("Loading\u2026");

  const [frameData] = await Promise.all([
    fetch(apiUrl(`/api/frame/${state.currentFramePos}`)).then(r => r.json()),
    loadImage(apiUrl(`/api/frame_image/${state.currentFramePos}`)),
  ]);

  hideOverlay();

  state.renderItems = frameData.render_items || [];
  state.geometry = frameData.geometry || { line_xyxy: null, line_equirect_xyxy: null, width_m: null, encroachment: false };
  state.imgLoaded = true;

  buildDetectionList();
  updateGeometryPanel();
  updateEncroachmentBadge();
  onResize();
}

function loadImage(src) {
  return new Promise(resolve => {
    state.imgLoaded = false;
    state.img = new Image();
    state.img.onload = () => {
      state.imgNatW = state.img.naturalWidth;
      state.imgNatH = state.img.naturalHeight;
      resolve();
    };
    state.img.onerror = () => resolve();
    state.img.src = src + "?t=" + Date.now();
  });
}

function navigateFrame(delta) {
  loadFrame(state.currentPos + delta);
}

function jumpToFrame() {
  const val = parseInt(document.getElementById("nav-jump").value, 10);
  if (isNaN(val)) return;
  const idx = state.frameIndices.indexOf(val);
  if (idx !== -1) {
    loadFrame(idx);
    return;
  }
  let nearest = 0;
  let bestDist = Infinity;
  state.frameIndices.forEach((fi, pos) => {
    const d = Math.abs(fi - val);
    if (d < bestDist) {
      bestDist = d;
      nearest = pos;
    }
  });
  loadFrame(nearest);
}

function setTool(tool) {
  state.tool = tool;
  document.getElementById("tool-select").classList.toggle("active", tool === "select");
  document.getElementById("tool-draw").classList.toggle("active", tool === "draw");
  document.getElementById("tool-geometry").classList.toggle("active", tool === "geometry");
  document.getElementById("draw-class-row").classList.toggle("hidden", tool !== "draw");

  state.lineDrawStart = null;
  state.lineDrawCurrent = null;
  state.lineDrag = null;

  state.canvas.style.cursor = (tool === "draw" || tool === "geometry") ? "crosshair" : "default";
  rerenderCanvas();
}

function onResize() {
  const wrap = document.getElementById("canvas-wrap");
  const W = wrap.clientWidth;
  const H = wrap.clientHeight;
  state.canvas.width = W;
  state.canvas.height = H;
  computeTransform(W, H);
  rerenderCanvas();
}

function computeTransform(W, H) {
  const iw = state.imgNatW;
  const ih = state.imgNatH;
  const scale = Math.min(W / iw, H / ih);
  state.scale = scale;
  state.offX = (W - iw * scale) / 2;
  state.offY = (H - ih * scale) / 2;
}

function rerenderCanvas() {
  const ctx = state.ctx;
  const W = state.canvas.width;
  const H = state.canvas.height;
  ctx.clearRect(0, 0, W, H);
  ctx.fillStyle = "#111318";
  ctx.fillRect(0, 0, W, H);
  if (!state.imgLoaded) return;

  const { scale, offX, offY, imgNatW, imgNatH } = state;
  ctx.drawImage(state.img, offX, offY, imgNatW * scale, imgNatH * scale);

  state.renderItems.forEach(det => {
    const selected = isSelected(det._local_id);
    drawDetection(ctx, det, selected, scale, offX, offY);
  });

  if (state.tool === "draw" && state.drawRect) {
    const { x, y, w, h } = state.drawRect;
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2;
    ctx.setLineDash([6, 3]);
    ctx.strokeRect(x, y, w, h);
    ctx.setLineDash([]);
  }

  if (state.selectedIds.size > 0 && state.tool === "select") {
    state.renderItems.forEach(det => {
      if (isSelected(det._local_id)) drawHandles(ctx, det, scale, offX, offY);
    });
  }

  drawGeometryLine(ctx, state.geometry, state.geometrySelected, scale, offX, offY);

  if (state.tool === "geometry" && state.lineDrawStart && state.lineDrawCurrent) {
    const p1 = canvasToImage(state.lineDrawStart.cx, state.lineDrawStart.cy);
    const p2 = canvasToImage(state.lineDrawCurrent.cx, state.lineDrawCurrent.cy);
    drawRawLine(ctx, p1.x, p1.y, p2.x, p2.y, scale, offX, offY, "#ffd700", 2, [6, 4]);
  }
}

function drawDetection(ctx, det, isSelected, scale, offX, offY) {
  const box = det.box_xyxy;
  if (!box || box.length < 4) return;
  const [x1, y1, x2, y2] = box;
  const cx = x1 * scale + offX;
  const cy = y1 * scale + offY;
  const cw = (x2 - x1) * scale;
  const ch = (y2 - y1) * scale;
  const color = getColor(det._color || det.label);

  ctx.strokeStyle = color;
  ctx.lineWidth = isSelected ? 3 : 2;
  ctx.setLineDash(isSelected ? [5, 3] : []);
  ctx.strokeRect(cx, cy, cw, ch);
  ctx.setLineDash([]);

  let label = displayLabel(det.label);
  if (det.score != null) label += ` ${det.score.toFixed(2)}`;

  ctx.font = "bold 11px 'Segoe UI', monospace";
  const tw = ctx.measureText(label).width;
  const th = 13;
  const tx = cx;
  const ty = cy - th - 2 < 0 ? cy + 2 : cy - th - 2;
  ctx.fillStyle = color;
  ctx.fillRect(tx, ty, tw + 6, th + 4);
  ctx.fillStyle = "#ffffff";
  ctx.fillText(label, tx + 3, ty + th);
}

function drawHandles(ctx, det, scale, offX, offY) {
  const box = det.box_xyxy;
  if (!box) return;
  const handles = getHandlePositions(box[0], box[1], box[2], box[3], scale, offX, offY);
  ctx.fillStyle = "#ffffff";
  ctx.strokeStyle = "#000000";
  ctx.lineWidth = 1;
  handles.forEach(([hx, hy]) => {
    ctx.beginPath();
    ctx.arc(hx, hy, 5, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();
  });
}

function getColor(colorOrLabel) {
  if (Array.isArray(colorOrLabel)) {
    return `rgb(${colorOrLabel[0]},${colorOrLabel[1]},${colorOrLabel[2]})`;
  }
  if (typeof colorOrLabel === "string") {
    const c = state.classColors[colorOrLabel];
    if (Array.isArray(c)) {
      return `rgb(${c[0]},${c[1]},${c[2]})`;
    }
    if (typeof c === "string") {
      return c;
    }
    if (colorOrLabel.startsWith("#") || colorOrLabel.startsWith("rgb")) {
      return colorOrLabel;
    }
    return "#aaaaaa";
  }
  return "#aaaaaa";
}

function getHandlePositions(x1, y1, x2, y2, scale, offX, offY) {
  const cx1 = x1 * scale + offX;
  const cy1 = y1 * scale + offY;
  const cx2 = x2 * scale + offX;
  const cy2 = y2 * scale + offY;
  const mx = (cx1 + cx2) / 2;
  const my = (cy1 + cy2) / 2;
  return [
    [cx1, cy1], [mx, cy1], [cx2, cy1],
    [cx2, my],
    [cx2, cy2], [mx, cy2], [cx1, cy2],
    [cx1, my],
  ];
}

const HANDLE_CURSORS = [
  "nw-resize", "n-resize", "ne-resize",
  "e-resize",
  "se-resize", "s-resize", "sw-resize",
  "w-resize",
];
const HANDLE_EDGE = [
  [true, true, false, false],
  [false, true, false, false],
  [false, true, true, false],
  [false, false, true, false],
  [false, false, true, true],
  [false, false, false, true],
  [true, false, false, true],
  [true, false, false, false],
];

function geometryRawLine(geom) {
  if (!geom) return null;
  return geom.line_equirect_xyxy || geom.line_xyxy || null;
}

function geometryDisplayLine(geom) {
  if (!geom || !geom.encroachment) return null;
  return geometryRawLine(geom);
}

function drawGeometryLine(ctx, geometry, isSelected, scale, offX, offY) {
  const pts = geometryDisplayLine(geometry);
  if (!pts || pts.length < 4) return;

  const color = "#ffd700";
  const x1 = pts[0], y1 = pts[1], x2 = pts[2], y2 = pts[3];
  const yMid = (y1 + y2) / 2;

  drawRawLine(ctx, x1, yMid, x2, yMid, scale, offX, offY, color, isSelected ? 5 : 4, isSelected ? [8, 4] : []);

  if (isSelected) {
    for (const [px, py] of [[x1, yMid], [x2, yMid]]) {
      const cx = px * scale + offX;
      const cy = py * scale + offY;
      ctx.beginPath();
      ctx.arc(cx, cy, 6, 0, Math.PI * 2);
      ctx.fillStyle = color;
      ctx.fill();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 1.5;
      ctx.stroke();
    }
  }

  let label = "road";
  if (geometry.width_m != null && !Number.isNaN(Number(geometry.width_m))) {
    label += ` ${Number(geometry.width_m).toFixed(2)}m`;
  }
  label += " ENC";

  const cx1 = x1 * scale + offX;
  const cy1 = yMid * scale + offY;
  const tx = cx1;
  const ty = Math.max(0, cy1 - 20);

  ctx.font = "bold 12px 'Segoe UI', monospace";
  const tw = ctx.measureText(label).width;
  const th = 14;
  ctx.fillStyle = color;
  ctx.fillRect(tx, ty, tw + 6, th + 6);
  ctx.fillStyle = "#ffffff";
  ctx.fillText(label, tx + 3, ty + th + 1);
}

function drawRawLine(ctx, ix1, iy1, ix2, iy2, scale, offX, offY, color, lineWidth, dash) {
  const cx1 = ix1 * scale + offX;
  const cy1 = iy1 * scale + offY;
  const cx2 = ix2 * scale + offX;
  const cy2 = iy2 * scale + offY;
  ctx.beginPath();
  ctx.moveTo(cx1, cy1);
  ctx.lineTo(cx2, cy2);
  ctx.strokeStyle = color;
  ctx.lineWidth = lineWidth || 3;
  ctx.setLineDash(dash || []);
  ctx.lineCap = "round";
  ctx.stroke();
  ctx.setLineDash([]);
}

function getGeometryEndpointCanvas(pts, scale, offX, offY) {
  return [
    [pts[0] * scale + offX, pts[1] * scale + offY],
    [pts[2] * scale + offX, pts[3] * scale + offY],
  ];
}

function bindCanvasEvents() {
  const c = state.canvas;
  c.addEventListener("mousedown", onMouseDown);
  c.addEventListener("mousemove", onMouseMove);
  c.addEventListener("mouseup", onMouseUp);
  c.addEventListener("mouseleave", onMouseLeave);
}

function canvasToImage(cx, cy) {
  return {
    x: (cx - state.offX) / state.scale,
    y: (cy - state.offY) / state.scale,
  };
}

function onMouseDown(e) {
  if (!state.imgLoaded) return;
  const rect = state.canvas.getBoundingClientRect();
  const cx = e.clientX - rect.left;
  const cy = e.clientY - rect.top;

  if (state.tool === "geometry") {
    state.lineDrawStart = { cx, cy };
    state.lineDrawCurrent = { cx, cy };
    return;
  }

  if (state.tool === "draw") {
    state.drawStart = { cx, cy };
    state.drawRect = null;
    return;
  }

  if (state.geometrySelected && geometryDisplayLine(state.geometry)) {
    const dispLine = geometryDisplayLine(state.geometry);
    const epIdx = hitTestGeometryEndpoints(dispLine, cx, cy);
    if (epIdx !== -1) {
      const { x: ix, y: iy } = canvasToImage(cx, cy);
      pushUndoSnapshot();
      state.lineDrag = {
        type: "endpoint",
        origPts: [...dispLine],
        endpointIdx: epIdx,
        startIx: ix,
        startIy: iy,
      };
      return;
    }
    if (hitTestGeometryLine(dispLine, cx, cy)) {
      const { x: ix, y: iy } = canvasToImage(cx, cy);
      pushUndoSnapshot();
      state.lineDrag = {
        type: "move",
        origPts: [...dispLine],
        startIx: ix,
        startIy: iy,
      };
      return;
    }
  }

  const dispLine = geometryDisplayLine(state.geometry);
  if (dispLine && hitTestGeometryLine(dispLine, cx, cy)) {
    clearSelection();
    state.geometrySelected = true;
    updateInfoBar(null);
    updateGeometryPanel();
    highlightDetListItem();
    const { x: ix, y: iy } = canvasToImage(cx, cy);
    pushUndoSnapshot();
    state.lineDrag = {
      type: "move",
      origPts: [...dispLine],
      startIx: ix,
      startIy: iy,
    };
    rerenderCanvas();
    return;
  }

  if (state.selectedIds.size > 0) {
    for (const id of state.selectedIds) {
      const det = state.renderItems.find(d => d._local_id === id);
      if (!det) continue;
      const handleIdx = hitTestHandles(det, cx, cy);
      if (handleIdx !== -1) {
        pushUndoSnapshot();
        state.drag = {
          type: "resize",
          det,
          handleIdx,
          startCx: cx,
          startCy: cy,
          origBox: [...det.box_xyxy],
        };
        return;
      }
    }
  }

  const hit = hitTestDetections(cx, cy);
  if (hit) {
    state.geometrySelected = false;
    updateGeometryPanel();
    const multi = e.ctrlKey || e.metaKey;
    if (multi) {
      toggleSelection(hit._local_id);
    } else if (!isSelected(hit._local_id)) {
      setSingleSelection(hit._local_id);
    }
    updateInfoBar(getPrimaryDet());
    highlightDetListItem();
    const idsToMove = isSelected(hit._local_id) ? [...state.selectedIds] : [hit._local_id];
    const origBoxes = {};
    idsToMove.forEach(id => {
      const d = state.renderItems.find(x => x._local_id === id);
      if (d && d.box_xyxy) origBoxes[id] = [...d.box_xyxy];
    });
    const { x: ix, y: iy } = canvasToImage(cx, cy);
    pushUndoSnapshot();
    state.drag = {
      type: "move",
      det: hit,
      selectedIds: idsToMove,
      origBoxes,
      startIx: ix,
      startIy: iy,
    };
    rerenderCanvas();
  } else {
    clearSelection();
    state.geometrySelected = false;
    state.drag = null;
    state.lineDrag = null;
    updateInfoBar(null);
    updateGeometryPanel();
    highlightDetListItem();
    rerenderCanvas();
  }
}

function getPrimaryDet() {
  const id = getPrimarySelection();
  return id ? state.renderItems.find(d => d._local_id === id) : null;
}

function onMouseMove(e) {
  if (!state.imgLoaded) return;
  const rect = state.canvas.getBoundingClientRect();
  const cx = e.clientX - rect.left;
  const cy = e.clientY - rect.top;

  if (state.tool === "geometry" && state.lineDrawStart) {
    state.lineDrawCurrent = { cx, cy };
    rerenderCanvas();
    return;
  }

  if (state.tool === "draw" && state.drawStart) {
    const x = Math.min(cx, state.drawStart.cx);
    const y = Math.min(cy, state.drawStart.cy);
    const w = Math.abs(cx - state.drawStart.cx);
    const h = Math.abs(cy - state.drawStart.cy);
    state.drawRect = { x, y, w, h };
    rerenderCanvas();
    return;
  }

  if (state.lineDrag) {
    const { x: ix, y: iy } = canvasToImage(cx, cy);
    const { type, endpointIdx, origPts, startIx, startIy } = state.lineDrag;
    if (type === "endpoint") {
      const newPts = [...origPts];
      newPts[endpointIdx * 2] = Math.round(ix);
      newPts[endpointIdx * 2 + 1] = Math.round(iy);
      state.geometry.line_equirect_xyxy = newPts;
    } else {
      const dx = ix - startIx;
      const dy = iy - startIy;
      state.geometry.line_equirect_xyxy = [
        Math.round(origPts[0] + dx),
        Math.round(origPts[1] + dy),
        Math.round(origPts[2] + dx),
        Math.round(origPts[3] + dy),
      ];
    }
    state.dirty = true;
    rerenderCanvas();
    updateGeometryPanel();
    return;
  }

  if (!state.drag) {
    if (state.geometrySelected && geometryDisplayLine(state.geometry)) {
      const dispLine = geometryDisplayLine(state.geometry);
      const epIdx = hitTestGeometryEndpoints(dispLine, cx, cy);
      if (epIdx !== -1) {
        state.canvas.style.cursor = "crosshair";
        return;
      }
      if (hitTestGeometryLine(dispLine, cx, cy)) {
        state.canvas.style.cursor = "move";
        return;
      }
    }
    if (state.selectedIds.size > 0) {
      for (const id of state.selectedIds) {
        const det = state.renderItems.find(d => d._local_id === id);
        if (!det) continue;
        const handleIdx = hitTestHandles(det, cx, cy);
        if (handleIdx !== -1) {
          state.canvas.style.cursor = HANDLE_CURSORS[handleIdx];
          return;
        }
      }
      state.canvas.style.cursor = "move";
      return;
    }
    state.canvas.style.cursor = (state.tool === "draw" || state.tool === "geometry") ? "crosshair" : "default";
    return;
  }

  const { type, det, handleIdx, startCx, startCy, origBox, startIx, startIy } = state.drag;

  if (type === "resize") {
    const dx = (cx - startCx) / state.scale;
    const dy = (cy - startCy) / state.scale;
    const [mask_x1, mask_y1, mask_x2, mask_y2] = HANDLE_EDGE[handleIdx];
    let [x1, y1, x2, y2] = origBox;
    if (mask_x1) x1 = Math.min(origBox[0] + dx, origBox[2] - 4);
    if (mask_y1) y1 = Math.min(origBox[1] + dy, origBox[3] - 4);
    if (mask_x2) x2 = Math.max(origBox[2] + dx, origBox[0] + 4);
    if (mask_y2) y2 = Math.max(origBox[3] + dy, origBox[1] + 4);
    det.box_xyxy = [Math.round(x1), Math.round(y1), Math.round(x2), Math.round(y2)];
    state.dirty = true;
    rerenderCanvas();
    updateInfoBar(det);
  } else if (type === "move") {
    const { x: ix, y: iy } = canvasToImage(cx, cy);
    const ddx = ix - startIx;
    const ddy = iy - startIy;
    const ids = state.drag.selectedIds || [det._local_id];
    ids.forEach(id => {
      const d = state.renderItems.find(x => x._local_id === id);
      const orig = state.drag.origBoxes ? state.drag.origBoxes[id] : origBox;
      if (!d || !orig) return;
      d.box_xyxy = [
        Math.round(orig[0] + ddx),
        Math.round(orig[1] + ddy),
        Math.round(orig[2] + ddx),
        Math.round(orig[3] + ddy),
      ];
    });
    state.dirty = true;
    rerenderCanvas();
    updateInfoBar(getPrimaryDet());
  }
}

function onMouseUp(e) {
  if (!state.imgLoaded) return;
  const rect = state.canvas.getBoundingClientRect();
  const cx = e.clientX - rect.left;
  const cy = e.clientY - rect.top;

  if (state.tool === "geometry" && state.lineDrawStart) {
    finishDrawGeometryLine(cx, cy);
    state.lineDrawStart = null;
    state.lineDrawCurrent = null;
    return;
  }

  if (state.tool === "draw" && state.drawStart) {
    finishDrawBox(cx, cy);
    state.drawStart = null;
    state.drawRect = null;
    return;
  }

  if (state.lineDrag) {
    syncGeometryUpdate();
    state.lineDrag = null;
    return;
  }

  if (state.drag) {
    if (state.drag.type === "move" && state.drag.selectedIds) {
      state.drag.selectedIds.forEach(id => {
        const d = state.renderItems.find(x => x._local_id === id);
        if (d) syncDetectionUpdate(d);
      });
    } else if (state.drag.det) {
      syncDetectionUpdate(state.drag.det);
    }
    state.drag = null;
  }
}

function onMouseLeave() {
  if (state.lineDrag) {
    syncGeometryUpdate();
    state.lineDrag = null;
  }
  if (state.drag) {
    syncDetectionUpdate(state.drag.det);
    state.drag = null;
  }
  if (state.tool === "draw") {
    state.drawStart = null;
    state.drawRect = null;
    rerenderCanvas();
  }
  if (state.tool === "geometry") {
    state.lineDrawStart = null;
    state.lineDrawCurrent = null;
    rerenderCanvas();
  }
}

function finishDrawBox(endCx, endCy) {
  if (!state.drawStart) return;
  const { cx: sx, cy: sy } = state.drawStart;
  const p1 = canvasToImage(Math.min(sx, endCx), Math.min(sy, endCy));
  const p2 = canvasToImage(Math.max(sx, endCx), Math.max(sy, endCy));
  if (p2.x - p1.x < 5 || p2.y - p1.y < 5) return;

  const label = document.getElementById("draw-class").value;
  const box = [Math.round(p1.x), Math.round(p1.y), Math.round(p2.x), Math.round(p2.y)];

  pushUndoSnapshot();
  fetch(apiUrl("/api/detection/add"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ frame_position: state.currentFramePos, label, box_xyxy: box }),
  }).then(r => r.json()).then(data => {
    if (data.ok && data.detection) {
      const det = data.detection;
      det._color = colorForLabel(det.label);
      state.renderItems.push(det);
      setSingleSelection(det._local_id);
      state.dirty = true;
      markFrameModified();
      buildDetectionList();
      rerenderCanvas();
      updateInfoBar(det);
      toast("Annotation added", "success");
    }
  });
}

function finishDrawGeometryLine(endCx, endCy) {
  if (!state.lineDrawStart) return;
  const { cx: sx, cy: sy } = state.lineDrawStart;
  const p1 = canvasToImage(sx, sy);
  const p2 = canvasToImage(endCx, endCy);
  if (Math.hypot(p2.x - p1.x, p2.y - p1.y) < 5) return;

  const panelCb = document.getElementById("geom-encroachment-panel");
  const encroachment = panelCb ? panelCb.checked : false;
  const line_xyxy = [Math.round(p1.x), Math.round(p1.y), Math.round(p2.x), Math.round(p2.y)];

  pushUndoSnapshot();
  fetch(apiUrl("/api/geometry/update"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      frame_position: state.currentFramePos,
      draw_line: true,
      line_xyxy,
      encroachment,
    }),
  }).then(r => r.json()).then(data => {
    if (data.ok && data.geometry) {
      state.geometry = data.geometry;
      clearSelection();
      state.geometrySelected = true;
      state.dirty = true;
      markFrameModified();
      updateGeometryPanel();
      updateEncroachmentBadge();
      rerenderCanvas();
      toast("Road geometry updated", "success");
    }
  });
}

function hitTestDetections(cx, cy) {
  const { x: ix, y: iy } = canvasToImage(cx, cy);
  for (let i = state.renderItems.length - 1; i >= 0; i--) {
    const det = state.renderItems[i];
    const box = det.box_xyxy;
    if (!box) continue;
    if (ix >= box[0] && ix <= box[2] && iy >= box[1] && iy <= box[3]) return det;
  }
  return null;
}

function hitTestHandles(det, cx, cy) {
  const box = det.box_xyxy;
  if (!box) return -1;
  const handles = getHandlePositions(box[0], box[1], box[2], box[3], state.scale, state.offX, state.offY);
  for (let i = 0; i < handles.length; i++) {
    const dx = cx - handles[i][0];
    const dy = cy - handles[i][1];
    if (Math.sqrt(dx * dx + dy * dy) < 7) return i;
  }
  return -1;
}

function hitTestGeometryLine(pts, cx, cy) {
  if (!pts || pts.length < 4) return false;
  const ax = pts[0] * state.scale + state.offX;
  const ay = pts[1] * state.scale + state.offY;
  const bx = pts[2] * state.scale + state.offX;
  const by = pts[3] * state.scale + state.offY;
  return distToSegment(cx, cy, ax, ay, bx, by) < 8;
}

function hitTestGeometryEndpoints(pts, cx, cy) {
  const eps = getGeometryEndpointCanvas(pts, state.scale, state.offX, state.offY);
  for (let i = 0; i < eps.length; i++) {
    const dx = cx - eps[i][0];
    const dy = cy - eps[i][1];
    if (Math.sqrt(dx * dx + dy * dy) < 9) return i;
  }
  return -1;
}

function distToSegment(px, py, ax, ay, bx, by) {
  const dx = bx - ax;
  const dy = by - ay;
  const lenSq = dx * dx + dy * dy;
  if (lenSq === 0) return Math.hypot(px - ax, py - ay);
  let t = ((px - ax) * dx + (py - ay) * dy) / lenSq;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

function buildDetectionList() {
  const listEl = document.getElementById("detection-list");
  const countEl = document.getElementById("det-count");
  countEl.textContent = state.renderItems.length;
  listEl.innerHTML = "";

  state.renderItems.forEach(det => {
    const div = document.createElement("div");
    div.className = "det-item" + (isSelected(det._local_id) ? " active" : "");
    div.dataset.id = det._local_id;
    const color = getColor(det._color || det.label);
    div.innerHTML = `
      <span class="det-color-dot" style="background:${color}"></span>
      <span class="det-label" title="${displayLabel(det.label)}">${displayLabel(det.label)}${det._display_id != null ? " #" + det._display_id : ""}</span>
      <span class="det-score">${det.score != null ? det.score.toFixed(2) : ""}</span>
      <button class="det-del" title="Delete" onclick="deleteById('${det._local_id}');event.stopPropagation()">\u00d7</button>
    `;
    div.addEventListener("click", e => selectById(det._local_id, e.ctrlKey || e.metaKey));
    listEl.appendChild(div);
  });
}

function highlightDetListItem() {
  document.querySelectorAll(".det-item").forEach(el => {
    el.classList.toggle("active", state.selectedIds.has(el.dataset.id));
  });
}

function selectById(localId, additive = false) {
  if (additive) toggleSelection(localId);
  else setSingleSelection(localId);
  state.geometrySelected = false;
  updateInfoBar(getPrimaryDet());
  updateGeometryPanel();
  highlightDetListItem();
  rerenderCanvas();
}

function updateInfoBar(det) {
  const bar = document.getElementById("info-bar");
  const count = state.selectedIds.size;
  if (count === 0) {
    bar.classList.add("hidden");
    return;
  }
  bar.classList.remove("hidden");
  if (count > 1) {
    document.getElementById("sel-label").innerHTML = `<b>${count} boxes selected</b>`;
    document.getElementById("sel-box").innerHTML = "";
    document.getElementById("sel-score").innerHTML = "";
    const primary = getPrimaryDet();
    if (primary) document.getElementById("sel-class-change").value = primary.label;
    return;
  }
  if (!det) det = getPrimaryDet();
  if (!det) {
    bar.classList.add("hidden");
    return;
  }
  const box = det.box_xyxy || [0, 0, 0, 0];
  document.getElementById("sel-label").innerHTML = `<b>${displayLabel(det.label)}</b>`;
  document.getElementById("sel-box").innerHTML = `<b>[${box.join(", ")}]</b>`;
  document.getElementById("sel-score").innerHTML = det.score != null ? `score <b>${det.score.toFixed(3)}</b>` : "";
  const classSelect = document.getElementById("sel-class-change");
  if (classSelect && det.label) {
    const canonical = canonicalLabel(det.label);
    let opt = Array.from(classSelect.options).find(o => o.value === canonical || o.value === det.label);
    if (!opt) {
      opt = document.createElement("option");
      opt.value = canonical;
      opt.textContent = displayLabel(det.label);
      classSelect.appendChild(opt);
    }
    classSelect.value = opt.value;
  }
}

function updateGeometryPanel() {
  const panel = document.getElementById("geometry-panel");
  const geom = state.geometry || {};
  const rawLine = geometryRawLine(geom);
  const hasLine = rawLine && rawLine.length >= 4;
  panel.classList.remove("hidden");

  document.getElementById("geom-width").value = geom.width_m != null ? geom.width_m : "";
  const panelCb = document.getElementById("geom-encroachment-panel");
  if (panelCb) panelCb.checked = !!geom.encroachment;
  let lineInfo = "No road line on this frame";
  if (hasLine) {
    lineInfo = `Line: [${rawLine.map(v => Math.round(v)).join(", ")}]`;
    if (!geom.encroachment) {
      lineInfo += " (hidden — enable encroachment to show)";
    }
  }
  document.getElementById("geom-line-info").textContent = lineInfo;
  panel.classList.toggle("geometry-panel-empty", !hasLine);

  const statusInd = document.getElementById("geom-status-indicator");
  if (statusInd) {
    statusInd.classList.toggle("hidden", !hasLine);
    if (hasLine) {
      statusInd.textContent = geom.encroachment ? "⚠ Encroach" : "● Line";
      statusInd.style.color = geom.encroachment ? "#ef4444" : "";
    }
  }
}

function toggleGeometryPanel() {
  const panel = document.getElementById("geometry-panel");
  if (!panel) return;
  panel.classList.toggle("geometry-panel-collapsed");
  const isCollapsed = panel.classList.contains("geometry-panel-collapsed");
  try {
    localStorage.setItem("geom_panel_collapsed", isCollapsed ? "1" : "0");
  } catch (e) {}
}

function initGeometryPanelState() {
  const panel = document.getElementById("geometry-panel");
  if (!panel) return;
  try {
    const saved = localStorage.getItem("geom_panel_collapsed");
    if (saved === "1") {
      panel.classList.add("geometry-panel-collapsed");
    } else {
      panel.classList.remove("geometry-panel-collapsed");
    }
  } catch (e) {}
}

function updateEncroachmentBadge() {
  const dispLine = geometryDisplayLine(state.geometry);
  const hasEncroach = !!(state.geometry && state.geometry.encroachment && dispLine);
  document.getElementById("encroachment-badge").classList.toggle("hidden", !hasEncroach);
}

function onGeometryEncroachmentChange() {
  const panelCb = document.getElementById("geom-encroachment-panel");
  const enc = panelCb ? panelCb.checked : false;
  pushUndoSnapshot();
  syncGeometryUpdate({ encroachment: enc });
}

function onGeometryWidthChange() {
  const val = parseFloat(document.getElementById("geom-width").value);
  if (isNaN(val)) return;
  pushUndoSnapshot();
  syncGeometryUpdate({ width_m: val });
}

function clearGeometry() {
  pushUndoSnapshot();
  fetch(apiUrl("/api/geometry/update"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ frame_position: state.currentFramePos, clear: true }),
  }).then(r => r.json()).then(data => {
    if (data.ok) {
      state.geometry = { line_xyxy: null, line_equirect_xyxy: null, width_m: null, encroachment: false };
      state.geometrySelected = false;
      state.dirty = true;
      markFrameModified();
      updateGeometryPanel();
      updateEncroachmentBadge();
      rerenderCanvas();
      toast("Road geometry cleared");
    }
  });
}

function markFrameModified() {
  if (state.lastModifiedFramePos === null || state.currentFramePos > state.lastModifiedFramePos) {
    state.lastModifiedFramePos = state.currentFramePos;
  }
}

function changeSelectedClass(newLabel) {
  const ids = [...state.selectedIds];
  if (!ids.length) return;
  newLabel = canonicalLabel(newLabel);
  const toUpdate = ids
    .map(id => state.renderItems.find(d => d._local_id === id))
    .filter(det => det && det.label !== newLabel);
  if (!toUpdate.length) return;

  pushUndoSnapshot();
  toUpdate.forEach(det => {
    det.label = newLabel;
    det._color = colorForLabel(newLabel);
    markFrameModified();
    syncDetectionUpdate(det);
  });
  state.dirty = true;
  buildDetectionList();
  rerenderCanvas();
  updateInfoBar(getPrimaryDet());
  toast(`Class updated to ${displayLabel(newLabel)}`);
}

function deleteSelected() {
  const ids = [...state.selectedIds];
  if (!ids.length) return;
  pushUndoSnapshot();
  Promise.all(ids.map(localId =>
    fetch(apiUrl("/api/detection/delete"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ frame_position: state.currentFramePos, local_id: localId }),
    }).then(r => r.json())
  )).then(results => {
    const removed = ids.filter((id, i) => results[i].ok);
    if (!removed.length) return;
    state.renderItems = state.renderItems.filter(d => !removed.includes(d._local_id));
    removed.forEach(id => state.selectedIds.delete(id));
    state.dirty = true;
    markFrameModified();
    buildDetectionList();
    rerenderCanvas();
    updateInfoBar(getPrimaryDet());
    toast(removed.length > 1 ? `${removed.length} annotations deleted` : "Annotation deleted");
  });
}

function deleteById(localId) {
  setSingleSelection(localId);
  deleteSelected();
}

function syncDetectionUpdate(det) {
  markFrameModified();
  fetch(apiUrl("/api/detection/update"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      frame_position: state.currentFramePos,
      local_id: det._local_id,
      updates: {
        label: det.label,
        box_xyxy: det.box_xyxy,
        score: det.score,
      },
    }),
  });
}

function syncGeometryUpdate(extraUpdates) {
  markFrameModified();
  const body = {
    frame_position: state.currentFramePos,
  };
  if (extraUpdates) {
    Object.assign(body, extraUpdates);
  } else {
    const dispLine = geometryRawLine(state.geometry);
    if (dispLine) body.line_xyxy = dispLine;
  }

  fetch(apiUrl("/api/geometry/update"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then(r => r.json()).then(data => {
    if (data.ok && data.geometry) {
      state.geometry = data.geometry;
      updateGeometryPanel();
      updateEncroachmentBadge();
      rerenderCanvas();
    }
  });
}

function getHistoryStacks() {
  const pos = state.currentFramePos;
  if (!state.history.undo[pos]) state.history.undo[pos] = [];
  if (!state.history.redo[pos]) state.history.redo[pos] = [];
  return { undo: state.history.undo[pos], redo: state.history.redo[pos] };
}

function captureSnapshot() {
  return {
    renderItems: JSON.parse(JSON.stringify(state.renderItems)),
    geometry: JSON.parse(JSON.stringify(state.geometry)),
    selectedIds: [...state.selectedIds],
    geometrySelected: state.geometrySelected,
  };
}

function stripUiFieldsFromDetection(det) {
  const out = {};
  for (const key of Object.keys(det)) {
    if (key === "_color" || key === "_display_id") continue;
    out[key] = det[key];
  }
  return out;
}

function pushUndoSnapshot() {
  if (state.historyApplying) return;
  const { undo, redo } = getHistoryStacks();
  undo.push(captureSnapshot());
  if (undo.length > MAX_HISTORY) undo.shift();
  redo.length = 0;
  updateHistoryButtons();
}

function updateHistoryButtons() {
  const { undo, redo } = getHistoryStacks();
  const undoBtn = document.getElementById("btn-undo");
  const redoBtn = document.getElementById("btn-redo");
  const hasGlobalUndo = state.globalHistory.undo.length > 0;
  const hasGlobalRedo = state.globalHistory.redo.length > 0;
  if (undoBtn) undoBtn.disabled = undo.length === 0 && !hasGlobalUndo;
  if (redoBtn) redoBtn.disabled = redo.length === 0 && !hasGlobalRedo;
}

async function applySnapshot(snapshot) {
  state.historyApplying = true;
  try {
    const res = await fetch(apiUrl("/api/frame/restore"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        frame_position: state.currentFramePos,
        render_items: snapshot.renderItems.map(stripUiFieldsFromDetection),
        geometry: snapshot.geometry,
      }),
    });
    const data = await res.json();
    if (!data.ok) return;

    state.renderItems = data.render_items || snapshot.renderItems;
    state.geometry = data.geometry || snapshot.geometry;
    state.selectedIds = new Set(
      snapshot.selectedIds || (snapshot.selectedId ? [snapshot.selectedId] : [])
    );
    state.geometrySelected = snapshot.geometrySelected;
    state.renderItems.forEach(d => {
      d._color = colorForLabel(d.label);
    });
    state.dirty = true;
    markFrameModified();
    buildDetectionList();
    updateGeometryPanel();
    updateEncroachmentBadge();
    updateInfoBar(getPrimaryDet());
    highlightDetListItem();
    rerenderCanvas();
  } finally {
    state.historyApplying = false;
    updateHistoryButtons();
  }
}

async function applyBulkRestore(snapshots) {
  state.historyApplying = true;
  try {
    const res = await fetch(apiUrl("/api/frame/bulk_restore"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        frames: Object.fromEntries(
          Object.entries(snapshots).map(([pos, snap]) => [
            pos,
            {
              render_items: (snap.render_items || []).map(stripUiFieldsFromDetection),
              geometry: snap.geometry,
            },
          ])
        ),
      }),
    });
    const data = await res.json();
    if (!data.ok) return false;

    const currentSnap = snapshots[String(state.currentFramePos)];
    if (currentSnap) {
      state.renderItems = currentSnap.render_items || [];
      state.geometry = currentSnap.geometry || state.geometry;
      state.renderItems.forEach(d => {
        d._color = colorForLabel(d.label);
      });
      clearSelection();
      buildDetectionList();
      updateGeometryPanel();
      updateEncroachmentBadge();
      updateInfoBar(null);
      rerenderCanvas();
    }
    state.dirty = true;
    markFrameModified();
    return true;
  } finally {
    state.historyApplying = false;
    updateHistoryButtons();
  }
}

async function undo() {
  const { undo, redo } = getHistoryStacks();
  if (undo.length > 0) {
    redo.push(captureSnapshot());
    const snapshot = undo.pop();
    await applySnapshot(snapshot);
    updateHistoryButtons();
    toast("Undone");
    return;
  }

  if (state.globalHistory.undo.length > 0) {
    const entry = state.globalHistory.undo.pop();
    state.globalHistory.redo.push({
      type: "bulk_delete",
      label: entry.label,
      from_frame: entry.from_frame,
      to_frame: entry.to_frame,
    });
    const ok = await applyBulkRestore(entry.snapshots);
    if (ok) toast("Bulk delete undone", "success");
    updateHistoryButtons();
    return;
  }
}

async function redo() {
  const { undo, redo } = getHistoryStacks();
  if (redo.length > 0) {
    undo.push(captureSnapshot());
    const snapshot = redo.pop();
    await applySnapshot(snapshot);
    updateHistoryButtons();
    toast("Redone");
    return;
  }

  if (state.globalHistory.redo.length > 0) {
    const entry = state.globalHistory.redo.pop();
    let data;
    try {
      const res = await fetch(apiUrl("/api/detection/bulk_delete"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          label: entry.label,
          from_frame: entry.from_frame,
          to_frame: entry.to_frame,
        }),
      });
      const contentType = res.headers.get("content-type") || "";
      if (contentType.includes("application/json")) {
        data = await res.json();
      } else {
        const text = await res.text();
        data = { ok: false, error: text.slice(0, 100) || `Server error (${res.status})` };
      }
    } catch (err) {
      toast("Bulk delete redo failed", "error");
      state.globalHistory.redo.push(entry);
      updateHistoryButtons();
      return;
    }

    if (!data.ok) {
      state.globalHistory.redo.push(entry);
      updateHistoryButtons();
      return;
    }

    if (data.deleted_count > 0 && data.snapshots) {
      state.globalHistory.undo.push({
        type: "bulk_delete",
        label: entry.label,
        from_frame: data.from_frame,
        to_frame: data.to_frame,
        snapshots: data.snapshots,
      });
    }

    if (
      data.deleted_count > 0 &&
      state.currentFramePos >= data.from_frame &&
      state.currentFramePos <= data.to_frame
    ) {
      clearSelection();
      await loadFrame(state.currentPos);
    }

    markFrameModified();
    updateHistoryButtons();
    toast(
      data.deleted_count > 0
        ? `Deleted ${data.deleted_count} "${displayLabel(entry.label)}" object(s) again`
        : `No "${displayLabel(entry.label)}" objects found to redo`,
      data.deleted_count > 0 ? "success" : "error"
    );
  }
}

async function saveCurrentFrame() {
  const statusEl = document.getElementById("save-status");
  statusEl.textContent = "Saving\u2026";
  try {
    const res = await fetch(apiUrl("/api/save_frame"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ frame_position: state.currentFramePos }),
    });
    const contentType = res.headers.get("content-type") || "";
    let data;
    if (contentType.includes("application/json")) {
      data = await res.json();
    } else {
      const text = await res.text();
      data = { ok: false, error: text.slice(0, 100) || `Server error (${res.status})` };
    }

    statusEl.textContent = data.ok ? "\u2713 Frame saved" : "\u2717 Error: " + data.error;
    state.dirty = false;
    if (data.ok) {
      toast("Frame saved", "success");
      if (state.logPath) {
        fetch(apiUrl("/api/log_frame_saved"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ frame_position: state.currentFramePos }),
        }).catch(() => {});
        if (!state.savedFramePositions.includes(state.currentFramePos)) {
          state.savedFramePositions.push(state.currentFramePos);
        }
      }
    }
    setTimeout(() => { statusEl.textContent = ""; }, 3000);
  } catch (err) {
    statusEl.textContent = "\u2717 " + err.message;
  }
}

async function saveAllFrames() {
  const statusEl = document.getElementById("save-status");

  // Show progress overlay
  const overlay = document.getElementById("save-progress-overlay");
  const overlayLabel = document.getElementById("save-progress-label");
  const overlayBar   = document.getElementById("save-progress-bar");
  const overlayPct   = document.getElementById("save-progress-pct");
  if (overlay) {
    overlayLabel.textContent = "Saving all frames…";
    overlayBar.style.width = "0%";
    overlayPct.textContent = "0%";
    overlay.classList.remove("hidden");
    // Animate progress bar while waiting (indeterminate feel: 0→90% over 15s)
    let pct = 0;
    const interval = setInterval(() => {
      if (pct < 88) {
        pct += (88 - pct) * 0.04;
        overlayBar.style.width = pct.toFixed(1) + "%";
        overlayPct.textContent = Math.round(pct) + "%";
      }
    }, 300);
    overlay._interval = interval;
  }

  statusEl.textContent = "Saving all frames…";
  try {
    const res = await fetch(apiUrl("/api/save_all"), { method: "POST" });
    const contentType = res.headers.get("content-type") || "";
    let data;
    if (contentType.includes("application/json")) {
      data = await res.json();
    } else {
      const text = await res.text();
      let errorMsg = `Server error (${res.status})`;
      if (res.status === 504) {
        errorMsg = "Gateway timeout (504): Saving took longer than expected.";
      } else if (res.status === 502) {
        errorMsg = "Bad gateway (502): Editor service temporarily unavailable.";
      } else if (text) {
        errorMsg = text.slice(0, 120);
      }
      data = { ok: false, error: errorMsg };
    }

    // Finish progress overlay
    if (overlay) {
      clearInterval(overlay._interval);
      if (data.ok) {
        overlayBar.style.width = "100%";
        overlayPct.textContent = "100%";
        overlayLabel.textContent = "✓ All frames saved!";
        setTimeout(() => overlay.classList.add("hidden"), 1400);
      } else {
        overlayLabel.textContent = "✗ Save failed";
        overlayBar.style.background = "var(--red)";
        setTimeout(() => {
          overlay.classList.add("hidden");
          overlayBar.style.background = "";
        }, 2500);
      }
    }

    if (data.ok) {
      statusEl.textContent = `✓ All saved → ${data.output_dir}`;
      toast("All frames + JSON saved!", "success");
      if (state.logPath && state.lastModifiedFramePos !== null) {
        const positionsToLog = state.frameIndices.filter(pos => pos <= state.lastModifiedFramePos);
        for (const pos of positionsToLog) {
          if (!state.savedFramePositions.includes(pos)) {
            state.savedFramePositions.push(pos);
          }
        }
      }
    } else {
      statusEl.textContent = "✗ " + data.error;
    }
    setTimeout(() => { statusEl.textContent = ""; }, 5000);
  } catch (err) {
    if (overlay) {
      clearInterval(overlay._interval);
      overlayLabel.textContent = "✗ " + err.message;
      overlayBar.style.background = "var(--red)";
      setTimeout(() => {
        overlay.classList.add("hidden");
        overlayBar.style.background = "";
      }, 2500);
    }
    statusEl.textContent = "✗ " + err.message;
  }
}

function bindKeyboard() {
  document.addEventListener("keydown", e => {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;

    if (e.key === "ArrowLeft" || e.key === "a") navigateFrame(-1);
    if (e.key === "ArrowRight" || e.key === "d") navigateFrame(1);
    if (e.key === "s" && !e.ctrlKey && !e.metaKey) setTool("select");
    if (e.key === "n" && !e.ctrlKey && !e.metaKey) setTool("draw");
    if (e.key === "g" && !e.ctrlKey && !e.metaKey) setTool("geometry");
    if ((e.key === "Delete" || e.key === "Backspace") && state.selectedIds.size > 0) deleteSelected();
    if ((e.ctrlKey || e.metaKey) && e.key === "s") {
      e.preventDefault();
      saveCurrentFrame();
    }
    if ((e.ctrlKey || e.metaKey) && e.key === "z" && !e.shiftKey) {
      e.preventDefault();
      undo();
    }
    if ((e.ctrlKey || e.metaKey) && (e.key === "y" || (e.key === "z" && e.shiftKey))) {
      e.preventDefault();
      redo();
    }
    if (e.key === "Escape") {
      if (!document.getElementById("bulk-delete-modal").classList.contains("hidden")) {
        closeBulkDeleteModal();
        return;
      }
      clearSelection();
      state.geometrySelected = false;
      state.drawStart = null;
      state.drawRect = null;
      state.lineDrawStart = null;
      state.lineDrawCurrent = null;
      updateInfoBar(null);
      updateGeometryPanel();
      highlightDetListItem();
      rerenderCanvas();
    }
  });
}

function colorForLabel(label) {
  const c = state.classColors[label];
  if (!c) return [170, 170, 170];
  if (Array.isArray(c)) return c;
  if (typeof c === "string") {
    const m = c.match(/\d+/g);
    return m ? m.map(Number) : [170, 170, 170];
  }
  return [170, 170, 170];
}

function showOverlay(msg) {
  document.getElementById("canvas-overlay-msg").textContent = msg;
  document.getElementById("canvas-overlay-msg").classList.remove("hidden");
}

function hideOverlay() {
  document.getElementById("canvas-overlay-msg").classList.add("hidden");
}

let _toastTimer = null;
function toast(msg, type = "") {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.className = "toast" + (type ? " " + type : "");
  el.classList.remove("hidden");
  if (_toastTimer) clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => el.classList.add("hidden"), 2500);
}
