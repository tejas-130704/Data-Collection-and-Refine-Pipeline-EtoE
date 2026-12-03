"""Folder-of-frames input; single folder JSON + annotated frames output.

Output layout::

    <output_root>/                       # default: data/processed/
      <raw_frames_folder_name>/
        frames/                          # annotated JPGs
        <raw_frames_folder_name>.json    # one JSON for the whole folder

Input layout (default parent ``data/survyed``)::

    data/survyed/
      VID_20260806_124118_00_003/       # one job — raw frames inside
      VID_.../

JSON (MVP) per survey — ``folder`` is the raw frames folder name (basename of ``data/survyed/<name>/``)::

    {
      "folder": "VID_20260806_124118_00_003",
      "num_frames": N,
      "metadata": {
        "class_configuration": {
          "building": 0.56,
          "tree": 0.6
        }
      },
      "frames": [
        {
          "frame": "frame_000000.jpg",
          "class_count": {"building": 2, "pothole": 1, ...},
          "detections": {
            "surrounding": [
              {
                "label": "building",
                "count": 2,
                "instances": [
                  {"id": 1, "score": 0.87, "box_xyxy": [x1,y1,x2,y2]}
                ]
              }
            ],
            "road": {
              "objects": [
                {
                  "label": "pothole",
                  "count": 2,
                  "instances": [
                    {"id": 1, "score": 0.87, "box_xyxy": [x1,y1,x2,y2]}
                  ]
                }
              ],
              "surface": [
                {
                  "label": "road",
                  "score": 0.91,
                  "box_xyxy": [x1,y1,x2,y2]
                },
                {
                  "label": "unpaved_road",
                  "score": 0.88,
                  "box_xyxy": [x1,y1,x2,y2]
                }
              ],
              "geometry": {
                "line_xyxy": [x1,y1,x2,y2],
                "width_m": 21.72,
                "encroachment": false
              }
            }
          }
        }
      ]
    }

``geometry`` (road width scan at front-perspective row Y) is separate from surface detections.
Set to ``null`` when geometry is unavailable for that frame.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple

from PIL import Image

from .annotate import annotate_frame
from .config import ROAD_OBJECT_CLASSES, ROAD_RELATED_CLASSES, ROAD_SURFACE_CLASSES, ClassSpec
from .engine import Detection, FrameResult
from .road_geometry import SurfaceGeometry


def list_frame_paths(frames_dir: str, extensions: Tuple[str, ...]) -> List[Path]:
    """Sorted frame paths (deterministic order for tracking / ROS2)."""
    return sorted(
        p for p in Path(frames_dir).iterdir()
        if p.suffix.lower() in extensions
    )


def load_frame(path: Path) -> Image.Image:
    with Image.open(path) as im:
        return im.convert("RGB")


def iter_frames(frames_dir: str, extensions: Tuple[str, ...]) -> Iterator[Tuple[str, Image.Image]]:
    """Yield (frame_name, PIL.Image) sorted by filename so frame order is
    deterministic (important if you later feed this into tracking/ROS2)."""
    for p in list_frame_paths(frames_dir, extensions):
        yield p.name, load_frame(p)


def raw_folder_name(frames_dir: str) -> str:
    """Survey job id used for JSON ``folder`` and output paths.

    If images live in ``<VID_...>/frames/``, the job name is the parent ``VID_...``
    folder, not ``frames``.
    """
    path = Path(frames_dir).resolve()
    name = path.name
    if name == "frames" and path.parent.name:
        name = path.parent.name
    if not name or name in (".", "/"):
        raise ValueError(f"Cannot derive folder name from frames_dir={frames_dir!r}")
    return name


def folder_has_frames(frames_dir: str, extensions: Tuple[str, ...]) -> bool:
    """True when ``frames_dir`` contains at least one image file."""
    return bool(list_frame_paths(frames_dir, extensions))


def list_survey_job_dirs(
    input_path: str,
    extensions: Tuple[str, ...],
) -> List[Path]:
    """Resolve one or many raw-frame job folders under ``input_path``.

    - If ``input_path`` itself contains frames → return that folder only.
    - Else treat as parent (e.g. ``data/survyed``) → return sorted subdirs
      that each contain at least one frame.
    """
    root = Path(input_path).resolve()
    if not root.is_dir():
        raise NotADirectoryError(f"Input path is not a directory: {root}")

    direct = _frames_dir_if_present(root, extensions)
    if direct is not None:
        return [direct]

    jobs = []
    for p in sorted(root.iterdir()):
        if not p.is_dir():
            continue
        found = _frames_dir_if_present(p, extensions)
        if found is not None:
            jobs.append(found)
    if not jobs:
        raise FileNotFoundError(
            f"No frame folders found at {root} "
            f"(expected images here, in a frames/ subfolder, or in immediate subfolders)"
        )
    return jobs


def _frames_dir_if_present(path: Path, extensions: Tuple[str, ...]) -> Optional[Path]:
    """Return the directory that actually contains images, if any."""
    if folder_has_frames(str(path), extensions):
        return path
    nested = path / "frames"
    if nested.is_dir() and folder_has_frames(str(nested), extensions):
        return nested
    return None


def resolve_job_output(frames_dir: str, output_root: str) -> Tuple[str, Path, Path, Path]:
    """Return (folder_name, job_dir, annotated_frames_dir, json_path).

    Layout::
        <output_root>/<folder_name>/frames/
        <output_root>/<folder_name>/<folder_name>.json
    """
    name = raw_folder_name(frames_dir)
    job_dir = Path(output_root) / name
    frames_out = job_dir / "frames"
    json_path = job_dir / f"{name}.json"
    return name, job_dir, frames_out, json_path


def _round_box(box: Sequence[float]) -> List[float]:
    return [round(float(v), 2) for v in box]


def _annotatable(dets: Iterable[Detection]) -> List[Detection]:
    return [d for d in dets if not d.for_filter_only]


def _class_count(dets: Sequence[Detection]) -> Dict[str, int]:
    counts = Counter(d.label for d in dets)
    # Stable key order for readable diffs / JSON
    return {k: counts[k] for k in sorted(counts)}


def _grouped_instances_payload(dets: Sequence[Detection]) -> List[Dict[str, Any]]:
    """Group detections by label with id/score/box_xyxy instances."""
    by_label: Dict[str, List[Detection]] = defaultdict(list)
    for d in dets:
        by_label[d.label].append(d)

    out: List[Dict[str, Any]] = []
    for label in sorted(by_label):
        instances = [
            {
                "id": i,
                "score": round(float(d.score), 4),
                "box_xyxy": _round_box(d.box_xyxy),
            }
            for i, d in enumerate(by_label[label], start=1)
        ]
        out.append({
            "label": label,
            "count": len(instances),
            "instances": instances,
        })
    return out


def _surrounding_payload(dets: Sequence[Detection]) -> List[Dict[str, Any]]:
    return _grouped_instances_payload(dets)


def _road_objects_payload(dets: Sequence[Detection]) -> List[Dict[str, Any]]:
    """Group multi-instance defects (pothole / manhole / cracks) under one label."""
    return _grouped_instances_payload(dets)


def _road_surface_payload(dets: Sequence[Detection]) -> List[Dict[str, Any]]:
    """Surface class detections only (label, score, box_xyxy)."""
    return [
        {
            "label": d.label,
            "score": round(float(d.score), 4),
            "box_xyxy": _round_box(d.box_xyxy),
        }
        for d in dets
    ]


def _road_geometry_payload(
    surface_geometry: Mapping[str, SurfaceGeometry],
) -> Optional[Dict[str, Any]]:
    """Combined road width / encroachment scan for this frame."""
    combined = surface_geometry.get("road")
    if combined is None:
        return None
    line = combined.line_xyxy()
    if line is None:
        return None
    return {
        "line_xyxy": _round_box(line),
        "width_m": round(float(combined.width_m), 4),
        "encroachment": bool(combined.encroachment),
    }


def frame_record(
    result: FrameResult,
    *,
    road_related_classes: Optional[Sequence[str]] = None,
    road_surface_classes: Optional[Sequence[str]] = None,
    road_object_classes: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Serialize one frame into the production MVP folder JSON frame entry."""
    road_set: Set[str] = set(road_related_classes or ROAD_RELATED_CLASSES)
    surface_set: Set[str] = set(road_surface_classes or ROAD_SURFACE_CLASSES)
    object_set: Set[str] = set(road_object_classes or ROAD_OBJECT_CLASSES)
    # Anything road-related not listed as surface is treated as an object.
    object_set |= (road_set - surface_set)

    dets = _annotatable(result.detections)
    surrounding = [d for d in dets if d.label not in road_set]
    road_objects = [d for d in dets if d.label in object_set]
    road_surface = [d for d in dets if d.label in surface_set]

    return {
        "frame": result.frame_name,
        "class_count": _class_count(dets),
        "detections": {
            "surrounding": _surrounding_payload(surrounding),
            "road": {
                "objects": _road_objects_payload(road_objects),
                "surface": _road_surface_payload(road_surface),
                "geometry": _road_geometry_payload(result.surface_geometry),
            },
        },
    }


def save_annotated_frame(
    result: FrameResult,
    image: Image.Image,
    frames_out_dir: Path,
    class_palette: Mapping[str, Tuple[int, int, int]],
    *,
    annotation_mask_alpha: float = 0.45,
    jpeg_quality: int = 92,
    box_width: int = 2,
    surrounding_box_width: int = 1,
    font_size: Optional[int] = None,
    surrounding_font_size: Optional[int] = None,
) -> Path:
    """Write one annotated panorama frame to ``frames_out_dir/<stem>.jpg``.

    ``frames_out_dir`` should be ``data/processed/<raw_frames_folder_name>/frames/``.
    Caller may create the directory once before the frame loop.
    """
    stem = Path(result.frame_name).stem
    annotated = annotate_frame(
        image,
        result,
        class_palette,
        mask_alpha=annotation_mask_alpha,
        box_width=box_width,
        surrounding_box_width=surrounding_box_width,
        font_size=font_size,
        surrounding_font_size=surrounding_font_size,
    )
    out_path = frames_out_dir / f"{stem}.jpg"
    annotated.save(out_path, quality=jpeg_quality, optimize=True)
    return out_path


def class_configuration_payload(classes: Mapping[str, ClassSpec]) -> Dict[str, float]:
    """Per-class score thresholds used for this run."""
    return {
        name: round(float(spec.score_threshold), 4)
        for name, spec in sorted(classes.items())
    }


def save_folder_json(
    folder_name: str,
    frame_records: Sequence[Dict[str, Any]],
    json_path: Path,
    *,
    class_configuration: Optional[Mapping[str, float]] = None,
) -> Path:
    """Write a single JSON covering every frame in the processed raw folder.

    ``folder_name`` is the basename of the input frames directory
    (e.g. ``VID_20260806_124118_00_003`` from ``data/survyed/VID_.../``).
    """
    json_path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "folder": folder_name,
        "num_frames": len(frame_records),
        "metadata": {
            "class_configuration": dict(class_configuration or {}),
        },
        "frames": list(frame_records),
    }
    json_path.write_text(json.dumps(record, indent=2, ensure_ascii=False))
    return json_path
