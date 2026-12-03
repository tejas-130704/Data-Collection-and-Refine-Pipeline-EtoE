#!/usr/bin/env python3
"""Clean GPS tracks, map frames from cleaned GPS, distribute into segment folders.

Pipeline (per raw recording JSON) — run strictly in order:
  1. Keep the original JSON untouched.
  2. Clean → write segment JSON files (skipped if `{stem}_segment_*.json` already in cleaned_json).
  3. Build one mapping GPS track from cleaned segment JSONs (stale points already removed).
  4. Map video frames using that cleaned track; anchor = first cleaned GPS point;
     apply ``skip_video_seconds`` (default 2.5 s) on top of each offset.
  5. Validate mapping (reject last-frame collapse).
  6. Copy mapped frames into one folder per segment JSON, renumbered from 0.
  7. Finalize segment JSONs (one-time flag + strip heavy fields).

Uses cleaner.py (was gps_survey_cleaner.py) and frame_mapper.py (was
map_gps_to_frames(final).py) without modifying their logic.

Run on its own (from the project root):
    python -m pipeline.modules.gps_clean.clean_and_map --help
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Any

from . import frame_mapper
from .cleaner import Config, list_json_files, process_file


def get_mapper():
    return frame_mapper


def is_raw_recording_json(path: Path) -> bool:
    """Skip segment outputs when scanning a GPS tracks folder."""
    return path.suffix.lower() == ".json" and "_segment_" not in path.stem


def list_raw_json_files(folder: Path) -> list[Path]:
    return sorted(
        (p for p in folder.iterdir() if p.is_file() and is_raw_recording_json(p)),
        key=lambda p: p.name.lower(),
    )


def build_mapping_track_from_segments(
    segment_jsons: list[Path],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Merge cleaned segment GPS points (time-sorted, deduped) for frame mapping."""
    m = get_mapper()
    points: list[dict[str, Any]] = []
    seen: set[int] = set()
    for segment_json in segment_jsons:
        _, record = m.load_recording(segment_json)
        for pt in m.load_gps_points(record):
            t_ms = int(pt["capturedAtEpochMs"])
            if t_ms in seen:
                continue
            seen.add(t_ms)
            points.append(pt)
    points.sort(key=lambda p: p["capturedAtEpochMs"])
    if not points:
        raise ValueError("No GPS points found in cleaned segment JSON files")
    # Cleaner already removed stale/jump points; map from the first cleaned point.
    mapping_record = {m.INITIAL_GPS_REMOVED_KEY: True}
    return points, mapping_record


def build_timestamp_frame_index(
    mapping_points: list[dict[str, Any]],
    mapping_record: dict[str, Any],
    full_frames_dir: Path,
) -> dict[int, Path]:
    """Map each cleaned GPS timestamp to its staged frame file."""
    m = get_mapper()
    start_gps = m.mapping_start_index(mapping_record)
    index: dict[int, Path] = {}
    for out_index, gps_index in enumerate(range(start_gps, len(mapping_points))):
        t_ms = int(mapping_points[gps_index]["capturedAtEpochMs"])
        frame_path = full_frames_dir / f"frame_{out_index:06d}.jpg"
        if frame_path.is_file():
            index[t_ms] = frame_path
    return index


def global_initial_gps_timestamps(
    mapping_points: list[dict[str, Any]],
    mapping_record: dict[str, Any],
) -> set[int]:
    """Timestamps skipped during mapping (empty when using post-cleaner track)."""
    m = get_mapper()
    start_gps = m.mapping_start_index(mapping_record)
    if start_gps <= 0:
        return set()
    return {int(p["capturedAtEpochMs"]) for p in mapping_points[:start_gps]}


def update_segment_json_files(
    segment_jsons: list[Path],
    global_skip_timestamps: set[int],
) -> None:
    """One-time initial GPS removal on segment JSONs + strip heavy fields."""
    m = get_mapper()
    for segment_json in segment_jsons:
        raw, record = m.load_recording(segment_json)
        m.apply_json_post_mapping(
            segment_json,
            raw,
            record,
            global_skip_timestamps=global_skip_timestamps,
        )


def load_segment_timestamps(segment_json: Path) -> list[int]:
    m = get_mapper()
    _, record = m.load_recording(segment_json)
    points = m.load_gps_points(record)
    return [int(p["capturedAtEpochMs"]) for p in points]


def find_recording_video(json_path: Path, video_dir: Path) -> Path:
    """Resolve the source video for a raw recording JSON."""
    m = get_mapper()
    stem = json_path.stem
    try:
        return m.find_video(stem, video_dir)
    except FileNotFoundError:
        pass

    _, record = m.load_recording(json_path)
    camera_name = record.get("cameraFileName")
    if camera_name:
        camera_path = video_dir / camera_name
        if camera_path.is_file():
            return camera_path
        alt = video_dir / f"{Path(camera_name).stem}.mp4"
        if alt.is_file():
            return alt

    raise FileNotFoundError(
        f"No video for stem {stem!r} in {video_dir}. "
        f"Expected {stem}.mp4 (or cameraFileName from the JSON). "
        f"Folder has {sum(1 for p in video_dir.iterdir() if p.is_file())} file(s)."
    )


def count_available_videos(json_files: list[Path], video_dir: Path) -> int:
    found = 0
    for json_path in json_files:
        try:
            find_recording_video(json_path, video_dir)
            found += 1
        except FileNotFoundError:
            continue
    return found


def find_existing_segment_jsons(stem: str, segments_dir: Path) -> list[Path]:
    """Return segment JSON paths for a recording if already cleaned."""
    return sorted(
        segments_dir.glob(f"{stem}_segment_*.json"),
        key=lambda p: p.name.lower(),
    )


def distribute_frames_to_segments(
    segment_jsons: list[Path],
    timestamp_to_frame: dict[int, Path],
    output_dir: Path,
) -> dict[str, int]:
    """Copy frames into per-segment folders, renumbered from 0 in time order."""
    m = get_mapper()
    written: dict[str, int] = {}
    for segment_json in segment_jsons:
        segment_name = segment_json.stem
        segment_dir = output_dir / segment_name
        m.clear_folder(segment_dir)

        count = 0
        for t_ms in load_segment_timestamps(segment_json):
            src = timestamp_to_frame.get(t_ms)
            if src is None:
                continue
            dst = segment_dir / f"frame_{count:06d}.jpg"
            shutil.copy2(src, dst)
            count += 1
        written[segment_name] = count
    return written


def process_one_recording(
    json_path: Path,
    *,
    video_dir: Path,
    segments_dir: Path,
    output_dir: Path,
    staging_dir: Path,
    clean_cfg: Config,
    skip_video_seconds: float,
    leading_n: int,
    source_fps: float | None,
    keep_staging: bool,
) -> dict[str, Any]:
    stem = json_path.stem

    # Resolve video first so we fail fast without writing segment JSONs.
    m = get_mapper()
    video_path = find_recording_video(json_path, video_dir)

    # Step 2 — clean full JSON into segment files, or reuse existing cleaned JSONs.
    segment_jsons = find_existing_segment_jsons(stem, segments_dir)
    clean_skipped = bool(segment_jsons)
    if not segment_jsons:
        _, _, _, segment_paths_str = process_file(str(json_path), str(segments_dir), clean_cfg)
        segment_jsons = [Path(p) for p in segment_paths_str]
    if not segment_jsons:
        raise RuntimeError(
            f"No segment JSON files produced for {json_path.name} "
            f"(track too short or all segments dropped by cleaner)."
        )

    # Step 3 — build mapping track from cleaned segments (single source of truth).
    mapping_points, mapping_record = build_mapping_track_from_segments(segment_jsons)

    # Step 4 — map video frames into staging using cleaned GPS + fixed anchor.
    full_frames_dir = staging_dir / stem
    n_mapped = m.map_one(
        json_path,
        video_path,
        staging_dir,
        skip_video_seconds=skip_video_seconds,
        leading_n=leading_n,
        source_fps=source_fps,
        update_json=False,
        gps_points_override=mapping_points,
        record_override=mapping_record,
        output_stem=stem,
        validate=True,
    )

    # Step 5 — distribute staged frames into per-segment output folders.
    timestamp_to_frame = build_timestamp_frame_index(
        mapping_points, mapping_record, full_frames_dir
    )
    segment_counts = distribute_frames_to_segments(segment_jsons, timestamp_to_frame, output_dir)

    # Step 6 — finalize segment JSONs (flag + strip; no extra GPS drop after clean).
    global_skip_ts = global_initial_gps_timestamps(mapping_points, mapping_record)
    update_segment_json_files(segment_jsons, global_skip_ts)

    if not keep_staging:
        shutil.rmtree(full_frames_dir, ignore_errors=True)

    return {
        "stem": stem,
        "segments": len(segment_jsons),
        "clean_skipped": clean_skipped,
        "mapped_full": n_mapped,
        "segment_frames": segment_counts,
    }


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--gps-tracks",
        type=Path,
        default=Path("data/gps_tracks"),
        help="Folder of raw recording JSON files.",
    )
    p.add_argument(
        "--video-source",
        type=Path,
        default=Path("data/videos"),
        help="Folder containing videos named like the JSON stem.",
    )
    p.add_argument(
        "--segments-dir",
        type=Path,
        default=Path("data/cleaned_json"),
        help="Where cleaned segment JSON files are written.",
    )
    p.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/survyed"),
        help="Final per-segment frame folders.",
    )
    p.add_argument(
        "--staging-dir",
        type=Path,
        default=Path("data/survyed/_staging"),
        help="Temporary full-JSON frame output (removed unless --keep-staging).",
    )
    p.add_argument(
        "--keep-staging",
        action="store_true",
        help="Keep the intermediate full-JSON frame folders.",
    )
    p.add_argument(
        "--max-speed",
        type=float,
        default=Config.max_speed_mps,
        help=f"GPS cleaner max plausible speed m/s (default: {Config.max_speed_mps}).",
    )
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
        "--only",
        nargs="+",
        default=None,
        metavar="STEM",
        help="Process only these recording stems (e.g. VID_20260807_181917_00_027).",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    gps_dir = args.gps_tracks.resolve()
    video_dir = args.video_source.resolve()
    segments_dir = args.segments_dir.resolve()
    output_dir = args.output_dir.resolve()
    staging_dir = args.staging_dir.resolve()

    if not gps_dir.is_dir():
        print(f"Error: GPS tracks folder not found: {gps_dir}", file=sys.stderr)
        return 1
    if not video_dir.is_dir():
        print(f"Error: video folder not found: {video_dir}", file=sys.stderr)
        return 1

    json_files = list_raw_json_files(gps_dir)
    if not json_files:
        json_files = [Path(p) for p in list_json_files(str(gps_dir)) if "_segment_" not in Path(p).stem]
    if not json_files:
        print(f"Error: no raw JSON files in {gps_dir}", file=sys.stderr)
        return 1

    if args.only:
        only_stems = {s.strip() for s in args.only}
        json_files = [p for p in json_files if p.stem in only_stems]
        if not json_files:
            print(f"Error: none of --only stems found in {gps_dir}: {sorted(only_stems)}", file=sys.stderr)
            return 1
        missing = only_stems - {p.stem for p in json_files}
        if missing:
            print(f"Warning: --only stems not found: {sorted(missing)}", file=sys.stderr)

    matched_videos = count_available_videos(json_files, video_dir)
    if matched_videos == 0:
        print(
            f"Error: no matching videos in {video_dir} for {len(json_files)} JSON file(s).\n"
            f"  Place <VID_name>.mp4 files there, or pass the correct folder, e.g.:\n"
            f"  --video-source /path/to/your/videos",
            file=sys.stderr,
        )
        return 1
    if matched_videos < len(json_files):
        print(
            f"Warning: videos found for {matched_videos}/{len(json_files)} JSON file(s) in {video_dir}",
            file=sys.stderr,
        )

    segments_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    staging_dir.mkdir(parents=True, exist_ok=True)

    clean_cfg = Config(max_speed_mps=args.max_speed)
    ok_count = 0

    for i, json_path in enumerate(json_files, start=1):
        try:
            result = process_one_recording(
                json_path,
                video_dir=video_dir,
                segments_dir=segments_dir,
                output_dir=output_dir,
                staging_dir=staging_dir,
                clean_cfg=clean_cfg,
                skip_video_seconds=args.skip_video_seconds,
                leading_n=args.leading_gps_coordinates,
                source_fps=args.source_fps,
                keep_staging=args.keep_staging,
            )
            ok_count += 1
            seg_summary = ", ".join(
                f"{name}={count}" for name, count in result["segment_frames"].items()
            )
            clean_note = " (clean skipped, reused cleaned_json)" if result["clean_skipped"] else ""
            print(
                f"[{i}/{len(json_files)}] {result['stem']}: "
                f"{result['segments']} segment(s), "
                f"{result['mapped_full']} full frames mapped → {seg_summary}{clean_note}"
            )
        except Exception as exc:  # noqa: BLE001 — batch continues
            print(f"[{i}/{len(json_files)}] FAIL {json_path.name}: {exc}", file=sys.stderr)

    print(f"Done: {ok_count}/{len(json_files)} recordings → {output_dir}")
    return 0 if ok_count else 2


if __name__ == "__main__":
    raise SystemExit(main())
