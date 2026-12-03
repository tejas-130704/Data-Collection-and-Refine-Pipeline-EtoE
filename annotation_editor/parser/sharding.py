"""
Struct2 sharding layer — split a monolithic JSON into per-frame cache files
and reassemble on export.
"""

from __future__ import annotations

import json
import shutil
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROAD_SURFACE_LABELS = frozenset({"road", "unpaved_road"})
ROAD_OBJECT_LABELS = frozenset({"pothole", "manhole", "cracks"})

DEFAULT_GEOMETRY: Dict[str, Any] = {
    "line_xyxy": None,
    "width_m": None,
    "encroachment": False,
    "_width_m_user_edited": False,
}


def infer_category(label: str) -> str:
    if label in ROAD_SURFACE_LABELS:
        return "road_surface"
    if label in ROAD_OBJECT_LABELS:
        return "road_object"
    return "surrounding"


def _new_local_id(category: str, label: str) -> str:
    return f"{category}:{label}:{uuid.uuid4().hex[:6]}"


def flatten_frame_detections(frame: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Convert one Struct2 frame into the internal flat annotation list + geometry."""
    annotations: List[Dict[str, Any]] = []
    detections = frame.get("detections") or {}
    if not isinstance(detections, dict):
        detections = {}

    for group in detections.get("surrounding") or []:
        label = group.get("label", "")
        for inst in group.get("instances") or []:
            annotations.append(
                {
                    "_local_id": _new_local_id("surrounding", label),
                    "category": "surrounding",
                    "label": label,
                    "score": inst.get("score", 0.0),
                    "box_xyxy": list(inst.get("box_xyxy") or []),
                    "_is_new": False,
                }
            )

    road = detections.get("road") or {}
    if not isinstance(road, dict):
        road = {}

    for group in road.get("objects") or []:
        label = group.get("label", "")
        for inst in group.get("instances") or []:
            annotations.append(
                {
                    "_local_id": _new_local_id("road_object", label),
                    "category": "road_object",
                    "label": label,
                    "score": inst.get("score", 0.0),
                    "box_xyxy": list(inst.get("box_xyxy") or []),
                    "_is_new": False,
                }
            )

    for surf in road.get("surface") or []:
        label = surf.get("label", "")
        annotations.append(
            {
                "_local_id": _new_local_id("road_surface", label),
                "category": "road_surface",
                "label": label,
                "score": surf.get("score", 0.0),
                "box_xyxy": list(surf.get("box_xyxy") or []),
                "_is_new": False,
            }
        )

    raw_geom = road.get("geometry") or {}
    geometry = {
        "line_xyxy": raw_geom.get("line_xyxy"),
        "width_m": raw_geom.get("width_m"),
        "encroachment": bool(raw_geom.get("encroachment", False)),
        "_width_m_user_edited": False,
    }
    return annotations, geometry


def with_ids(instances: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Assign contiguous 1-indexed ids at serialization time."""
    return [
        {"id": i + 1, "score": inst["score"], "box_xyxy": inst["box_xyxy"]}
        for i, inst in enumerate(instances)
    ]


def regroup_annotations(
    annotations: List[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, int]]:
    """
    Regroup flat internal annotations into Struct2 grouped sections.
    Returns (surrounding, road_objects, road_surface, class_count).
    """
    surrounding_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    road_object_groups: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    road_surface: List[Dict[str, Any]] = []
    class_count: Dict[str, int] = defaultdict(int)

    for ann in annotations:
        label = ann["label"]
        inst = {"score": ann["score"], "box_xyxy": ann["box_xyxy"]}
        category = ann.get("category") or infer_category(label)

        if category == "road_surface":
            road_surface.append(
                {"label": label, "score": ann["score"], "box_xyxy": ann["box_xyxy"]}
            )
            class_count[label] += 1
        elif category == "road_object":
            road_object_groups[label].append(inst)
            class_count[label] += 1
        else:
            surrounding_groups[label].append(inst)
            class_count[label] += 1

    surrounding = [
        {"label": label, "count": len(insts), "instances": with_ids(insts)}
        for label, insts in sorted(surrounding_groups.items())
    ]
    road_objects = [
        {"label": label, "count": len(insts), "instances": with_ids(insts)}
        for label, insts in sorted(road_object_groups.items())
    ]
    road_surface_sorted = sorted(road_surface, key=lambda s: s["label"])

    return surrounding, road_objects, road_surface_sorted, dict(class_count)


def frame_to_struct2(frame_name: str, annotations: List[Dict[str, Any]], geometry: Dict[str, Any]) -> Dict[str, Any]:
    """Build one Struct2 frame dict from internal flat model."""
    surrounding, road_objects, road_surface, class_count = regroup_annotations(annotations)

    export_geom: Optional[Dict[str, Any]] = None
    line_xyxy = geometry.get("line_xyxy")
    if line_xyxy is not None:
        export_geom = {
            "line_xyxy": line_xyxy,
            "width_m": geometry.get("width_m"),
            "encroachment": bool(geometry.get("encroachment", False)),
        }

    road_section: Dict[str, Any] = {
        "objects": road_objects,
        "surface": road_surface,
    }
    if export_geom is not None:
        road_section["geometry"] = export_geom

    return {
        "frame": frame_name,
        "class_count": class_count,
        "detections": {
            "surrounding": surrounding,
            "road": road_section,
        },
    }


def _frame_cache_path(frames_dir: Path, position: int) -> Path:
    return frames_dir / f"frame_{position:06d}.json"


def shard(source_json_path: str, cache_dir: str) -> str:
    """
    Split a Struct2 JSON file into meta.json + per-frame cache files.
    Wipes cache_dir first if it exists.
    Returns the cache directory path.
    """
    source = Path(source_json_path)
    cache = Path(cache_dir)
    if cache.exists():
        shutil.rmtree(cache)
    frames_dir = cache / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    with open(source, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    meta = {
        "folder": data.get("folder", ""),
        "num_frames": data.get("num_frames", len(data.get("frames") or [])),
        "metadata": data.get("metadata") or {},
    }
    with open(cache / "meta.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2, ensure_ascii=False)

    for pos, frame in enumerate(data.get("frames") or []):
        annotations, geometry = flatten_frame_detections(frame)
        cache_frame = {
            "frame": frame.get("frame", f"frame_{pos:06d}.jpg"),
            "annotations": annotations,
            "geometry": geometry,
        }
        with open(_frame_cache_path(frames_dir, pos), "w", encoding="utf-8") as fh:
            json.dump(cache_frame, fh, indent=2, ensure_ascii=False)

    return str(cache)


def assemble(cache_dir: str) -> Dict[str, Any]:
    """Reassemble a full Struct2 dict from sharded cache files."""
    cache = Path(cache_dir)
    with open(cache / "meta.json", "r", encoding="utf-8") as fh:
        meta = json.load(fh)

    frames_dir = cache / "frames"
    frame_files = sorted(frames_dir.glob("frame_*.json"))
    frames: List[Dict[str, Any]] = []

    for frame_file in frame_files:
        with open(frame_file, "r", encoding="utf-8") as fh:
            cache_frame = json.load(fh)
        frames.append(
            frame_to_struct2(
                cache_frame.get("frame", frame_file.stem + ".jpg"),
                cache_frame.get("annotations") or [],
                cache_frame.get("geometry") or dict(DEFAULT_GEOMETRY),
            )
        )

    return {
        "folder": meta.get("folder", ""),
        "num_frames": meta.get("num_frames", len(frames)),
        "metadata": meta.get("metadata") or {},
        "frames": frames,
    }


def read_frame_cache(cache_dir: str, position: int) -> Optional[Dict[str, Any]]:
    path = _frame_cache_path(Path(cache_dir) / "frames", position)
    if not path.exists():
        return None
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def write_frame_cache(cache_dir: str, position: int, frame_data: Dict[str, Any]) -> None:
    path = _frame_cache_path(Path(cache_dir) / "frames", position)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(frame_data, fh, indent=2, ensure_ascii=False)
