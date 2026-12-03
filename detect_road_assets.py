#!/usr/bin/env python3
"""Panorama road-asset detection (custom class set), built on the existing detection package.

Reuses: config loading (model/engine/inference/output sections), TensorRT engine lookup,
DART predictor loading, Detector, BBoxFilter. Only the class list and the pipeline differ.

Per equirectangular panorama:
  1. FULL panorama  -> electric_pole, street_light, trees, road_sign_board, toll_booth, building
  2. FRONT face     -> road, cracks, road_edge_white_line
     (perspective view cut from the panorama, detected, boxes projected back onto the pano)

Run with the detection venv:
    python detect_road_assets.py --input data/surveyed --output data/processed
    python detect_road_assets.py --input data/surveyed/survey10 --output data/processed
    python detect_road_assets.py --input data/surveyed/survey10 --output data/processed/survey10
    python detect_road_assets.py --input data/surveyed/survey10/VID_..._segment_2 --output data/processed
    python detect_road_assets.py --input pano.jpg --output out/ --pitch -15 --show

Input : the surveyed root (surveyed/survey<n>/VID_*/), one survey<n> folder, one VID_* job folder, or one image.
Output: <output>/survey<n>/<job>/frames/<frame>.jpg   (annotated panoramas)
        <output>/survey<n>/<job>/<job>.json
        (survey<n> is not repeated if --output already ends with it)
A job whose JSON already exists is skipped; --overwrite redoes it.
"""
from __future__ import annotations

import argparse
import dataclasses
import importlib
import json
import logging
import math
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

SURVEY_RE = re.compile(r"survey[_-]?\d+", re.I)   # folder names treated as a "survey" level

# The detection package is pipeline/modules/detection in the full project, or ./detection standalone.
try:
    importlib.import_module("pipeline.modules.detection")
    PKG = "pipeline.modules.detection"
except ImportError:
    PKG = "detection"


def _imp(name: str):
    return importlib.import_module(f"{PKG}.{name}")


_cfg_mod, _det_mod = _imp("config"), _imp("detector")
BBoxFilter, BBoxFilterConfig = _imp("bbox_filter").BBoxFilter, _imp("bbox_filter").BBoxFilterConfig
ClassSpec, DetectionConfig, ConfigError, load_config = (
    _cfg_mod.ClassSpec, _cfg_mod.DetectionConfig, _cfg_mod.ConfigError, _cfg_mod.load_config)
Detection, Detector, build_predictor = _det_mod.Detection, _det_mod.Detector, _det_mod.build_predictor
EngineStore = _imp("engines").EngineStore
hardware_key, probe_runtime = _imp("hardware").hardware_key, _imp("hardware").probe_runtime
DetectionPaths = _imp("paths").DetectionPaths

log = logging.getLogger("road_assets")

# ======================================================================================
# EDIT HERE: classes.   name, prompt (text sent to the model), threshold, colour, group, view
# view "pano"  = detected on the full panorama
# view "front" = detected only on the front-face perspective crop
# ======================================================================================
CLASS_TABLE = [
    ("road",        "road",                 0.50, (150, 90, 255), "road_surface", "front"),
    ("cracks",      "cracks",               0.40, (255, 40, 40),  "road_surface", "front"),
    ("edge line",   "road edge white line", 0.60, (0, 220, 255),  "road_surface", "front"),
    ("street light", "street light",        0.75, (255, 255, 0),  "surrounding",  "pano"),
    ("electric pole",    "electric pole",   0.77, (255, 140, 0),  "surrounding",  "pano"),
    ("trees",       "trees",                0.50, (40, 200, 60),  "surrounding",  "pano"),
    ("sign",        "road signs board",     0.50, (255, 60, 200), "surrounding",  "pano"),
    ("toll booth",  "toll booth",           0.77, (0, 120, 255),  "surrounding",  "pano"),
    ("building",    "building",             0.77, (65, 105, 225), "surrounding",  "pano"),
]
CLASSES = tuple(ClassSpec(n, p, t, c, g) for n, p, t, c, g, _ in CLASS_TABLE)
VIEW_OF = {n: v for n, _, _, _, _, v in CLASS_TABLE}
PANO_CLASSES = {n for n, v in VIEW_OF.items() if v == "pano"}
FRONT_CLASSES = {n for n, v in VIEW_OF.items() if v == "front"}

# Minimum box area as a FRACTION of the view's area (resolution independent). Smaller boxes are dropped,
# so far-away objects are not annotated. Pano classes: fraction of the panorama. Front classes
# (road/cracks/edge line): fraction of the front-face view. Tune with --area-scale (x all values).
# px^2 shown for a 1920x960 panorama / 1008x1008 face.
MIN_AREA = {
    "pole":         0.0003,   # ~550 px^2
    "street light": 0.0004,   # ~740 px^2
    "trees":        0.0020,   # ~2800 px^2
    "sign":         0.0003,   # ~550 px^2
    "toll booth":   0.0020,   # ~3700 px^2
    "building":     0.0030,   # ~5500 px^2
    "road":         0.0500,   # ~51000 px^2 (face)
    "cracks":       0.0030,   # ~3000 px^2 (face)
    "edge line":    0.0100,   # ~10000 px^2 (face)
}

# Used only when config/detection.toml is missing.
FALLBACK = dict(imgsz=1008, checkpoint="sam3.pt", backbone="trt", enc_dec="trt", max_classes=4,
                nms_iou=0.7, per_class_nms=True, warmup=3, annotated_frames=True, jpeg_quality=92,
                box_width=2, image_extensions=(".jpg", ".jpeg", ".png", ".bmp"), filter_enabled=True)


def build_cfg(path: Path):
    """Model/engine/inference/output settings come from the project's TOML; classes are ours."""
    base = None
    if path.is_file():
        try:
            base = load_config(path)
        except ConfigError as e:
            log.warning("could not use %s (%s); falling back to built-in model settings", path, e)
    else:
        log.warning("%s not found; using built-in model settings", path)
    if base is not None:
        return dataclasses.replace(base, classes=CLASSES)
    return DetectionConfig(classes=CLASSES, **FALLBACK)


def make_detector(cfg, paths) -> "Detector":
    """Same loading path as the worker: engine check -> DART predictor -> Detector."""
    engines = None
    if cfg.needs_engines:
        engines = EngineStore(paths.engines_dir, hardware_key(probe_runtime()))
        missing = engines.missing(cfg)
        if missing:
            raise RuntimeError(f"TensorRT engine(s) not built for this GPU: {missing} "
                               f"(expected in {engines.dir}). Run: python setup_detection.py")
    log.info("loading detector (backbone=%s, enc_dec=%s, imgsz=%d, classes=%d, max_classes=%d)",
             cfg.backbone, cfg.enc_dec, cfg.imgsz, len(cfg.classes), cfg.max_classes)
    return Detector(cfg, build_predictor(cfg, paths, engines))


# ======================================================================================
# Equirectangular panorama <-> perspective face
# ======================================================================================
class FaceProjector:
    """Perspective view of an equirectangular panorama.
    yaw: degrees, 0 = panorama centre, + = right. pitch: degrees, + = up (negative sees more road)."""

    def __init__(self, pano_w: int, pano_h: int, size: int = 1008, fov: float = 90.0,
                 yaw: float = 0.0, pitch: float = 0.0):
        self.w, self.h, self.size = pano_w, pano_h, size
        self.f = (size / 2) / math.tan(math.radians(fov) / 2)
        self.yaw, self.pitch = math.radians(yaw), math.radians(pitch)
        self._grid = None

    def to_pano(self, px, py):
        """Face pixel coords (pixel-index convention) -> panorama pixel coords (u, v).
        u is unwrapped around the face centre, so it can be <0 or >=W near the seam."""
        c = (self.size - 1) / 2
        x = np.asarray(px, dtype=np.float64) - c
        y = np.asarray(py, dtype=np.float64) - c
        sp, cp = math.sin(self.pitch), math.cos(self.pitch)
        dy = -y * cp + self.f * sp
        dz = y * sp + self.f * cp
        sy, cy = math.sin(self.yaw), math.cos(self.yaw)
        wx = x * cy + dz * sy
        wz = -x * sy + dz * cy
        lon = np.arctan2(wx, wz)
        lon = self.yaw + (lon - self.yaw + np.pi) % (2 * np.pi) - np.pi
        lat = np.arctan2(dy, np.hypot(wx, wz))
        return (lon / (2 * np.pi) + 0.5) * self.w - 0.5, (0.5 - lat / np.pi) * self.h - 0.5

    def render(self, pano: Image.Image) -> Image.Image:
        """Bilinear sample of the panorama (wraps horizontally, clamps vertically)."""
        if self._grid is None:
            gx, gy = np.meshgrid(np.arange(self.size), np.arange(self.size))
            self._grid = self.to_pano(gx, gy)
        u, v = self._grid
        src = np.asarray(pano.convert("RGB"))
        h, w = src.shape[:2]
        x0 = np.floor(u).astype(np.int64)
        fx = (u - x0)[..., None].astype(np.float32)
        y0f = np.floor(v)
        fy = (v - y0f)[..., None].astype(np.float32)
        xa, xb = x0 % w, (x0 + 1) % w
        ya = np.clip(y0f.astype(np.int64), 0, h - 1)
        yb = np.clip(ya + 1, 0, h - 1)
        top = src[ya, xa] * (1 - fx) + src[ya, xb] * fx
        bot = src[yb, xa] * (1 - fx) + src[yb, xb] * fx
        out = top * (1 - fy) + bot * fy
        return Image.fromarray(np.clip(out + 0.5, 0, 255).astype(np.uint8))

    def box_polygon(self, box, n: int = 32) -> np.ndarray:
        """Face box -> its outline in panorama pixels (edges curve in equirectangular space)."""
        x1, y1, x2, y2 = (float(v) for v in box)
        t = np.linspace(0, 1, n, endpoint=False)
        xs = np.concatenate([x1 + (x2 - x1) * t, np.full(n, x2), x2 - (x2 - x1) * t, np.full(n, x1)]) - 0.5
        ys = np.concatenate([np.full(n, y1), y1 + (y2 - y1) * t, np.full(n, y2), y2 - (y2 - y1) * t]) - 0.5
        u, v = self.to_pano(xs, ys)
        return np.stack([u, v], axis=1)

    def box_to_pano(self, box) -> list[float]:
        """Axis-aligned panorama box that encloses the projected face box."""
        p = self.box_polygon(box)
        return [float(np.clip(p[:, 0].min(), 0, self.w - 1)), float(np.clip(p[:, 1].min(), 0, self.h - 1)),
                float(np.clip(p[:, 0].max(), 0, self.w - 1)), float(np.clip(p[:, 1].max(), 0, self.h - 1))]


# ======================================================================================
# Same-class nesting filter
# ======================================================================================
_bf = _imp("bbox_filter")
_box_area, _box_containment = _bf._box_area, _bf._box_containment
_box_intersection_area, _box_union = _bf._box_intersection_area, _bf._box_union


def drop_nested(dets, thr: float = 0.9):
    """Same class only: if a box lies (>= thr of its area) inside a bigger box, drop it, keep the parent."""
    keep = []
    for i, a in enumerate(dets):
        aa, nested = _box_area(a.box_xyxy), False
        for j, b in enumerate(dets):
            if i == j or a.label != b.label:
                continue
            ab = _box_area(b.box_xyxy)
            parent = ab > aa or (ab == aa and j < i)
            if parent and _box_containment(a.box_xyxy, b.box_xyxy) >= thr:
                nested = True
                break
        if not nested:
            keep.append(a)
    return keep


def merge_overlapping(dets, thr: float = 0.5):
    """Same class only: if two boxes overlap by more than thr of the SMALLER box's area, replace them
    with one box (their union, higher score). Repeats until no pair is left, so chains collapse."""
    out = list(dets)
    changed = True
    while changed:
        changed = False
        for i in range(len(out)):
            for j in range(i + 1, len(out)):
                a, b = out[i], out[j]
                if a.label != b.label:
                    continue
                small = min(_box_area(a.box_xyxy), _box_area(b.box_xyxy))
                if small > 0 and _box_intersection_area(a.box_xyxy, b.box_xyxy) / small > thr:
                    out[i] = Detection(a.label, max(a.score, b.score), _box_union(a.box_xyxy, b.box_xyxy))
                    del out[j]
                    changed = True
                    break
            if changed:
                break
    return out


# ======================================================================================
# Drawing
# ======================================================================================
def _font(size: int):
    return ImageFont.load_default(size=max(10, size))


def _caption(draw, x, y, text, color, font):
    th = font.size + 4
    tw = draw.textlength(text, font=font)
    ty = y - th if y - th >= 0 else y
    draw.rectangle([x, ty, x + tw + 6, ty + th], fill=color)
    dark = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2] > 170   # black text on light colours
    draw.text((x + 3, ty + 1), text, fill=(0, 0, 0) if dark else (255, 255, 255), font=font)


def _polyline(draw, poly, w, color, width):
    """Closed polyline; redrawn at +-W so outlines crossing the seam show on both sides."""
    for shift in (-w, 0, w):
        xs = poly[:, 0] + shift
        if xs.max() < 0 or xs.min() >= w:
            continue
        pts = [(float(a), float(b)) for a, b in zip(xs, poly[:, 1])]
        draw.line(pts + [pts[0]], fill=color, width=width, joint="curve")


def annotate_pano(pano: Image.Image, pano_dets, face_items, proj: FaceProjector, cfg, counts) -> Image.Image:
    """pano_dets: native boxes. face_items: [(Detection in face px, outline polygon in pano px)]."""
    img = pano.copy()
    d, col = ImageDraw.Draw(img), {c.name: c.color for c in cfg.classes}
    W, H = img.size
    font, bw = _font(W // 110), max(cfg.box_width, W // 800)
    _polyline(d, proj.box_polygon((0, 0, proj.size, proj.size)), W, (255, 255, 255), bw)  # front-face area
    for det in pano_dets:
        x1, y1, x2, y2 = det.box_xyxy
        c = col.get(det.label, (255, 64, 64))
        d.rectangle([x1, y1, x2, y2], outline=c, width=bw)
        _caption(d, x1, y1, f"{det.label} {det.score:.2f}", c, font)
    for det, poly in face_items:
        c = col.get(det.label, (255, 64, 64))
        _polyline(d, poly, W, c, bw)
        i = int(np.argmin(poly[:, 1]))
        _caption(d, float(np.clip(poly[i, 0], 0, W - 1)), float(max(0, poly[i, 1])),
                 f"{det.label} {det.score:.2f}", c, font)
    y = 10                                                   # legend: only classes found in this frame
    for c in cfg.classes:
        if counts.get(c.name):
            _caption(d, 10, y + font.size + 4, f"{c.name} x{counts[c.name]}", c.color, font)
            y += font.size + 8
    return img


# ======================================================================================
# Pipeline
# ======================================================================================
def _r(box):
    return [round(float(v), 2) for v in box]


def process_frame(path: Path, detector, cfg, filt, proj_args: dict, out_jpg: Path,
                  nest_thr: float | None, merge_thr: float | None, show: bool = False) -> dict:
    with Image.open(path) as im:
        pano = im.convert("RGB")
    W, H = pano.size
    proj = FaceProjector(W, H, **proj_args)
    face = proj.render(pano)

    # full panorama -> surrounding classes only; front face -> road / cracks / edge line only
    pano_dets = [d for d in detector.detect(pano) if d.label in PANO_CLASSES]
    face_dets = [d for d in detector.detect(face) if d.label in FRONT_CLASSES]
    if filt is not None:
        pano_dets = filt.filter(pano_dets, W, H)
        face_dets = filt.filter(face_dets, face.width, face.height)
    if nest_thr is not None:
        pano_dets = drop_nested(pano_dets, nest_thr)
        face_dets = drop_nested(face_dets, nest_thr)
    if merge_thr is not None:
        pano_dets = merge_overlapping(pano_dets, merge_thr)
        face_dets = merge_overlapping(face_dets, merge_thr)

    face_items = [(d, proj.box_polygon(d.box_xyxy)) for d in face_dets]
    counts = Counter(d.label for d in pano_dets) + Counter(d.label for d in face_dets)
    ann = annotate_pano(pano, pano_dets, face_items, proj, cfg, counts)
    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    ann.save(out_jpg, quality=cfg.jpeg_quality, optimize=True)
    if show:
        ann.show(title=path.stem)

    return {
        "frame": path.name,
        "size": [W, H],
        "class_count": {k: counts[k] for k in sorted(counts)},
        "panorama": [{"label": d.label, "score": round(d.score, 4), "box_xyxy": _r(d.box_xyxy)}
                     for d in pano_dets],
        "front_face": [{"label": d.label, "score": round(d.score, 4),
                        "box_xyxy": _r(proj.box_to_pano(d.box_xyxy)), "box_xyxy_face": _r(d.box_xyxy)}
                       for d in face_dets],
    }


# ======================================================================================
# Job discovery and output layout
# ======================================================================================
def _images(p: Path, exts) -> list[Path]:
    return sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in exts)


def _out_rel(job_dir: Path, root: Path) -> Path:
    """Output sub-path of a job: survey<n>/<job> when a survey<n> ancestor exists,
    otherwise the path relative to the input root (or just the job name)."""
    job_dir = job_dir.resolve()
    parts = job_dir.parts
    for i in range(len(parts) - 1, -1, -1):          # nearest survey<n> ancestor
        if SURVEY_RE.fullmatch(parts[i]):
            return Path(*parts[i:])
    root = root.resolve()
    return Path(job_dir.name) if job_dir == root else job_dir.relative_to(root)


def find_jobs(src: Path, exts, only_surveys=None) -> list[tuple[Path, list[Path]]]:
    """[(relative output path, frames)]. Any folder that directly contains images is a job
    (leaf); the tree below `src` is walked recursively, so surveyed/ -> survey<n>/ -> VID_*/ works."""
    jobs = []
    if src.is_file():
        d = src.resolve().parent
        jobs.append((_out_rel(d, d), [src]))
    else:
        for dirpath, dirnames, _ in os.walk(src):
            dirnames.sort()
            d = Path(dirpath)
            frames = _images(d, exts)
            if frames:
                jobs.append((_out_rel(d, src), frames))
                dirnames.clear()                      # a job folder is a leaf, don't descend
    if only_surveys:
        want = {s.lower() for s in only_surveys}
        jobs = [j for j in jobs if len(j[0].parts) > 1 and j[0].parts[0].lower() in want]
    return jobs


def out_dir_for(rel: Path, output: Path) -> Path:
    """<output>/survey<n>/<job>, without repeating survey<n> when --output already ends with it."""
    parts = rel.parts
    if len(parts) > 1 and output.resolve().name.lower() == parts[0].lower():
        rel = Path(*parts[1:])
    return output / rel


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, required=True,
                    help="surveyed root, one survey<n> folder, one job folder, or one image")
    ap.add_argument("--output", type=Path, required=True,
                    help="processed root (survey<n>/<job>/ is created inside; survey<n> is not repeated "
                         "if this path already ends with it)")
    ap.add_argument("--surveys", nargs="+", default=None, metavar="SURVEY",
                    help="only process these survey folders, e.g. --surveys survey10 survey11")
    ap.add_argument("--root", type=Path, default=HERE, help="project root (config/, models/, engines/)")
    ap.add_argument("--config", type=Path, default=None, help="default: <root>/config/detection.toml")
    ap.add_argument("--face-size", type=int, default=None, help="front-face side in px (default: model imgsz)")
    ap.add_argument("--fov", type=float, default=90.0, help="front-face horizontal FOV, degrees")
    ap.add_argument("--yaw", type=float, default=0.0, help="front direction, degrees (0 = pano centre)")
    ap.add_argument("--pitch", type=float, default=0.0, help="degrees, negative looks down at the road")
    ap.add_argument("--nest-thr", type=float, default=0.9,
                    help="same-class box is dropped if this fraction of it lies inside a bigger one")
    ap.add_argument("--keep-nested", action="store_true", help="do not remove nested same-class boxes")
    ap.add_argument("--merge-thr", type=float, default=0.5,
                    help="same-class boxes overlapping more than this fraction of the smaller box are merged")
    ap.add_argument("--no-merge", action="store_true", help="do not merge overlapping same-class boxes")
    ap.add_argument("--area-scale", type=float, default=1.0,
                    help="multiply every minimum-area threshold (e.g. 2 = reject more small boxes)")
    ap.add_argument("--no-filter", action="store_true", help="skip the BBoxFilter clean-up")
    ap.add_argument("--overwrite", action="store_true", help="redo jobs that already have a JSON")
    ap.add_argument("--show", action="store_true", help="open each annotated frame (use on a few frames)")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(levelname)s|%(message)s")
    paths = DetectionPaths(args.root.resolve())
    cfg = build_cfg(args.config or paths.config)

    jobs = find_jobs(args.input, cfg.image_extensions, args.surveys)
    if not jobs:
        log.error("no images found in %s", args.input)
        return 1

    def json_path(rel: Path) -> Path:
        return out_dir_for(rel, args.output) / f"{rel.name}.json"

    todo = [j for j in jobs if args.overwrite or not json_path(j[0]).exists()]
    surveys = sorted({rel.parts[0] for rel, _ in jobs if len(rel.parts) > 1})
    log.info("%d job(s) in %d survey folder(s): %d to run, %d already done",
             len(jobs), len(surveys), len(todo), len(jobs) - len(todo))
    if not todo:
        return 0

    detector = make_detector(cfg, paths)
    detector.warmup(Image.new("RGB", (cfg.imgsz, cfg.imgsz)), cfg.warmup)
    filt = None
    if cfg.filter_enabled and not args.no_filter:
        filt = BBoxFilter(BBoxFilterConfig(
            min_normalized_area={k: v * args.area_scale for k, v in MIN_AREA.items()}, containment_rules=[], relabel_rules=[],
            parent_containment_threshold=2.0,                 # >1 = never merge; nesting is drop_nested()
            enable_hoarding_lower_end_filter=False, enable_drainage_puddle_filter=False))
    proj_args = dict(size=args.face_size or cfg.imgsz, fov=args.fov, yaw=args.yaw, pitch=args.pitch)
    nest_thr = None if args.keep_nested else args.nest_thr
    merge_thr = None if args.no_merge else args.merge_thr

    done, failed = [], []
    for n, (rel, frames) in enumerate(todo, 1):
        name = rel.name                                       # job name (VID_...)
        survey = rel.parts[0] if len(rel.parts) > 1 else None
        out_job = out_dir_for(rel, args.output)
        tag, t0, records = f"[{n}/{len(todo)}] {rel.as_posix()}", time.perf_counter(), []
        log.info("%s %d frames", tag, len(frames))
        try:
            detector.timing = type(detector.timing)()
            for i, path in enumerate(frames, 1):
                try:
                    records.append(process_frame(path, detector, cfg, filt, proj_args,
                                                 out_job / "frames" / f"{path.stem}.jpg",
                                                 nest_thr, merge_thr, args.show))
                except Exception as e:
                    raise RuntimeError(f"failed on {path.name}: {e}") from e
                if i % 25 == 0 or i == len(frames):
                    log.info("%s %d/%d frames (%.1f fps)", tag, i, len(frames), i / (time.perf_counter() - t0))
            doc = {
                "survey": survey,
                "folder": name,
                "num_frames": len(records),
                "metadata": {
                    "class_configuration": {c.name: round(c.threshold, 4) for c in cfg.classes},
                    "front_face": {**proj_args, "classes": sorted(FRONT_CLASSES)},
                    "detector": {"name": "dart", "imgsz": cfg.imgsz, "backbone": cfg.backbone,
                                 "enc_dec": cfg.enc_dec},
                },
                "frames": records,
            }
            jp = json_path(rel)
            tmp = jp.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False))
            os.replace(tmp, jp)                                # written last = "job finished" marker
            found = sum(sum(r["class_count"].values()) for r in records)
            log.info("%s DONE: %d detections | %s | -> %s", tag, found, detector.timing.summary(), jp)
            done.append(rel.as_posix())
        except Exception:
            log.exception("%s FAILED - no JSON written, it will be retried on the next run; continuing", tag)
            failed.append(rel.as_posix())

    if failed:
        log.error("%d job(s) failed: %s", len(failed), ", ".join(failed))
    print("RESULT " + json.dumps({"jobs": len(done), "failed": failed}), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())