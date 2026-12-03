"""
Annotation Parser Module — Struct2 native with sharded on-disk cache.
"""

from __future__ import annotations

import copy
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .geometry_remap import (
    equirect_line_to_perspective,
    perspective_line_to_equirect,
)
from .sharding import (
    DEFAULT_GEOMETRY,
    assemble,
    frame_to_struct2,
    infer_category,
    read_frame_cache,
    regroup_annotations,
    shard,
    write_frame_cache,
)

GEOMETRY_DEFAULTS = {
    False: 4.0,   # Normal
    True: 2.5,    # Encroachment
}

LABEL_ALIASES = {
    "cement patch": "cemented patch on road",
}


def resolve_label(label: str) -> str:
    """Map display aliases to canonical Struct2 label names."""
    key = (label or "").strip().lower()
    if not key:
        return label
    return LABEL_ALIASES.get(key, label.strip())


class AnnotationParser:
    """Thread-safe Struct2 annotation parser backed by sharded cache files."""

    def __init__(self) -> None:
        self._cache_dir: Optional[Path] = None
        self._meta: Dict[str, Any] = {}
        self._frame_filenames: List[str] = []
        self._filename_to_pos: Dict[str, int] = {}
        self._lock = threading.RLock()
        self._loaded = False
        self._source_path: Optional[Path] = None
        self._frames_dir: Optional[str] = None

    def set_frames_dir(self, frames_dir: Optional[str]) -> None:
        with self._lock:
            self._frames_dir = frames_dir

    def _frame_image_path(self, position: int) -> Optional[str]:
        if not self._frames_dir:
            return None
        return self.find_frame_image(position, self._frames_dir)

    def _enrich_geometry(self, geometry: Dict[str, Any], position: int) -> Dict[str, Any]:
        """Add equirect display line derived from stored perspective line_xyxy."""
        out = {
            "line_xyxy": geometry.get("line_xyxy"),
            "width_m": geometry.get("width_m"),
            "encroachment": bool(geometry.get("encroachment", False)),
        }
        persp = geometry.get("line_xyxy")
        if persp and len(persp) >= 4:
            eq_line = perspective_line_to_equirect(
                persp, self._frame_image_path(position)
            )
            if eq_line is not None:
                out["line_equirect_xyxy"] = eq_line
        return out

    def _store_line_from_equirect(
        self, geometry: Dict[str, Any], equirect_line: List[float], position: int
    ) -> None:
        """Convert a canvas/equirect line to perspective coords for JSON export."""
        img_path = self._frame_image_path(position)
        persp = equirect_line_to_perspective(equirect_line, img_path)
        geometry["line_xyxy"] = persp if persp is not None else equirect_line

    def load(self, json_path: str, output_dir: Optional[str] = None) -> None:
        """Load Struct2 JSON, shard into cache (wipes existing cache)."""
        path = Path(json_path)
        if not path.exists():
            raise FileNotFoundError(f"Annotation file not found: {json_path}")

        base = Path(output_dir) if output_dir else path.parent
        cache_dir = base / path.stem / ".cache"

        with self._lock:
            shard(str(path), str(cache_dir))
            self._cache_dir = cache_dir
            self._source_path = path
            self._load_meta_and_index()
            self._normalize_encroachment_on_load()
            self._loaded = True

    def _normalize_encroachment_on_load(self) -> None:
        """Force encroachment=false on every frame when loading a dataset."""
        import json

        if self._cache_dir is None:
            return
        frames_dir = self._cache_dir / "frames"
        if not frames_dir.exists():
            return
        for frame_file in sorted(frames_dir.glob("frame_*.json")):
            with open(frame_file, "r", encoding="utf-8") as fh:
                frame_data = json.load(fh)
            geometry = frame_data.get("geometry") or dict(DEFAULT_GEOMETRY)
            if bool(geometry.get("encroachment", False)):
                geometry["encroachment"] = False
                frame_data["geometry"] = geometry
                with open(frame_file, "w", encoding="utf-8") as fh:
                    json.dump(frame_data, fh, indent=2)

    def _load_meta_and_index(self) -> None:
        import json

        meta_path = self._cache_dir / "meta.json"
        with open(meta_path, "r", encoding="utf-8") as fh:
            self._meta = json.load(fh)

        self._frame_filenames = []
        self._filename_to_pos = {}
        frames_dir = self._cache_dir / "frames"
        for pos, frame_file in enumerate(sorted(frames_dir.glob("frame_*.json"))):
            with open(frame_file, "r", encoding="utf-8") as fh:
                frame_data = json.load(fh)
            fname = frame_data.get("frame", f"frame_{pos:06d}.jpg")
            self._frame_filenames.append(fname)
            self._filename_to_pos[fname] = pos

    @property
    def cache_dir(self) -> Optional[str]:
        return str(self._cache_dir) if self._cache_dir else None

    # ------------------------------------------------------------------
    # Read helpers
    # ------------------------------------------------------------------

    def frame_count(self) -> int:
        with self._lock:
            return self._meta.get("num_frames", len(self._frame_filenames))

    def frame_indices(self) -> List[int]:
        """Return list positions 0 .. num_frames-1."""
        with self._lock:
            return list(range(self.frame_count()))

    def frame_filename_at(self, position: int) -> Optional[str]:
        with self._lock:
            if 0 <= position < len(self._frame_filenames):
                return self._frame_filenames[position]
            return None

    def _read_frame(self, position: int) -> Optional[Dict[str, Any]]:
        if self._cache_dir is None:
            return None
        return read_frame_cache(str(self._cache_dir), position)

    def _write_frame(self, position: int, frame_data: Dict[str, Any]) -> None:
        if self._cache_dir is None:
            return
        write_frame_cache(str(self._cache_dir), position, frame_data)

    def _to_render_items(self, annotations: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Flat list for canvas rendering, with display id per label group."""
        label_counters: Dict[str, int] = {}
        items: List[Dict[str, Any]] = []
        for ann in annotations:
            label = ann["label"]
            label_counters[label] = label_counters.get(label, 0) + 1
            item = copy.deepcopy(ann)
            item["_display_id"] = label_counters[label]
            items.append(item)
        return items

    def get_frame_data(self, position: int) -> Optional[Dict[str, Any]]:
        """Return Struct2-shaped frame data derived from internal flat model."""
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return None

            annotations = cache_frame.get("annotations") or []
            geometry = cache_frame.get("geometry") or dict(DEFAULT_GEOMETRY)
            struct2_frame = frame_to_struct2(
                cache_frame.get("frame", f"frame_{position:06d}.jpg"),
                annotations,
                geometry,
            )
            struct2_frame["render_items"] = self._to_render_items(annotations)
            struct2_frame["geometry"] = self._enrich_geometry(geometry, position)
            return struct2_frame

    def get_detections(self, position: int) -> List[Dict[str, Any]]:
        """Return flat render_items for a frame."""
        frame = self.get_frame_data(position)
        if frame is None:
            return []
        return copy.deepcopy(frame.get("render_items") or [])

    def get_geometry(self, position: int) -> Dict[str, Any]:
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return dict(DEFAULT_GEOMETRY)
            geom = cache_frame.get("geometry") or dict(DEFAULT_GEOMETRY)
            return self._enrich_geometry(geom, position)

    def get_all_concepts(self) -> List[str]:
        with self._lock:
            concepts: List[str] = []
            seen: set[str] = set()
            class_config = (self._meta.get("metadata") or {}).get("class_configuration") or {}
            for label in class_config:
                if label not in seen:
                    concepts.append(label)
                    seen.add(label)

            frames_dir = self._cache_dir / "frames" if self._cache_dir else None
            if frames_dir and frames_dir.exists():
                for frame_file in sorted(frames_dir.glob("frame_*.json")):
                    with open(frame_file, "r", encoding="utf-8") as fh:
                        import json

                        cache_frame = json.load(fh)
                    for ann in cache_frame.get("annotations") or []:
                        label = ann.get("label")
                        if label and label not in seen:
                            concepts.append(label)
                            seen.add(label)
            return concepts

    def get_video_info(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "folder": self._meta.get("folder", ""),
                "num_frames": self._meta.get("num_frames", 0),
            }

    def get_class_configuration(self) -> Dict[str, float]:
        with self._lock:
            return dict(
                (self._meta.get("metadata") or {}).get("class_configuration") or {}
            )

    # ------------------------------------------------------------------
    # Edit operations — each touches only one frame cache file
    # ------------------------------------------------------------------

    def _find_annotation(
        self, annotations: List[Dict[str, Any]], local_id: str
    ) -> Optional[int]:
        for i, ann in enumerate(annotations):
            if ann.get("_local_id") == local_id:
                return i
        return None

    def update_detection(
        self, position: int, det_local_id: str, updates: Dict[str, Any]
    ) -> bool:
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return False

            annotations: List[Dict[str, Any]] = cache_frame.get("annotations") or []
            idx = self._find_annotation(annotations, det_local_id)
            if idx is None:
                return False

            ann = annotations[idx]
            new_label = updates.get("label")
            old_label = ann["label"]

            if new_label is not None and new_label != old_label:
                box = updates.get("box_xyxy", ann["box_xyxy"])
                score = updates.get("score", ann["score"])
                category = infer_category(new_label)
                new_ann = {
                    "_local_id": f"{category}:{new_label}:{uuid.uuid4().hex[:6]}",
                    "category": category,
                    "label": new_label,
                    "score": score,
                    "box_xyxy": box,
                    "_is_new": ann.get("_is_new", False),
                }
                annotations.pop(idx)
                annotations.append(new_ann)
            else:
                SAFE_FIELDS = {"label", "box_xyxy", "score"}
                for key, value in updates.items():
                    if key in SAFE_FIELDS:
                        ann[key] = value

            cache_frame["annotations"] = annotations
            self._write_frame(position, cache_frame)
            return True

    def delete_detection(self, position: int, det_local_id: str) -> bool:
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return False

            annotations: List[Dict[str, Any]] = cache_frame.get("annotations") or []
            before = len(annotations)
            annotations = [a for a in annotations if a.get("_local_id") != det_local_id]
            if len(annotations) == before:
                return False

            cache_frame["annotations"] = annotations
            self._write_frame(position, cache_frame)
            return True

    def bulk_delete_by_label(
        self, label: str, from_frame: int, to_frame: int
    ) -> Dict[str, Any]:
        """Delete all annotations matching label across an inclusive frame range."""
        label = resolve_label(label)
        with self._lock:
            total = self._meta.get("num_frames", len(self._frame_filenames))
            if total <= 0:
                return {
                    "deleted_count": 0,
                    "frames_affected": 0,
                    "from_frame": 0,
                    "to_frame": -1,
                    "snapshots": {},
                }

            start = max(0, min(from_frame, to_frame))
            end = min(total - 1, max(from_frame, to_frame))
            if start > end:
                return {
                    "deleted_count": 0,
                    "frames_affected": 0,
                    "from_frame": start,
                    "to_frame": end,
                    "snapshots": {},
                }

            deleted_count = 0
            frames_affected = 0
            snapshots: Dict[str, Dict[str, Any]] = {}
            for position in range(start, end + 1):
                cache_frame = self._read_frame(position)
                if cache_frame is None:
                    continue

                annotations: List[Dict[str, Any]] = cache_frame.get("annotations") or []
                before = len(annotations)
                filtered = [a for a in annotations if a.get("label") != label]
                removed = before - len(filtered)
                if removed <= 0:
                    continue

                snapshots[str(position)] = self._cache_frame_to_restore_payload(
                    cache_frame, position
                )
                cache_frame["annotations"] = filtered
                self._write_frame(position, cache_frame)
                deleted_count += removed
                frames_affected += 1

            return {
                "deleted_count": deleted_count,
                "frames_affected": frames_affected,
                "from_frame": start,
                "to_frame": end,
                "snapshots": snapshots,
            }

    def _cache_frame_to_restore_payload(
        self, cache_frame: Dict[str, Any], position: int
    ) -> Dict[str, Any]:
        annotations = copy.deepcopy(cache_frame.get("annotations") or [])
        geometry = copy.deepcopy(cache_frame.get("geometry") or dict(DEFAULT_GEOMETRY))
        render_items = self._to_render_items(annotations)
        enriched_geom = self._enrich_geometry(geometry, position)
        return {
            "render_items": render_items,
            "geometry": enriched_geom,
        }

    def bulk_restore_frames(self, frames: Dict[str, Dict[str, Any]]) -> int:
        """Restore multiple frames from bulk-delete undo snapshots."""
        restored = 0
        with self._lock:
            for pos_str, payload in frames.items():
                position = int(pos_str)
                render_items = payload.get("render_items") or []
                geometry = payload.get("geometry")
                if self.restore_frame_state(position, render_items, geometry):
                    restored += 1
        return restored

    def add_detection(
        self,
        position: int,
        label: str,
        box_xyxy: List[float],
        score: float = 1.0,
    ) -> Optional[str]:
        label = resolve_label(label)
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return None

            category = infer_category(label)
            local_id = f"{category}:{label}:{uuid.uuid4().hex[:6]}"
            ann = {
                "_local_id": local_id,
                "category": category,
                "label": label,
                "score": round(score, 4),
                "box_xyxy": [float(v) for v in box_xyxy],
                "_is_new": True,
            }
            annotations: List[Dict[str, Any]] = cache_frame.get("annotations") or []
            annotations.append(ann)
            cache_frame["annotations"] = annotations
            self._write_frame(position, cache_frame)
            return local_id

    def replace_all_detections(
        self, position: int, detections: List[Dict[str, Any]]
    ) -> bool:
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return False
            cache_frame["annotations"] = copy.deepcopy(detections)
            self._write_frame(position, cache_frame)
            return True

    def update_geometry(self, position: int, updates: Dict[str, Any]) -> bool:
        """
        Patch road.geometry for a frame.
        Applies default width_m when encroachment toggles unless user edited width.
        """
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return False

            geometry: Dict[str, Any] = cache_frame.get("geometry") or dict(DEFAULT_GEOMETRY)
            prev_encroachment = bool(geometry.get("encroachment", False))

            if "line_xyxy" in updates:
                # Frontend sends equirect canvas coordinates
                self._store_line_from_equirect(geometry, updates["line_xyxy"], position)

            if "width_m" in updates:
                geometry["width_m"] = updates["width_m"]
                geometry["_width_m_user_edited"] = True

            if "encroachment" in updates:
                new_enc = bool(updates["encroachment"])
                geometry["encroachment"] = new_enc
                if new_enc != prev_encroachment and not geometry.get("_width_m_user_edited"):
                    geometry["width_m"] = GEOMETRY_DEFAULTS[new_enc]

            if "line_xyxy" in updates and "encroachment" not in updates:
                if geometry.get("line_xyxy") is not None and geometry.get("width_m") is None:
                    if not geometry.get("_width_m_user_edited"):
                        geometry["width_m"] = GEOMETRY_DEFAULTS[
                            bool(geometry.get("encroachment", False))
                        ]

            cache_frame["geometry"] = geometry
            self._write_frame(position, cache_frame)
            return True

    def draw_geometry_line(
        self,
        position: int,
        line_xyxy: List[float],
        encroachment: bool = False,
    ) -> bool:
        """Set geometry from a newly drawn line with type defaults."""
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return False
            cache_frame["geometry"] = {
                "line_xyxy": None,
                "width_m": GEOMETRY_DEFAULTS[encroachment],
                "encroachment": encroachment,
                "_width_m_user_edited": False,
            }
            self._store_line_from_equirect(
                cache_frame["geometry"], line_xyxy, position
            )
            self._write_frame(position, cache_frame)
            return True

    def clear_geometry(self, position: int) -> bool:
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return False
            cache_frame["geometry"] = dict(DEFAULT_GEOMETRY)
            self._write_frame(position, cache_frame)
            return True

    def restore_frame_state(
        self,
        position: int,
        render_items: List[Dict[str, Any]],
        geometry: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Replace detections and geometry for undo/redo."""
        with self._lock:
            cache_frame = self._read_frame(position)
            if cache_frame is None:
                return False

            keep_keys = {
                "_local_id",
                "category",
                "label",
                "score",
                "box_xyxy",
                "_is_new",
            }
            annotations: List[Dict[str, Any]] = []
            for item in render_items:
                ann = {k: copy.deepcopy(item[k]) for k in keep_keys if k in item}
                if ann:
                    annotations.append(ann)

            cache_frame["annotations"] = annotations

            geom = dict(DEFAULT_GEOMETRY)
            if geometry:
                line = geometry.get("line_equirect_xyxy") or geometry.get("line_xyxy")
                if line and len(line) >= 4:
                    geom = {
                        "line_xyxy": None,
                        "width_m": geometry.get("width_m"),
                        "encroachment": bool(geometry.get("encroachment", False)),
                        "_width_m_user_edited": bool(
                            geometry.get("_width_m_user_edited", False)
                        ),
                    }
                    self._store_line_from_equirect(geom, line, position)
                else:
                    geom["width_m"] = geometry.get("width_m")
                    geom["encroachment"] = bool(geometry.get("encroachment", False))
                    geom["_width_m_user_edited"] = bool(
                        geometry.get("_width_m_user_edited", False)
                    )

            cache_frame["geometry"] = geom
            self._write_frame(position, cache_frame)
            return True

    # ------------------------------------------------------------------
    # Serialization / export
    # ------------------------------------------------------------------

    def build_export_json(self) -> Dict[str, Any]:
        with self._lock:
            if self._cache_dir is None:
                return {}
            return assemble(str(self._cache_dir))

    def write_json(self, output_path: str) -> None:
        export = self.build_export_json()
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        import json

        with open(out, "w", encoding="utf-8") as fh:
            json.dump(export, fh, indent=2, ensure_ascii=False)

        # Post-write verification (re-read and parse)
        try:
            with open(out, "r", encoding="utf-8") as fh:
                verified = json.load(fh)
            num_frames = len(verified.get("frames", []))
            size = out.stat().st_size
            import logging
            logging.getLogger(__name__).info(
                f"[VERIFY] Verified output JSON at {out} ({size} bytes, {num_frames} frames)"
            )
        except Exception as exc:
            raise IOError(f"Post-write verification failed for {out}: {exc}") from exc

    # ------------------------------------------------------------------
    # Frame image filename helpers
    # ------------------------------------------------------------------

    @staticmethod
    def frame_number_from_filename(filename: str) -> Optional[int]:
        match = re.search(r"(\d+)", Path(filename).stem)
        return int(match.group(1)) if match else None

    @staticmethod
    def frame_filename(frame_number: int, extension: str = ".jpg") -> str:
        return f"frame_{frame_number:06d}{extension}"

    def find_frame_image(self, position: int, frames_dir: str) -> Optional[str]:
        """Locate image file for a frame by list position."""
        with self._lock:
            fname = self.frame_filename_at(position)
            if not fname:
                return None

            base = Path(frames_dir)
            direct = base / fname
            if direct.exists():
                return str(direct)

            frame_num = self.frame_number_from_filename(fname)
            if frame_num is not None:
                candidates = [
                    f"frame_{frame_num:06d}.webp",
                    f"frame_{frame_num:06d}.jpg",
                    f"frame_{frame_num:06d}.png",
                    f"frame_{frame_num:04d}.webp",
                    f"frame_{frame_num:04d}.jpg",
                    f"{frame_num:06d}.webp",
                    f"{frame_num:06d}.jpg",
                    f"{frame_num}.webp",
                    f"{frame_num}.jpg",
                ]
                for name in candidates:
                    p = base / name
                    if p.exists():
                        return str(p)

            try:
                if frame_num is not None:
                    for p in base.iterdir():
                        stem = p.stem.lstrip("0") or "0"
                        try:
                            if int(stem) == frame_num:
                                return str(p)
                        except ValueError:
                            pass
            except OSError:
                pass
            return None

    def ensure_local_ids(self) -> None:
        """No-op — local ids assigned at shard/create time."""
