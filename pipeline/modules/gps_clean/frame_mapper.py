#!/usr/bin/env python3
"""
Map GPS points to video frames (time-based).

For each results_json/<name>.json + videos/<name>.mp4:
  - skips the first 2 GPS points for frame mapping (unless is_initial_gps_removed is already true)
  - writes remaining frames to survyed/<name>/frame_000000.jpg, frame_000001.jpg, …
  - overwrites the JSON in results_json (one-time drop of first 2 GPS points via is_initial_gps_removed + heavy fields)

Does not move videos or JSON files. No CSV is written.
========================================================

.venv/bin/python map_gps_to_frames(final).py \
  --video-source videos \
  --json-source results_json \
  --output-dir survyed \
  --output-format frames
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

try:
    import cv2
except ImportError:
    sys.exit(
        "OpenCV is required. Install with:\n"
        "  python3 -m venv .venv && .venv/bin/pip install opencv-python-headless"
    )

STRIP_KEYS = ("gpsTrackRawJson", "imuTrackJson", "imuSummaryJson")
VIDEO_EXTS = (".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v")
SKIP_GPS_POINTS = 2
INITIAL_GPS_REMOVED_KEY = "is_initial_gps_removed"


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json-source", type=Path, default=Path("data/gps_tracks"))
    p.add_argument("--video-source", type=Path, default=Path("data/videos"))
    p.add_argument("--output-dir", type=Path, default=Path("data/survyed"))
    p.add_argument(
        "--skip-video-seconds",
        type=float,
        default=2.5,
        help="Video starts this many seconds before GPS anchor (default: 2.5).",
    )
    p.add_argument(
        "--leading-gps-coordinates",
        type=int,
        default=0,
        help="Leading GPS points (before video) that all map to frame 0.",
    )
    p.add_argument(
        "--source-fps",
        type=float,
        default=None,
        help="Override video FPS if metadata is wrong.",
    )
    p.add_argument(
        "--no-update-json",
        action="store_true",
        help="Do not overwrite the source JSON after mapping.",
    )
    return p.parse_args()


def load_recording(path: Path) -> tuple[Any, dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        if not raw or not isinstance(raw[0], dict):
            raise ValueError(f"Empty or invalid JSON list: {path}")
        return raw, raw[0]
    if isinstance(raw, dict):
        return raw, raw
    raise ValueError(f"JSON root must be object or list: {path}")


def load_gps_points(record: dict[str, Any]) -> list[dict[str, Any]]:
    track = record.get("gpsTrackJson", record.get("gpsTrack"))
    if track is None:
        raise KeyError(f"Missing gpsTrackJson/gpsTrack in record")
    points = json.loads(track) if isinstance(track, str) else track
    if not isinstance(points, list) or not points:
        raise ValueError("GPS track is empty")
    for i, pt in enumerate(points):
        if not all(k in pt for k in ("capturedAtEpochMs", "latitude", "longitude")):
            raise ValueError(f"GPS point {i} missing required fields")
    points.sort(key=lambda p: p["capturedAtEpochMs"])
    return points


def find_video(stem: str, video_dir: Path) -> Path:
    for ext in VIDEO_EXTS:
        path = video_dir / f"{stem}{ext}"
        if path.is_file():
            return path
    raise FileNotFoundError(f"No video for stem {stem!r} in {video_dir}")


def open_video(
    path: Path, fps_override: float | None
) -> tuple[Any, int, float]:
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {path}")
    count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = float(fps_override) if fps_override else float(cap.get(cv2.CAP_PROP_FPS) or 0)
    if count <= 0 or fps <= 0:
        cap.release()
        raise RuntimeError(f"Invalid FPS/frame count for {path} (fps={fps}, n={count})")
    return cap, count, fps


def source_frame_index(
    *,
    gps_index: int,
    gps_ms: float,
    anchor_ms: float,
    skip_video_ms: float,
    frame_interval_ms: float,
    frame_count: int,
    leading_n: int,
) -> int:
    if gps_index < leading_n:
        return 0
    offset_ms = max(0.0, gps_ms - anchor_ms)
    video_ms = offset_ms + skip_video_ms
    idx = int(round(video_ms / frame_interval_ms))
    return max(0, min(idx, frame_count - 1))


def clear_folder(folder: Path) -> None:
    if folder.exists() and folder.is_dir():
        for child in folder.iterdir():
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    folder.mkdir(parents=True, exist_ok=True)


def trim_gps_track(record: dict[str, Any], skip: int) -> None:
    track_key = "gpsTrackJson" if "gpsTrackJson" in record else "gpsTrack"
    track = record.get(track_key)
    if track is None:
        return
    points = json.loads(track) if isinstance(track, str) else track
    if not isinstance(points, list):
        return
    points.sort(key=lambda p: p["capturedAtEpochMs"])
    trimmed = points[skip:]
    if isinstance(track, str):
        record[track_key] = json.dumps(trimmed, separators=(",", ":"))
    else:
        record[track_key] = trimmed


def trim_gps_track_by_timestamps(record: dict[str, Any], skip_timestamps: set[int]) -> None:
    """Remove GPS points whose capturedAtEpochMs is in skip_timestamps."""
    if not skip_timestamps:
        return
    track_key = "gpsTrackJson" if "gpsTrackJson" in record else "gpsTrack"
    track = record.get(track_key)
    if track is None:
        return
    points = json.loads(track) if isinstance(track, str) else track
    if not isinstance(points, list):
        return
    points.sort(key=lambda p: p["capturedAtEpochMs"])
    trimmed = [p for p in points if int(p["capturedAtEpochMs"]) not in skip_timestamps]
    if isinstance(track, str):
        record[track_key] = json.dumps(trimmed, separators=(",", ":"))
    else:
        record[track_key] = trimmed


def mapping_start_index(record: dict[str, Any], skip: int = SKIP_GPS_POINTS) -> int:
    """First GPS list index used for frame mapping."""
    if record.get(INITIAL_GPS_REMOVED_KEY) is True:
        return 0
    return skip


def mapping_anchor_index(
    record: dict[str, Any],
    gps_points: list[dict[str, Any]],
    *,
    leading_n: int = 0,
    skip: int = SKIP_GPS_POINTS,
) -> int:
    """Index of the GPS point that defines video time zero (the sync anchor).

    Uses the first point actually mapped (``start_gps``), not raw point 0.
    ``leading_n`` can only push the anchor later, never earlier than ``start_gps``.
    """
    start_gps = mapping_start_index(record, skip)
    if start_gps >= len(gps_points):
        raise ValueError(
            f"Need at least {start_gps + 1} GPS points for mapping anchor, got {len(gps_points)}"
        )
    if leading_n < 0 or leading_n >= len(gps_points):
        raise ValueError(
            f"leading_n ({leading_n}) out of range for {len(gps_points)} GPS points"
        )
    return max(start_gps, leading_n)


def trim_initial_gps_if_needed(
    record: dict[str, Any],
    skip: int = SKIP_GPS_POINTS,
    *,
    global_skip_timestamps: set[int] | None = None,
) -> bool:
    """Remove initial GPS from JSON once. Returns True if trim was applied."""
    if record.get(INITIAL_GPS_REMOVED_KEY) is True:
        return False
    if global_skip_timestamps is not None:
        trim_gps_track_by_timestamps(record, global_skip_timestamps)
    else:
        trim_gps_track(record, skip)
    record[INITIAL_GPS_REMOVED_KEY] = True
    return True


def apply_json_post_mapping(
    path: Path,
    raw: Any,
    record: dict[str, Any],
    *,
    global_skip_timestamps: set[int] | None = None,
) -> bool:
    """One-time initial GPS trim (via flag), strip heavy keys, overwrite JSON."""
    trimmed = trim_initial_gps_if_needed(
        record, global_skip_timestamps=global_skip_timestamps
    )
    strip_and_overwrite_json(path, raw)
    return trimmed


class MappingQualityError(ValueError):
    """Raised when mapped frames collapse to too few unique video indices."""


def validate_mapping_quality(
    source_indices: list[int],
    frame_count: int,
    *,
    name: str = "",
    fail_last_frame_ratio: float = 0.5,
    warn_last_frame_ratio: float = 0.2,
) -> dict[str, Any]:
    """Check mapping for last-frame collapse. Raises on hard failure."""
    if not source_indices:
        raise MappingQualityError(f"{name}: no frames mapped")

    last_idx = frame_count - 1
    last_hits = sum(1 for i in source_indices if i == last_idx)
    last_ratio = last_hits / len(source_indices)
    unique_indices = len(set(source_indices))
    stats = {
        "name": name,
        "mapped_frames": len(source_indices),
        "unique_video_indices": unique_indices,
        "last_frame_hits": last_hits,
        "last_frame_ratio": last_ratio,
    }

    label = f"{name}: " if name else ""
    if last_ratio >= fail_last_frame_ratio:
        raise MappingQualityError(
            f"{label}{last_hits}/{len(source_indices)} GPS points "
            f"({last_ratio:.0%}) mapped to the last video frame "
            f"(index {last_idx}) — stale GPS anchor or video/GPS mismatch"
        )
    if last_ratio >= warn_last_frame_ratio:
        print(
            f"Warning: {label}{last_hits}/{len(source_indices)} GPS points "
            f"({last_ratio:.0%}) mapped to the last video frame",
            file=sys.stderr,
        )
    return stats


def strip_and_overwrite_json(path: Path, raw: Any) -> None:
    records = raw if isinstance(raw, list) else [raw]
    for rec in records:
        if isinstance(rec, dict):
            for key in STRIP_KEYS:
                rec.pop(key, None)
    path.write_text(
        json.dumps(raw, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


def map_one(
    json_path: Path,
    video_path: Path,
    output_dir: Path,
    *,
    skip_video_seconds: float,
    leading_n: int,
    source_fps: float | None,
    update_json: bool,
    gps_points_override: list[dict[str, Any]] | None = None,
    record_override: dict[str, Any] | None = None,
    output_stem: str | None = None,
    validate: bool = False,
) -> int:
    if gps_points_override is not None:
        gps_points = list(gps_points_override)
        record = dict(record_override or {})
    else:
        raw, record = load_recording(json_path)
        gps_points = load_gps_points(record)

    start_gps = mapping_start_index(record)
    if len(gps_points) <= start_gps:
        raise ValueError(
            f"Need more than {start_gps} GPS points in {json_path.name}, "
            f"got {len(gps_points)}"
        )

    anchor_index = mapping_anchor_index(record, gps_points, leading_n=leading_n)
    cap, frame_count, fps = open_video(video_path, source_fps)
    folder = output_dir / (output_stem or json_path.stem)
    clear_folder(folder)

    frame_interval_ms = 1000.0 / fps
    anchor_ms = float(gps_points[anchor_index]["capturedAtEpochMs"])
    skip_video_ms = float(skip_video_seconds) * 1000.0
    written = 0
    source_indices: list[int] = []

    try:
        for out_index, gps_index in enumerate(range(start_gps, len(gps_points))):
            pt = gps_points[gps_index]
            gps_ms = float(pt["capturedAtEpochMs"])
            src_idx = source_frame_index(
                gps_index=gps_index,
                gps_ms=gps_ms,
                anchor_ms=anchor_ms,
                skip_video_ms=skip_video_ms,
                frame_interval_ms=frame_interval_ms,
                frame_count=frame_count,
                leading_n=leading_n,
            )
            source_indices.append(src_idx)
            cap.set(cv2.CAP_PROP_POS_FRAMES, src_idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError(
                    f"Failed to read frame {src_idx} from {video_path.name}"
                )
            cv2.imwrite(str(folder / f"frame_{out_index:06d}.jpg"), frame)
            written += 1
    finally:
        cap.release()

    if validate:
        validate_mapping_quality(
            source_indices,
            frame_count,
            name=output_stem or json_path.stem,
        )

    if update_json and gps_points_override is None:
        raw, record = load_recording(json_path)
        apply_json_post_mapping(json_path, raw, record)

    return written


def main() -> int:
    args = parse_args()
    json_dir = args.json_source.resolve()
    video_dir = args.video_source.resolve()
    out_dir = args.output_dir.resolve()

    if not json_dir.is_dir():
        print(f"Error: JSON folder not found: {json_dir}", file=sys.stderr)
        return 1
    if not video_dir.is_dir():
        print(f"Error: video folder not found: {video_dir}", file=sys.stderr)
        return 1

    json_files = sorted(json_dir.glob("*.json"), key=lambda p: p.name.lower())
    if not json_files:
        print(f"Error: no JSON files in {json_dir}", file=sys.stderr)
        return 1

    out_dir.mkdir(parents=True, exist_ok=True)

    ok_count = 0
    for i, json_path in enumerate(json_files, start=1):
        try:
            video_path = find_video(json_path.stem, video_dir)
            n = map_one(
                json_path,
                video_path,
                out_dir,
                skip_video_seconds=args.skip_video_seconds,
                leading_n=args.leading_gps_coordinates,
                source_fps=args.source_fps,
                update_json=not args.no_update_json,
            )
            ok_count += 1
            print(
                f"[{i}/{len(json_files)}] {json_path.stem}: "
                f"{n} frames → {out_dir / json_path.stem}"
            )
        except Exception as exc:  # noqa: BLE001 — batch continues
            print(f"[{i}/{len(json_files)}] FAIL {json_path.name}: {exc}", file=sys.stderr)

    print(f"Done: {ok_count}/{len(json_files)} mapped into {out_dir}")
    return 0 if ok_count else 2


if __name__ == "__main__":
    raise SystemExit(main())
