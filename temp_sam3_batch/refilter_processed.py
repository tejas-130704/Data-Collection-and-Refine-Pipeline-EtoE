"""Post-filter an existing processed survey JSON and redraw affected frames.

No SAM3 inference — reads destination JSON + surveyed raw frames, overwrites
annotated JPGs and the JSON in place.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

from PIL import Image

from .annotate import annotate_frame
from .config import SAM3Config
from .engine import Detection, FrameResult
from .filter_node import FilterNode, containment_ratio
from .io_utils import save_annotated_frame
from .road_geometry import SurfaceGeometry

HOARDING_INSIDE_LABELS = ("building", "commercial building")
HOARDING_INSIDE_THRESHOLD = 0.90  # drop when containment > this


def _iter_groups(frame: Dict[str, Any]) -> List[List[Dict[str, Any]]]:
    det = frame.get("detections") or {}
    groups: List[List[Dict[str, Any]]] = [list(det.get("surrounding") or [])]
    road = det.get("road") or {}
    groups.append(list(road.get("objects") or []))
    return groups


def _collect_boxes(frame: Dict[str, Any], labels: Sequence[str]) -> List[List[float]]:
    boxes: List[List[float]] = []
    wanted = set(labels)
    for groups in _iter_groups(frame):
        for group in groups:
            if group.get("label") not in wanted:
                continue
            for inst in group.get("instances") or []:
                box = inst.get("box_xyxy")
                if box and len(box) == 4:
                    boxes.append([float(v) for v in box])
    return boxes


def _hoarding_inside_building(box: Sequence[float], outers: Sequence[Sequence[float]]) -> bool:
    inner = [float(v) for v in box]
    return any(containment_ratio(inner, list(outer)) > HOARDING_INSIDE_THRESHOLD for outer in outers)


def _filter_hoarding_groups(groups: List[Dict[str, Any]], outers: Sequence[Sequence[float]]) -> Tuple[List[Dict[str, Any]], int]:
    dropped = 0
    out: List[Dict[str, Any]] = []
    for group in groups:
        if group.get("label") != "hoarding":
            out.append(group)
            continue
        kept = []
        for inst in group.get("instances") or []:
            box = inst.get("box_xyxy")
            if box and _hoarding_inside_building(box, outers):
                dropped += 1
                continue
            kept.append(inst)
        if not kept:
            continue
        for i, inst in enumerate(kept, start=1):
            inst["id"] = i
        out.append({"label": "hoarding", "count": len(kept), "instances": kept})
    return out, dropped


def _recount_class_count(frame: Dict[str, Any]) -> Dict[str, int]:
    counts: Counter[str] = Counter()
    det = frame.get("detections") or {}
    for group in det.get("surrounding") or []:
        counts[str(group["label"])] += int(group.get("count") or len(group.get("instances") or []))
    road = det.get("road") or {}
    for group in road.get("objects") or []:
        counts[str(group["label"])] += int(group.get("count") or len(group.get("instances") or []))
    for surf in road.get("surface") or []:
        counts[str(surf["label"])] += 1
    return {k: counts[k] for k in sorted(counts)}


def filter_frame_json(frame: Dict[str, Any]) -> int:
    outers = _collect_boxes(frame, HOARDING_INSIDE_LABELS)
    if not outers:
        return 0
    det = frame.setdefault("detections", {})
    surrounding, n_s = _filter_hoarding_groups(list(det.get("surrounding") or []), outers)
    road = det.setdefault("road", {})
    objects, n_o = _filter_hoarding_groups(list(road.get("objects") or []), outers)
    dropped = n_s + n_o
    if dropped:
        det["surrounding"] = surrounding
        road["objects"] = objects
        frame["class_count"] = _recount_class_count(frame)
    return dropped


def _detections_from_frame(frame: Dict[str, Any]) -> List[Detection]:
    dets: List[Detection] = []
    det = frame.get("detections") or {}
    for group in det.get("surrounding") or []:
        label = str(group["label"])
        for inst in group.get("instances") or []:
            dets.append(Detection(label=label, score=float(inst.get("score") or 0.0), box_xyxy=list(inst["box_xyxy"])))
    road = det.get("road") or {}
    for group in road.get("objects") or []:
        label = str(group["label"])
        for inst in group.get("instances") or []:
            dets.append(Detection(label=label, score=float(inst.get("score") or 0.0), box_xyxy=list(inst["box_xyxy"])))
    for surf in road.get("surface") or []:
        dets.append(Detection(
            label=str(surf["label"]),
            score=float(surf.get("score") or 0.0),
            box_xyxy=list(surf["box_xyxy"]),
        ))
    return dets


def _geometry_from_frame(frame: Dict[str, Any]) -> Dict[str, SurfaceGeometry]:
    geom = ((frame.get("detections") or {}).get("road") or {}).get("geometry")
    if not geom or not geom.get("line_xyxy"):
        return {}
    line = [float(v) for v in geom["line_xyxy"]]
    return {
        "road": SurfaceGeometry(
            y_row=0,
            line_start_x=None,
            line_end_x=None,
            pixel_count=0,
            width_m=float(geom.get("width_m") or 0.0),
            encroachment=bool(geom.get("encroachment")),
            line_equirect_xyxy=line,
        )
    }


def reannotate_frame(
    frame: Dict[str, Any],
    raw_image: Image.Image,
    frames_out: Path,
    palette: Dict[str, tuple[int, int, int]],
    mask_alpha: float,
) -> None:
    w, h = raw_image.size
    result = FrameResult(
        frame_name=str(frame["frame"]),
        width=w,
        height=h,
        detections=_detections_from_frame(frame),
        surface_geometry=_geometry_from_frame(frame),
    )
    save_annotated_frame(result, raw_image, frames_out, palette, annotation_mask_alpha=mask_alpha)


def process_survey(json_path: Path, raw_frames: Path, annotated_frames: Path) -> Tuple[int, int]:
    payload = json.loads(json_path.read_text())
    cfg = SAM3Config()
    palette = FilterNode(cfg.filter).extended_palette(cfg.class_palette)
    changed_names: List[str] = []
    dropped_total = 0
    for frame in payload.get("frames") or []:
        n = filter_frame_json(frame)
        if n:
            dropped_total += n
            changed_names.append(str(frame["frame"]))

    meta = payload.setdefault("metadata", {})
    meta["removed_hoardings_inside_building"] = dropped_total
    meta["hoarding_inside_building_rule"] = (
        f"Dropped hoardings with >{HOARDING_INSIDE_THRESHOLD:.0%} bbox area "
        "inside building or commercial building"
    )

    json_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False))

    annotated_frames.mkdir(parents=True, exist_ok=True)
    by_name = {fr["frame"]: fr for fr in payload.get("frames") or []}
    for name in changed_names:
        src = raw_frames / name
        if not src.is_file():
            raise FileNotFoundError(f"Raw frame missing: {src}")
        with Image.open(src) as im:
            reannotate_frame(by_name[name], im.convert("RGB"), annotated_frames, palette, cfg.annotation_mask_alpha)

    return dropped_total, len(changed_names)


def main() -> None:
    p = argparse.ArgumentParser(description="Drop facade hoardings from processed JSON and reannotate.")
    p.add_argument("--json", required=True)
    p.add_argument("--raw-frames", required=True)
    p.add_argument("--annotated-frames", required=True)
    args = p.parse_args()
    dropped, n_frames = process_survey(Path(args.json), Path(args.raw_frames), Path(args.annotated_frames))
    print(f"Dropped {dropped} hoarding(s) on {n_frames} frame(s)")
    print(f"Updated JSON: {args.json}")
    print(f"Reannotated: {args.annotated_frames}")


if __name__ == "__main__":
    main()
