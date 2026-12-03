"""
Flask Annotation Editor  –  app.py
===================================
High-performance local annotation tool for panoramic 360° frame datasets.

Run:
    1. Copy .env.example to .env and set ROOT_DIR.
    2. python app.py   (or ./run.sh)
    3. Open http://localhost:5000 in your browser.
"""

import argparse
import base64
import io
import json
import os
import shutil
import sys
import threading
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Sequence

import cv2
import numpy as np
from flask import Flask, jsonify, render_template, request, send_file
from PIL import Image

# ── add parent dir so `parser` resolves whether run as module or directly ──
sys.path.insert(0, str(Path(__file__).parent))
from parser import AnnotationParser
from parser.annotation_parser import resolve_label

# ── new modules (survey workflow) ────────────────────────────────────────
import config
import survey_index
import task_log

# ---------------------------------------------------------------------------
# Color configuration  – class → (R, G, B)
# Add / change colors here; any class not listed gets AUTO_COLOR.
# ---------------------------------------------------------------------------
CLASS_COLORS: dict[str, tuple[int, int, int]] = {
    "tree":                   (34,  139, 34),
    "electricity_pole":       (128, 128, 128),
    "street_light_pole":      (255, 215, 0),
    "hoarding":               (255, 140, 0),
    "shop":                   (255, 105, 180),
    "building":               (70,  130, 180),
    "flyover":                (138, 43,  226),
    "road":                   (105, 105, 105),
    "unpaved_road":           (160, 82,  45),
    "cracks":                 (255, 69,  0),
    "pothole":                (220, 20,  60),
    "traffic_light":          (50,  205, 50),
    "manhole":                (0,   191, 255),
    "drainage":               (0,   128, 128),
    # Extra labels — auto-assigned fixed colors
    "commercial building":    (100, 149, 237),
    "cemented patch on road": (255, 165, 0),
    "cctv camera":            (186, 85,  211),
}

# Palette for auto-assigned colors (for unknown classes)
_AUTO_PALETTE = [
    (255, 99, 132), (54, 162, 235), (255, 206, 86), (75, 192, 192),
    (153, 102, 255), (255, 159, 64), (199, 199, 199), (83, 102, 255),
    (40, 159, 64), (210, 199, 199),
]
_auto_color_map: dict[str, tuple[int, int, int]] = {}

def get_class_color(label: str) -> tuple[int, int, int]:
    if label in CLASS_COLORS:
        return CLASS_COLORS[label]
    if label not in _auto_color_map:
        idx = len(_auto_color_map) % len(_AUTO_PALETTE)
        _auto_color_map[label] = _AUTO_PALETTE[idx]
    return _auto_color_map[label]

# ---------------------------------------------------------------------------
# Log Manager  – one log file per task
# ---------------------------------------------------------------------------
class LogManager:
    """
    Manages a plain-text task log file that records:
      - task header (paths) on creation
      - a line for every frame that is saved/exported
    This gives a checkpoint so a task can be resumed later.
    """

    def __init__(self):
        self.log_path: str | None = None

    # ── create a brand-new log ────────────────────────────────────────────
    def start_new(self, frames_dir: str, json_path: str, output_dir: str) -> str:
        """Create log file, write header, return log_path."""
        json_stem = Path(json_path).stem
        logs_dir  = Path(output_dir) / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        log_path  = str(logs_dir / f"{json_stem}_task.log")

        with open(log_path, "w", encoding="utf-8") as fh:
            fh.write(f"[TASK_START] {datetime.now().isoformat()}\n")
            fh.write(f"frames_dir={frames_dir}\n")
            fh.write(f"json_path={json_path}\n")
            fh.write(f"output_dir={output_dir}\n")
            fh.write(f"json_stem={json_stem}\n")

        self.log_path = log_path
        return log_path

    # ── append a saved-frame entry ────────────────────────────────────────
    def log_frame(self, frame_position: int) -> None:
        if not self.log_path:
            return
        with open(self.log_path, "a", encoding="utf-8") as fh:
            fh.write(
                f"[FRAME_SAVED] frame_position={frame_position} "
                f"timestamp={datetime.now().isoformat()}\n"
            )

    # ── bulk-log all frames (Save All) ────────────────────────────────────
    def log_all_frames(self, frame_positions: list[int]) -> None:
        if not self.log_path:
            return
        ts = datetime.now().isoformat()
        with open(self.log_path, "a", encoding="utf-8") as fh:
            for pos in frame_positions:
                fh.write(f"[FRAME_SAVED] frame_position={pos} timestamp={ts}\n")

    # ── parse an existing log ─────────────────────────────────────────────
    @staticmethod
    def parse_log(log_path: str) -> dict:
        """
        Returns:
          frames_dir, json_path, output_dir, json_stem,
          saved_frame_indices (sorted list), last_saved_frame (int | None)
        """
        result = {
            "frames_dir": "",
            "json_path": "",
            "output_dir": "",
            "json_stem": "",
            "saved_frame_indices": [],
            "last_saved_frame": None,
        }
        saved = set()
        with open(log_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("frames_dir="):
                    result["frames_dir"] = line[len("frames_dir="):]
                elif line.startswith("json_path="):
                    result["json_path"] = line[len("json_path="):]
                elif line.startswith("output_dir="):
                    result["output_dir"] = line[len("output_dir="):]
                elif line.startswith("json_stem="):
                    result["json_stem"] = line[len("json_stem="):]
                elif line.startswith("[FRAME_SAVED]"):
                    parts = line.split()
                    for p in parts:
                        key = p.split("=")[0] if "=" in p else ""
                        if key in ("frame_position", "raw_frame_index"):
                            try:
                                saved.add(int(p.split("=")[1]))
                            except ValueError:
                                pass
        result["saved_frame_indices"] = sorted(saved)
        result["last_saved_frame"] = max(saved) if saved else None
        return result

    # ── attach to an existing log (continue mode) ─────────────────────────
    def attach(self, log_path: str) -> None:
        self.log_path = log_path


# ---------------------------------------------------------------------------
# JSON diff helper  – find the highest frame that was actually changed
# ---------------------------------------------------------------------------

def _frame_detections_for_diff(frame: dict) -> dict:
    """Normalize a Struct2 frame's detections for order-independent comparison."""
    dets = frame.get("detections") or {}
    road = dets.get("road") or {}
    geom = road.get("geometry")
    normalized = {
        "surrounding": dets.get("surrounding") or [],
        "road_objects": road.get("objects") or [],
        "road_surface": road.get("surface") or [],
        "geometry": geom,
    }
    return json.loads(json.dumps(normalized, sort_keys=True))


def find_last_modified_frame(original_json_path: str,
                             output_dir: str,
                             json_stem: str) -> int | None:
    """
    Compare original vs exported Struct2 JSON and return the highest frame
    position where detections differ.
    """
    updated_json_path = Path(output_dir) / json_stem / f"{json_stem}.json"

    if not updated_json_path.exists():
        return None

    try:
        with open(original_json_path, "r", encoding="utf-8") as fh:
            original = json.load(fh)
        with open(updated_json_path, "r", encoding="utf-8") as fh:
            updated = json.load(fh)
    except Exception:
        return None

    orig_frames = original.get("frames") or []
    updated_frames = updated.get("frames") or []
    max_len = max(len(orig_frames), len(updated_frames))

    changed_positions = []
    for pos in range(max_len):
        orig_d = _frame_detections_for_diff(orig_frames[pos]) if pos < len(orig_frames) else {}
        upd_d = _frame_detections_for_diff(updated_frames[pos]) if pos < len(updated_frames) else {}
        if orig_d != upd_d:
            changed_positions.append(pos)

    if not changed_positions:
        return None

    return max(changed_positions)


class PrefixMiddleware:
    """WSGI middleware to strip URL prefix so all routes and static assets work with or without prefix."""
    def __init__(self, wsgi_app, prefix: str):
        self.wsgi_app = wsgi_app
        self.prefix = prefix.rstrip("/") if prefix else ""

    def __call__(self, environ, start_response):
        path_info = environ.get("PATH_INFO", "")
        if self.prefix and (path_info == self.prefix or path_info.startswith(self.prefix + "/")):
            environ["PATH_INFO"] = path_info[len(self.prefix):] or "/"
        return self.wsgi_app(environ, start_response)


app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
if config.EDITOR_URL_PREFIX:
    app.wsgi_app = PrefixMiddleware(app.wsgi_app, config.EDITOR_URL_PREFIX)
parser_state = AnnotationParser()
log_manager   = LogManager()
CONFIG = {
    "frames_dir": "",
    "json_path": "",
    "output_dir": "",
    "initialized": False,
    # Survey workflow extras (None when no survey is open)
    "survey_no": None,   # int
    "vid": None,         # str
    "out_dir": None,     # Path – Clean_processed/survey<n>/VID
}

# ---------------------------------------------------------------------------
# Storage write-check state (cached for 60 s; re-checked by /healthz)
# ---------------------------------------------------------------------------
_storage_writable: bool = True
_storage_writable_msg: str = "not yet checked"
_storage_check_time: float = 0.0


def _check_storage_writable(force: bool = False) -> tuple[bool, str]:
    """Write a sentinel file under SURVEY_DATA_ROOT/Clean_processed and read it back.

    Returns (ok, message).  Never raises; failures are caught and returned as False.
    """
    import time
    global _storage_writable, _storage_writable_msg, _storage_check_time

    if not force and time.monotonic() - _storage_check_time < 60:
        return _storage_writable, _storage_writable_msg

    try:
        check_path_raw = config.STORAGE_WRITE_CHECK_FILE
        if check_path_raw:
            check_path = Path(check_path_raw)
        elif config.ROOT_DIR is not None:
            check_path = config.ROOT_DIR / "Clean_processed" / ".editor_write_check"
        else:
            _storage_writable, _storage_writable_msg = False, "ROOT_DIR not set"
            _storage_check_time = time.monotonic()
            return _storage_writable, _storage_writable_msg

        check_path.parent.mkdir(parents=True, exist_ok=True)
        sentinel = f"write-check-{os.getpid()}"
        check_path.write_text(sentinel, encoding="utf-8")
        read_back = check_path.read_text(encoding="utf-8")
        check_path.unlink(missing_ok=True)
        if read_back != sentinel:
            _storage_writable, _storage_writable_msg = False, "read-back mismatch"
        else:
            _storage_writable, _storage_writable_msg = True, "ok"
    except OSError as exc:
        _storage_writable = False
        _storage_writable_msg = str(exc)
    except Exception as exc:
        _storage_writable = False
        _storage_writable_msg = f"unexpected error: {exc}"

    _storage_check_time = time.monotonic()
    return _storage_writable, _storage_writable_msg


# ---------------------------------------------------------------------------
# Debounced autosave state
# ---------------------------------------------------------------------------
_autosave_lock = threading.Lock()
_autosave_timer: threading.Timer | None = None
_AUTOSAVE_DELAY = 3.0  # seconds of quiet after last edit before autosave


def _cancel_autosave() -> None:
    """Cancel any pending autosave timer (call when explicitly saving)."""
    global _autosave_timer
    with _autosave_lock:
        if _autosave_timer is not None:
            _autosave_timer.cancel()
            _autosave_timer = None


def _schedule_autosave() -> None:
    """Reset the debounce timer; fires _do_autosave after DELAY seconds."""
    global _autosave_timer
    with _autosave_lock:
        if _autosave_timer is not None:
            _autosave_timer.cancel()
        _autosave_timer = threading.Timer(_AUTOSAVE_DELAY, _do_autosave)
        _autosave_timer.daemon = True
        _autosave_timer.start()


def _notify_backend_campaign_updated(survey_no: int | None) -> None:
    """Touch campaign dir, delete stale global cache, and ping backend to rebuild.

    Deleting the stale global_*.json cache file is the most reliable way to force
    the backend to recompute all detection counts from the updated Clean_processed JSON,
    even if the backend cache-refresh ping fails (e.g. network issues on Cloud Run).
    """
    if survey_no is None:
        return

    campaign_id = f"survey{survey_no}"

    # 1. Touch campaign directory so mtime-based detection catches the change.
    try:
        camp_dir = config.clean_dir() / campaign_id
        if camp_dir.exists():
            camp_dir.touch(exist_ok=True)
    except OSError:
        pass

    # 2. Delete the stale on-disk campaign cache so backend must recompute counts.
    #    Cache lives at processed/<campaign_id>/global_<campaign_id>.json  (campaign layout)
    #    or processed/global_default.json (default/flat layout).
    root = config.ROOT_DIR
    if root is not None:
        processed = root / "processed"
        cache_candidates = [
            processed / campaign_id / f"global_{campaign_id}.json",
            processed / f"global_{campaign_id}.json",
            processed / "global_default.json",
        ]
        for cache_path in cache_candidates:
            try:
                if cache_path.is_file():
                    cache_path.unlink()
                    print(f"[notify] Deleted stale cache: {cache_path}")
            except OSError as e:
                print(f"[notify] Could not delete cache {cache_path}: {e}")

    # 3. Ping the backend's cache-refresh endpoint (best-effort, runs in background).
    def _ping() -> None:
        backend_urls = [
            os.environ.get("BACKEND_INTERNAL_URL", ""),
            os.environ.get("BACKEND_URL", ""),
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ]
        import urllib.request
        for base in backend_urls:
            base = (base or "").strip().rstrip("/")
            if not base:
                continue
            url = f"{base}/api/local-surveys/campaign-cache/refresh?campaign={campaign_id}"
            try:
                req = urllib.request.Request(url, method="POST")
                urllib.request.urlopen(req, timeout=3.0)
                print(f"[notify] Cache refresh pinged: {url}")
                break
            except Exception:
                continue

    t = threading.Thread(target=_ping, daemon=True)
    t.start()


def _do_autosave() -> None:
    """Export JSON only (no images) to Clean_processed destination."""
    global _autosave_timer
    with _autosave_lock:
        _autosave_timer = None
    try:
        if not CONFIG["initialized"] or CONFIG["survey_no"] is None:
            return
        dest = config.out_json(CONFIG["survey_no"], CONFIG["vid"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        parser_state.write_json(str(dest))
        _notify_backend_campaign_updated(CONFIG["survey_no"])
        print(f"[autosave] JSON written to {dest}")
    except Exception as exc:
        # Autosave failures must never crash a request.
        print(f"[autosave] WARN: {exc}")

# Simple LRU image cache (last 64 frames)
_image_cache: dict[int, bytes] = {}
_CACHE_MAX = 64

def _cache_get(idx: int) -> bytes | None:
    return _image_cache.get(idx)

def _cache_put(idx: int, data: bytes) -> None:
    if len(_image_cache) >= _CACHE_MAX:
        oldest = next(iter(_image_cache))
        del _image_cache[oldest]
    _image_cache[idx] = data

# ---------------------------------------------------------------------------
# Image rendering helpers
# ---------------------------------------------------------------------------

def _draw_geometry_overlay(img, geometry: dict | None, w: int, h: int) -> bool:
    """Draw road.geometry on equirect canvas — encroachment lines only."""
    if not geometry or not bool(geometry.get("encroachment", False)):
        return False

    pts = geometry.get("line_equirect_xyxy") or geometry.get("line_xyxy")
    if not pts or len(pts) < 4:
        return False

    x1, y1, x2, y2 = [int(v) for v in pts[:4]]
    y = int(round((y1 + y2) / 2.0))
    x1, x2 = int(round(min(x1, x2))), int(round(max(x1, x2)))
    x1 = max(0, min(x1, w - 1))
    x2 = max(0, min(x2, w - 1))
    y = max(0, min(y, h - 1))
    if x2 <= x1:
        return False

    # Gold line — same as sam3_batch/annotate.py (255, 215, 0) RGB → BGR
    line_bgr = (0, 215, 255)

    cv2.line(img, (x1, y), (x2, y), line_bgr, 4, cv2.LINE_AA)

    caption = f"road {float(geometry.get('width_m', 0)):.2f}m ENC"

    font = cv2.FONT_HERSHEY_SIMPLEX
    lbl_scale = 0.55
    lbl_thickness = 2
    (tw, th), baseline = cv2.getTextSize(caption, font, lbl_scale, lbl_thickness)
    tx = x1
    ty = max(0, y - th - 8)
    cv2.rectangle(img, (tx, ty), (tx + tw + 4, ty + th + baseline + 4), line_bgr, -1)
    cv2.putText(img, caption, (tx + 2, ty + th + 2), font, lbl_scale, (255, 255, 255), lbl_thickness, cv2.LINE_AA)

    return True


def render_frame_with_boxes(frame_position: int,
                             render_items: list[dict],
                             highlight_id: str | None = None,
                             geometry: dict | None = None,
                             ext: str = ".jpg") -> bytes:
    """
    Load raw frame image, draw bounding boxes and road geometry line,
    then return JPEG bytes.
    """
    img_path = parser_state.find_frame_image(frame_position, CONFIG["frames_dir"])

    if img_path:
        img = cv2.imread(img_path)
        if img is None:
            img = _placeholder_image(frame_position)
    else:
        img = _placeholder_image(frame_position)

    h, w = img.shape[:2]

    for det in render_items:
        box = det.get("box_xyxy")
        if not box or len(box) < 4:
            continue
        x1, y1, x2, y2 = [int(v) for v in box]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(w - 1, x2), min(h - 1, y2)

        label = det.get("label", "unknown")
        color = get_class_color(label)
        bgr = (color[2], color[1], color[0])

        thickness = 3 if det.get("_local_id") == highlight_id else 2
        cv2.rectangle(img, (x1, y1), (x2, y2), bgr, thickness)

        score = det.get("score")
        text_label = f"{label} {score:.2f}" if score is not None else label

        font = cv2.FONT_HERSHEY_SIMPLEX
        font_scale = 0.5
        font_thickness = 1
        (tw, th), baseline = cv2.getTextSize(text_label, font, font_scale, font_thickness)
        tx, ty = x1, max(y1 - 4, th + 4)
        cv2.rectangle(img, (tx, ty - th - baseline - 2), (tx + tw + 4, ty + baseline), bgr, -1)
        cv2.putText(img, text_label, (tx + 2, ty - baseline), font, font_scale, (255, 255, 255), font_thickness, cv2.LINE_AA)

    _draw_geometry_overlay(img, geometry, w, h)

    target_ext = ext.lower() if ext else ".jpg"
    if target_ext == ".webp":
        _, buf = cv2.imencode(".webp", img, [cv2.IMWRITE_WEBP_QUALITY, 90])
    elif target_ext == ".png":
        _, buf = cv2.imencode(".png", img)
    else:
        _, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return buf.tobytes()


def _placeholder_image(frame_position: int) -> np.ndarray:
    img = np.zeros((720, 1280, 3), dtype=np.uint8)
    img[:] = (40, 40, 40)
    fname = parser_state.frame_filename_at(frame_position) or f"frame {frame_position}"
    cv2.putText(img, f"{fname} – image not found",
                (100, 360), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (180, 180, 180), 2)
    return img


def save_annotated_frame(frame_position: int, notify: bool = True) -> None:
    """Render and write annotated image for one frame.

    Destination: Clean_processed/survey<n>/VID/frames/<img>.ext  (survey mode)
    Falls back to the legacy output path when no survey is open.
    """
    frame_data = parser_state.get_frame_data(frame_position)
    if frame_data is None:
        return
    render_items = frame_data.get("render_items") or []
    geometry = frame_data.get("geometry") or {}

    orig = parser_state.find_frame_image(frame_position, CONFIG["frames_dir"])
    filename = (
        Path(orig).name if orig
        else parser_state.frame_filename_at(frame_position) or f"frame_{frame_position:06d}.jpg"
    )
    ext = Path(filename).suffix or ".jpg"
    annotated_bytes = render_frame_with_boxes(frame_position, render_items, geometry=geometry, ext=ext)

    if CONFIG["survey_no"] is not None:
        frames_out = config.out_frames_dir(CONFIG["survey_no"], CONFIG["vid"])
    else:
        # Legacy fallback
        json_path = CONFIG.get("json_path")
        json_folder_name = Path(json_path).stem if json_path else "dataset"
        frames_out = Path(CONFIG["output_dir"]) / json_folder_name / "annotation frames"

    frames_out.mkdir(parents=True, exist_ok=True)
    with open(frames_out / filename, "wb") as fh:
        fh.write(annotated_bytes)
    if notify:
        _notify_backend_campaign_updated(CONFIG.get("survey_no"))


def save_all_frames() -> None:
    """Save all frames concurrently and write updated JSON to the correct destination."""
    _cancel_autosave()  # explicit save supersedes any pending autosave
    positions = list(parser_state.frame_indices())

    # Pre-create output directory once
    if CONFIG["survey_no"] is not None:
        frames_out = config.out_frames_dir(CONFIG["survey_no"], CONFIG["vid"])
    else:
        json_path = CONFIG.get("json_path")
        json_folder_name = Path(json_path).stem if json_path else "dataset"
        frames_out = Path(CONFIG["output_dir"]) / json_folder_name / "annotation frames"
    frames_out.mkdir(parents=True, exist_ok=True)

    # Render and save frames concurrently across worker threads
    from concurrent.futures import ThreadPoolExecutor
    workers = min(8, max(4, os.cpu_count() or 4))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        list(executor.map(lambda p: save_annotated_frame(p, notify=False), positions))

    if CONFIG["survey_no"] is not None:
        dest_json = config.out_json(CONFIG["survey_no"], CONFIG["vid"])
        dest_json.parent.mkdir(parents=True, exist_ok=True)
        parser_state.write_json(str(dest_json))
        _notify_backend_campaign_updated(CONFIG["survey_no"])
    else:
        # Legacy fallback
        json_path = CONFIG.get("json_path")
        json_folder_name = Path(json_path).stem if json_path else "dataset"
        json_file_name = Path(json_path).name if json_path else "dataset.json"
        annot_out = Path(CONFIG["output_dir"]) / json_folder_name
        annot_out.mkdir(parents=True, exist_ok=True)
        parser_state.write_json(str(annot_out / json_file_name))


# ---------------------------------------------------------------------------
# Edit-log helper + edit hooks
# ---------------------------------------------------------------------------

def _log_edit(pos: int) -> None:
    """Append an [EDIT] event if a survey is open; schedule autosave."""
    _log_edits([int(pos)])


def _log_edits(positions: Sequence[int]) -> None:
    """Append multiple [EDIT] events in a single batch write; schedule autosave once."""
    if CONFIG.get("survey_no") is not None and positions:
        task_log.log_edits(CONFIG["survey_no"], CONFIG["vid"], positions)
        _schedule_autosave()


# ---------------------------------------------------------------------------
# Routes – survey workflow (new)
# ---------------------------------------------------------------------------

@app.route("/api/surveys")
def api_surveys():
    """Return grouped survey list with statuses derived from event logs."""
    rows = survey_index.discover()
    grouped = survey_index.group_by_survey(rows)
    writable, msg = _check_storage_writable()
    return jsonify({
        "ok": True,
        "last_n": config.LAST_N_FRAMES,
        "surveys": grouped,
        "storage": {"writable": writable, "message": msg},
    })


@app.route("/api/open_survey", methods=["POST"])
def api_open_survey():
    """
    Open a VID for editing.

    Body: {survey_no: int, vid: str}

    Returns the same payload as /api/new_task plus survey_no and vid,
    so applySetupData() in the frontend works unchanged.
    """
    body = request.get_json() or {}
    survey_no = body.get("survey_no")
    vid = body.get("vid", "").strip()

    if survey_no is None or not vid:
        return jsonify({"ok": False, "errors": ["survey_no and vid are required"]}), 400

    try:
        survey_no = int(survey_no)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "errors": ["survey_no must be an integer"]}), 400

    # Validate source paths
    json_src = config.src_json(survey_no, vid)
    frames_src = config.raw_frames_dir(survey_no, vid)

    errors = []
    if not json_src.is_file():
        errors.append(f"Source JSON not found: {json_src}")
    if not frames_src.is_dir():
        errors.append(f"Raw frames directory not found: {frames_src}")
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    # Resume rule: load saved JSON if it exists, else load original.
    saved_json = config.out_json(survey_no, vid)
    json_to_load = str(saved_json) if saved_json.exists() else str(json_src)

    output_dir = config.workspace_base(survey_no)
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        parser_state.load(json_to_load, output_dir=str(output_dir))
    except Exception as exc:
        return jsonify({"ok": False, "errors": [str(exc)]}), 500

    parser_state.set_frames_dir(str(frames_src))
    _image_cache.clear()

    # Update global CONFIG
    CONFIG.update({
        "frames_dir":  str(frames_src),
        "json_path":   json_to_load,
        "output_dir":  str(output_dir),
        "initialized": True,
        "survey_no":   survey_no,
        "vid":         vid,
        "out_dir":     config.out_vid_dir(survey_no, vid),
    })

    task_log.log_open(survey_no, vid, parser_state.frame_count())

    print(f"[INFO] Opened survey{survey_no}/{vid} "
          f"({'resumed' if saved_json.exists() else 'new'}) – "
          f"{parser_state.frame_count()} frames")

    # Compute last-edited frame for auto-resume navigation
    info = task_log.read_log(survey_no, vid)
    last_edited_frame = (
        max(info.edited_positions) if (info and info.edited_positions) else None
    )

    return jsonify({
        "ok":                True,
        "survey_no":         survey_no,
        "vid":               vid,
        "resumed":           saved_json.exists(),
        "frame_count":       parser_state.frame_count(),
        "num_frames":        parser_state.frame_count(),
        "frame_indices":     parser_state.frame_indices(),
        "concepts":          parser_state.get_all_concepts(),
        "class_configuration": parser_state.get_class_configuration(),
        "video_info":        parser_state.get_video_info(),
        "class_colors":      {k: list(v) for k, v in CLASS_COLORS.items()},
        "last_edited_frame": last_edited_frame,
        "status":            task_log.compute_status(info, config.LAST_N_FRAMES),
    })


@app.route("/api/close_survey", methods=["POST"])
def api_close_survey():
    """
    Save JSON + frames then reset state so another VID can be opened.
    Called by the '← Surveys' back button.
    """
    if not CONFIG["initialized"] or CONFIG["survey_no"] is None:
        # Nothing to save – just reset
        _reset_survey_state()
        return jsonify({"ok": True})

    try:
        save_all_frames()
    except Exception as exc:
        print(f"[WARN] close_survey save failed: {exc}")
        # Still reset state so the user can navigate away
        _reset_survey_state()
        return jsonify({"ok": False, "error": str(exc)}), 500

    _reset_survey_state()
    return jsonify({"ok": True})


def _reset_survey_state() -> None:
    """Clear the in-memory survey state so a new VID can be opened."""
    _cancel_autosave()
    CONFIG.update({
        "frames_dir":  "",
        "json_path":   "",
        "output_dir":  "",
        "initialized": False,
        "survey_no":   None,
        "vid":         None,
        "out_dir":     None,
    })
    _image_cache.clear()


@app.route("/api/survey/delete", methods=["POST"])
def api_survey_delete():
    """
    Delete a survey's Clean_processed output (frames + JSON) and reset its task log.

    Body: {survey_no: int, vid: str}
    """
    body = request.get_json() or {}
    try:
        survey_no = int(body.get("survey_no"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "survey_no must be an integer"}), 400
    vid = (body.get("vid") or "").strip()
    if not vid:
        return jsonify({"ok": False, "error": "vid is required"}), 400

    # If this VID is currently open, refuse to delete
    if CONFIG.get("survey_no") == survey_no and CONFIG.get("vid") == vid:
        return jsonify({"ok": False, "error": "Survey is currently open – close it first"}), 409

    deleted = []

    # 1. Remove Clean_processed output directory for this VID
    out_dir = config.out_vid_dir(survey_no, vid)
    if out_dir.exists():
        try:
            shutil.rmtree(out_dir)
            deleted.append(str(out_dir))
        except OSError as exc:
            return jsonify({"ok": False, "error": f"Could not delete output dir: {exc}"}), 500

    # 2. Reset task log (delete the log file)
    log = config.log_path(survey_no, vid)
    if log.exists():
        try:
            log.unlink()
            deleted.append(str(log))
        except OSError as exc:
            print(f"[WARN] Could not delete log {log}: {exc}")

    # 3. Invalidate any cached backend global for this campaign
    _notify_backend_campaign_updated(survey_no)

    print(f"[INFO] Survey deleted: survey{survey_no}/{vid} – removed {deleted}")
    return jsonify({"ok": True, "deleted": deleted})


# ---------------------------------------------------------------------------
# Routes – setup
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html",
                           prefix=config.EDITOR_URL_PREFIX,
                           initialized=CONFIG["initialized"],
                           class_colors=json.dumps({
                               k: f"rgb({v[0]},{v[1]},{v[2]})"
                               for k, v in CLASS_COLORS.items()
                           }))


@app.route("/api/setup", methods=["POST"])
def api_setup():
    body = request.get_json()
    frames_dir = body.get("frames_dir", "").strip()
    json_path  = body.get("json_path", "").strip()
    output_dir = body.get("output_dir", "").strip()

    errors = []
    if not frames_dir or not Path(frames_dir).is_dir():
        errors.append("frames_dir is not a valid directory")
    if not json_path or not Path(json_path).is_file():
        errors.append("json_path is not a valid file")
    if not output_dir:
        errors.append("output_dir is required")
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    try:
        parser_state.load(json_path, output_dir=output_dir)
    except Exception as e:
        return jsonify({"ok": False, "errors": [str(e)]}), 500

    CONFIG.update({
        "frames_dir": frames_dir,
        "json_path":  json_path,
        "output_dir": output_dir,
        "initialized": True,
    })
    parser_state.set_frames_dir(frames_dir)
    _image_cache.clear()

    return jsonify({
        "ok": True,
        "frame_count": parser_state.frame_count(),
        "frame_indices": parser_state.frame_indices(),
        "concepts": parser_state.get_all_concepts(),
        "class_configuration": parser_state.get_class_configuration(),
        "video_info": parser_state.get_video_info(),
        "class_colors": {k: list(v) for k, v in CLASS_COLORS.items()},
    })


# ---------------------------------------------------------------------------
# Routes – frame data & image
# ---------------------------------------------------------------------------

@app.route("/api/frame/<int:pos>")
def api_frame(pos: int):
    """Return frame metadata, grouped detections, render_items, and geometry."""
    if not CONFIG["initialized"]:
        return jsonify({"error": "not initialized"}), 400

    frame = parser_state.get_frame_data(pos)
    if frame is None:
        return jsonify({"error": f"Frame {pos} not found"}), 404

    render_items = frame.get("render_items") or []
    for det in render_items:
        c = get_class_color(det.get("label", ""))
        det["_color"] = list(c)

    detections = frame.get("detections") or {}
    geometry = frame.get("geometry") or {}

    return jsonify({
        "frame_position": pos,
        "frame": frame.get("frame"),
        "class_count": frame.get("class_count") or {},
        "detections": detections,
        "render_items": render_items,
        "geometry": geometry,
        "has_image": parser_state.find_frame_image(pos, CONFIG["frames_dir"]) is not None,
    })


@app.route("/api/frame_image/<int:pos>")
def api_frame_image(pos: int):
    """Serve the raw frame image (no boxes – boxes drawn client-side on canvas)."""
    if not CONFIG["initialized"]:
        return jsonify({"error": "not initialized"}), 400

    cached = _cache_get(pos)
    if cached:
        return send_file(io.BytesIO(cached), mimetype="image/jpeg")

    img_path = parser_state.find_frame_image(pos, CONFIG["frames_dir"])
    if img_path:
        with open(img_path, "rb") as fh:
            data = fh.read()
        _cache_put(pos, data)
        ext = Path(img_path).suffix.lower()
        mime = "image/webp" if ext == ".webp" else ("image/png" if ext == ".png" else "image/jpeg")
        return send_file(io.BytesIO(data), mimetype=mime)
    else:
        ph = _placeholder_image(pos)
        _, buf = cv2.imencode(".jpg", ph)
        return send_file(io.BytesIO(buf.tobytes()), mimetype="image/jpeg")


@app.route("/api/frame_rendered/<int:pos>")
def api_frame_rendered(pos: int):
    """Return server-rendered frame with bounding boxes + geometry (for export preview)."""
    if not CONFIG["initialized"]:
        return jsonify({"error": "not initialized"}), 400
    frame_data = parser_state.get_frame_data(pos)
    if frame_data is None:
        return jsonify({"error": "frame not found"}), 404
    jpg = render_frame_with_boxes(
        pos,
        frame_data.get("render_items") or [],
        geometry=frame_data.get("geometry"),
    )
    return send_file(io.BytesIO(jpg), mimetype="image/jpeg")


# ---------------------------------------------------------------------------
# Routes – annotation editing
# ---------------------------------------------------------------------------

@app.route("/api/detection/update", methods=["POST"])
def api_update_detection():
    body = request.get_json()
    pos      = body["frame_position"]
    local_id = body["local_id"]
    updates  = body.get("updates", {})
    if "label" in updates:
        updates["label"] = resolve_label(updates["label"])

    # Capture state BEFORE update to detect real changes.
    before = None
    existing = next(
        (d for d in (parser_state.get_detections(pos) or []) if d.get("_local_id") == local_id),
        None,
    )
    if existing:
        before = {
            "label": existing.get("label"),
            "box_xyxy": existing.get("box_xyxy"),
            "score": existing.get("score"),
        }

    ok = parser_state.update_detection(pos, local_id, updates)
    if ok:
        _image_cache.pop(pos, None)
        # Log only if something actually changed (avoids counting a plain click).
        if before is not None:
            changed = (
                ("label" in updates and updates["label"] != before["label"])
                or ("box_xyxy" in updates and updates["box_xyxy"] != before["box_xyxy"])
                or ("score" in updates and updates["score"] != before["score"])
            )
            if changed:
                _log_edit(pos)
    return jsonify({"ok": ok})


@app.route("/api/detection/delete", methods=["POST"])
def api_delete_detection():
    body = request.get_json()
    pos      = body["frame_position"]
    local_id = body["local_id"]

    ok = parser_state.delete_detection(pos, local_id)
    _image_cache.pop(pos, None)
    if ok:
        _log_edit(pos)
    return jsonify({"ok": ok})


@app.route("/api/detection/bulk_delete", methods=["POST"])
def api_bulk_delete_detections():
    if not CONFIG["initialized"]:
        return jsonify({"ok": False, "error": "not initialized"}), 400

    body = request.get_json() or {}
    label = resolve_label(body.get("label") or "")
    if not label:
        return jsonify({"ok": False, "error": "label required"}), 400

    try:
        from_frame = int(body.get("from_frame"))
        to_frame = int(body.get("to_frame"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "from_frame and to_frame must be integers"}), 400

    result = parser_state.bulk_delete_by_label(label, from_frame, to_frame)
    for pos in range(result["from_frame"], result["to_frame"] + 1):
        _image_cache.pop(pos, None)

    # Log edits in a single batch for every position that had objects removed.
    if result.get("snapshots"):
        positions = []
        for pos_str in result["snapshots"]:
            try:
                positions.append(int(pos_str))
            except (TypeError, ValueError):
                pass
        if positions:
            _log_edits(positions)

    return jsonify({"ok": True, **result})


@app.route("/api/frame/bulk_restore", methods=["POST"])
def api_bulk_restore_frames():
    if not CONFIG["initialized"]:
        return jsonify({"ok": False, "error": "not initialized"}), 400

    body = request.get_json() or {}
    frames = body.get("frames") or {}
    if not isinstance(frames, dict) or not frames:
        return jsonify({"ok": False, "error": "frames required"}), 400

    restored = parser_state.bulk_restore_frames(frames)
    positions = []
    for pos_str in frames:
        try:
            pos_int = int(pos_str)
            _image_cache.pop(pos_int, None)
            positions.append(pos_int)
        except (TypeError, ValueError):
            pass
    if positions:
        _log_edits(positions)

    return jsonify({"ok": True, "restored": restored})


@app.route("/api/detection/add", methods=["POST"])
def api_add_detection():
    body  = request.get_json()
    pos   = body["frame_position"]
    label = resolve_label(body["label"])
    label = resolve_label(label)
    box   = body["box_xyxy"]
    score = body.get("score", 1.0)

    local_id = parser_state.add_detection(pos, label, box, score)
    _image_cache.pop(pos, None)
    if local_id:
        _log_edit(pos)
        dets = parser_state.get_detections(pos)
        new_det = next((d for d in dets if d.get("_local_id") == local_id), None)
        if new_det:
            c = get_class_color(new_det.get("label", ""))
            new_det["_color"] = list(c)
        return jsonify({"ok": True, "local_id": local_id, "detection": new_det})
    return jsonify({"ok": False}), 500


@app.route("/api/detection/bulk_update", methods=["POST"])
def api_bulk_update():
    """Replace all detections for a frame (called on frame save)."""
    body = request.get_json()
    pos  = body["frame_position"]
    dets = body["render_items"]

    ok = parser_state.replace_all_detections(pos, dets)
    _image_cache.pop(pos, None)
    if ok:
        _log_edit(pos)
    return jsonify({"ok": ok})


@app.route("/api/frame/restore", methods=["POST"])
def api_restore_frame():
    """Restore frame detections + geometry (undo/redo)."""
    body = request.get_json()
    pos = body["frame_position"]
    render_items = body.get("render_items") or []
    geometry = body.get("geometry")

    ok = parser_state.restore_frame_state(pos, render_items, geometry)
    _image_cache.pop(pos, None)
    if not ok:
        return jsonify({"ok": False}), 404

    frame_data = parser_state.get_frame_data(pos)
    if frame_data is None:
        return jsonify({"ok": False}), 404

    _log_edit(pos)  # undo/redo counts as an edit

    render_out = frame_data.get("render_items") or []
    for det in render_out:
        c = get_class_color(det.get("label", ""))
        det["_color"] = list(c)

    return jsonify({
        "ok": True,
        "render_items": render_out,
        "geometry": frame_data.get("geometry"),
    })


# ---------------------------------------------------------------------------
# Routes – road geometry editing
# ---------------------------------------------------------------------------

@app.route("/api/geometry/update", methods=["POST"])
def api_update_geometry():
    body = request.get_json()
    pos = body["frame_position"]
    updates = {}
    if "line_xyxy" in body:
        updates["line_xyxy"] = body["line_xyxy"]
    if "width_m" in body:
        updates["width_m"] = body["width_m"]
    if "encroachment" in body:
        updates["encroachment"] = body["encroachment"]
    if "draw_line" in body and body["draw_line"]:
        ok = parser_state.draw_geometry_line(
            pos,
            body["line_xyxy"],
            encroachment=bool(body.get("encroachment", False)),
        )
    elif "clear" in body and body["clear"]:
        ok = parser_state.clear_geometry(pos)
    else:
        ok = parser_state.update_geometry(pos, updates)

    _image_cache.pop(pos, None)
    if ok:
        _log_edit(pos)  # road-line edits count as edits
    geom = parser_state.get_geometry(pos) if ok else None
    return jsonify({"ok": ok, "geometry": geom})


# ---------------------------------------------------------------------------
# Routes – saving
# ---------------------------------------------------------------------------

@app.route("/api/save_frame", methods=["POST"])
def api_save_frame():
    """Save single frame image."""
    body = request.get_json()
    pos  = body["frame_position"]

    try:
        save_annotated_frame(pos)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/save_all", methods=["POST"])
def api_save_all():
    """Save ALL frames and write updated JSON to output directory."""
    try:
        save_all_frames()
        if CONFIG["survey_no"] is not None:
            actual_output_dir = str(config.out_vid_dir(CONFIG["survey_no"], CONFIG["vid"]))
        else:
            json_path = CONFIG.get("json_path")
            json_folder_name = Path(json_path).stem if json_path else "dataset"
            actual_output_dir = str(Path(CONFIG["output_dir"]) / json_folder_name)
        return jsonify({"ok": True, "output_dir": actual_output_dir})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/export_json", methods=["POST"])
def api_export_json():
    """Export only the updated JSON (no frame images)."""
    try:
        if CONFIG["survey_no"] is not None:
            dest = config.out_json(CONFIG["survey_no"], CONFIG["vid"])
            dest.parent.mkdir(parents=True, exist_ok=True)
            out_path = str(dest)
        else:
            json_path = CONFIG.get("json_path")
            json_folder_name = Path(json_path).stem if json_path else "dataset"
            json_file_name = Path(json_path).name if json_path else "dataset.json"
            annot_out = Path(CONFIG["output_dir"]) / json_folder_name
            annot_out.mkdir(parents=True, exist_ok=True)
            out_path = str(annot_out / json_file_name)
        parser_state.write_json(out_path)
        _notify_backend_campaign_updated(CONFIG.get("survey_no"))
        return jsonify({"ok": True, "path": out_path})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/new_task", methods=["POST"])
def api_new_task():
    """Initialize a brand-new task: load dataset + create a fresh log file."""
    body = request.get_json()
    frames_dir = body.get("frames_dir", "").strip()
    json_path  = body.get("json_path",  "").strip()
    output_dir = body.get("output_dir", "").strip()

    errors = []
    if not frames_dir or not Path(frames_dir).is_dir():
        errors.append("frames_dir is not a valid directory")
    if not json_path or not Path(json_path).is_file():
        errors.append("json_path is not a valid file")
    if not output_dir:
        errors.append("output_dir is required")
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    try:
        parser_state.load(json_path, output_dir=output_dir)
    except Exception as e:
        return jsonify({"ok": False, "errors": [str(e)]}), 500

    CONFIG.update({
        "frames_dir": frames_dir,
        "json_path":  json_path,
        "output_dir": output_dir,
        "initialized": True,
    })
    parser_state.set_frames_dir(frames_dir)
    _image_cache.clear()

    log_path = log_manager.start_new(frames_dir, json_path, output_dir)

    return jsonify({
        "ok": True,
        "log_path": log_path,
        "frame_count": parser_state.frame_count(),
        "frame_indices": parser_state.frame_indices(),
        "concepts": parser_state.get_all_concepts(),
        "class_configuration": parser_state.get_class_configuration(),
        "video_info": parser_state.get_video_info(),
        "class_colors": {k: list(v) for k, v in CLASS_COLORS.items()},
    })


@app.route("/api/continue_task", methods=["POST"])
def api_continue_task():
    """Continue a previous task: parse log file to restore paths + checkpoint.

    Key behaviour:
      - frames_dir  : same original raw frames path (unchanged)
      - json to LOAD: the UPDATED json at output_dir/{stem}/{stem}.json
                      (so editing resumes on top of saved edits)
      - json for DIFF: the ORIGINAL json_path stored in the log
                      (to correctly find which frames were changed)
      - CONFIG json_path: set to the UPDATED json, so future saves overwrite it
    """
    body     = request.get_json()
    log_path = body.get("log_path", "").strip()

    if not log_path or not Path(log_path).is_file():
        return jsonify({"ok": False, "errors": ["log_path is not a valid file"]}), 400

    try:
        info = LogManager.parse_log(log_path)
    except Exception as e:
        return jsonify({"ok": False, "errors": [f"Failed to parse log: {e}"]}), 500

    frames_dir        = info["frames_dir"]
    original_json_path = info["json_path"]    # original — used for diff only
    output_dir        = info["output_dir"]
    json_stem         = info.get("json_stem") or Path(original_json_path).stem

    # ── Validate frames dir and original json ──────────────────────────────
    errors = []
    if not frames_dir or not Path(frames_dir).is_dir():
        errors.append(f"frames_dir from log is not valid: {frames_dir}")
    if not original_json_path or not Path(original_json_path).is_file():
        errors.append(f"json_path from log is not valid: {original_json_path}")
    if errors:
        return jsonify({"ok": False, "errors": errors}), 400

    # ── Diff BEFORE loading (original vs updated, ground-truth checkpoint) ─
    diff_checkpoint = find_last_modified_frame(original_json_path, output_dir, json_stem)

    # ── Decide which JSON to load into the editor ─────────────────────────
    # If an exported (updated) JSON exists in the output dir → load that.
    # This means the editor continues from the last saved state, not from scratch.
    updated_json_path = Path(output_dir) / json_stem / f"{json_stem}.json"
    if updated_json_path.exists():
        working_json_path = str(updated_json_path)
    else:
        # No export done yet — load original
        working_json_path = original_json_path

    try:
        parser_state.load(working_json_path, output_dir=output_dir)
    except Exception as e:
        return jsonify({"ok": False, "errors": [str(e)]}), 500

    # CONFIG json_path = working path so saves overwrite the updated file
    CONFIG.update({
        "frames_dir": frames_dir,
        "json_path":  working_json_path,
        "output_dir": output_dir,
        "initialized": True,
    })
    parser_state.set_frames_dir(frames_dir)
    _image_cache.clear()

    # Attach logger to the existing log (append mode)
    log_manager.attach(log_path)

    # Use diff result if available; otherwise fall back to log checkpoint
    checkpoint = diff_checkpoint if diff_checkpoint is not None else info["last_saved_frame"]

    return jsonify({
        "ok": True,
        "log_path":           log_path,
        "frames_dir":         frames_dir,
        "original_json_path": original_json_path,
        "working_json_path":  working_json_path,
        "output_dir":         output_dir,
        "loaded_updated":     updated_json_path.exists(),
        "saved_frame_indices": info["saved_frame_indices"],
        "last_saved_frame":    checkpoint,
        "checkpoint_source":   "json_diff" if diff_checkpoint is not None else "log",
        "frame_count":  parser_state.frame_count(),
        "frame_indices": parser_state.frame_indices(),
        "concepts":     parser_state.get_all_concepts(),
        "class_configuration": parser_state.get_class_configuration(),
        "video_info":   parser_state.get_video_info(),
        "class_colors": {k: list(v) for k, v in CLASS_COLORS.items()},
    })


@app.route("/api/log_frame_saved", methods=["POST"])
def api_log_frame_saved():
    """Append a single frame-saved entry to the active log."""
    body = request.get_json()
    frame_position = body.get("frame_position")
    if frame_position is None:
        return jsonify({"ok": False, "error": "frame_position required"}), 400
    log_manager.log_frame(int(frame_position))
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Routes – status
# ---------------------------------------------------------------------------

@app.route("/api/status")
def api_status():
    return jsonify({
        "initialized": CONFIG["initialized"],
        "frames_dir":  CONFIG["frames_dir"],
        "json_path":   CONFIG["json_path"],
        "output_dir":  CONFIG["output_dir"],
        "frame_count": parser_state.frame_count() if CONFIG["initialized"] else 0,
        "concepts":    parser_state.get_all_concepts() if CONFIG["initialized"] else [],
        "class_colors": {k: list(v) for k, v in CLASS_COLORS.items()},
    })


# ---------------------------------------------------------------------------
# Health check  (no side effects; used by gunicorn/container health check)
# ---------------------------------------------------------------------------

@app.route("/healthz")
def healthz():
    """Lightweight health endpoint for container / proxy use."""
    import time
    global _storage_writable, _storage_writable_msg, _storage_check_time
    now = time.monotonic()
    if now - _storage_check_time > 60:
        _storage_writable, _storage_writable_msg = _check_storage_writable()
        _storage_check_time = now
    return jsonify({"status": "ok", "storage_writable": _storage_writable, "message": _storage_writable_msg})


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    config.validate()   # fail fast if ROOT_DIR is unset or invalid
    ap = argparse.ArgumentParser(description="Annotation Editor")
    # --host / --port override the .env values at runtime
    ap.add_argument("--host", default=None, help="Bind host (overrides .env HOST)")
    ap.add_argument("--port", type=int, default=None, help="Bind port (overrides .env PORT)")
    args = ap.parse_args()

    host = args.host or config.HOST
    port = args.port or config.PORT

    print(f"[INFO] ROOT_DIR          : {config.ROOT_DIR}")
    print(f"[INFO] EDITOR_URL_PREFIX : {config.EDITOR_URL_PREFIX!r}")
    print(f"[INFO] EDITOR_WORKSPACE_DIR: {config.EDITOR_WORKSPACE_DIR}")
    print(f"[INFO] LAST_N_FRAMES     : {config.LAST_N_FRAMES}")
    print(f"[INFO] STORAGE_PREFLIGHT : {config.STORAGE_PREFLIGHT}")
    print(f"[INFO] Starting server on http://{host}:{port}")

    # Storage write preflight
    if config.STORAGE_PREFLIGHT:
        ok, msg = _check_storage_writable(force=True)
        if ok:
            print("[INFO] storage write check OK")
        else:
            print(f"[WARN] storage write check FAILED: {msg}. "
                  "Check the service account has roles/storage.objectUser on the bucket "
                  "and the mount is not read-only.")

    app.run(host=host, port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
