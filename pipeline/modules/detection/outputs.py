"""Turn detections into the pipeline's JSON and annotated frames.

JSON layout is the same as the earlier sam3_batch output, so later stages read it unchanged.
road.geometry is null here (it needs segmentation masks, which the TensorRT path does not make).
"""
from __future__ import annotations

import json
import os
from collections import Counter, defaultdict
from pathlib import Path

from .config import DetectionConfig
from .detector import Detection


def _round(box) -> list[float]:
    return [round(float(v), 2) for v in box]


def _grouped(dets: list[Detection]) -> list[dict]:
    by_label = defaultdict(list)
    for d in dets:
        by_label[d.label].append(d)
    return [{"label": label, "count": len(items),
             "instances": [{"id": i, "score": round(d.score, 4), "box_xyxy": _round(d.box_xyxy)}
                           for i, d in enumerate(items, 1)]}
            for label, items in sorted(by_label.items())]


EXTRA_GROUPS = {
    "commercial building": "surrounding",
    "drainage": "surrounding",
}
EXTRA_COLORS = {
    "commercial building": (65, 105, 225),  # Royal Blue
    "drainage": (0, 128, 128),              # Teal
}


def frame_record(frame_name: str, dets: list[Detection], cfg: DetectionConfig) -> dict:
    group_of = {c.name: c.group for c in cfg.classes}
    group_of.update(EXTRA_GROUPS)
    pick = lambda g: [d for d in dets if group_of.get(d.label) == g]
    counts = Counter(d.label for d in dets)
    return {
        "frame": frame_name,
        "class_count": {k: counts[k] for k in sorted(counts)},
        "detections": {
            "surrounding": _grouped(pick("surrounding")),
            "road": {
                "objects": _grouped(pick("road_object")),
                "surface": [{"label": d.label, "score": round(d.score, 4), "box_xyxy": _round(d.box_xyxy)}
                            for d in pick("road_surface")],
                "geometry": None,
            },
        },
    }


def write_json(job_name: str, records: list[dict], path: Path, cfg: DetectionConfig) -> None:
    """Atomic write: a half-written JSON never exists (it doubles as the 'job finished' marker)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    class_config = {c.name: round(c.threshold, 4) for c in cfg.classes}
    # Provide thresholds for dynamically relabeled classes if present
    all_labels = set().union(*(r["class_count"].keys() for r in records)) if records else set()
    if "commercial building" in all_labels and "commercial building" not in class_config:
        class_config["commercial building"] = class_config.get("building", 0.56)
    if "drainage" in all_labels and "drainage" not in class_config:
        class_config["drainage"] = 0.65

    doc = {
        "folder": job_name,
        "num_frames": len(records),
        "metadata": {
            "class_configuration": {k: class_config[k] for k in sorted(class_config)},
            "detector": {"name": "dart", "imgsz": cfg.imgsz, "backbone": cfg.backbone, "enc_dec": cfg.enc_dec},
        },
        "frames": records,
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False))
    os.replace(tmp, path)


def save_annotated(image, dets: list[Detection], out_path: Path, cfg: DetectionConfig) -> None:
    """Boxes + 'label score' captions on the frame."""
    from PIL import ImageDraw, ImageFont
    color_of = {c.name: c.color for c in cfg.classes}
    color_of.update(EXTRA_COLORS)
    img = image.convert("RGB")
    w, h = img.size
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=max(14, min(w, h) // 80))
    for d in dets:
        x1, y1, x2, y2 = (max(0, min(int(round(v)), lim - 1)) for v, lim in zip(d.box_xyxy, (w, h, w, h)))
        color = color_of.get(d.label, (255, 64, 64))
        draw.rectangle([x1, y1, x2, y2], outline=color, width=cfg.box_width)
        text = f"{d.label} {d.score:.2f}"
        tw = draw.textlength(text, font=font)
        ty = y1 - 18 if y1 >= 18 else y1 + 1
        draw.rectangle([x1, ty, x1 + tw + 4, ty + 17], fill=color)
        draw.text((x1 + 2, ty + 1), text, fill=(255, 255, 255), font=font)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=cfg.jpeg_quality, optimize=True)
