#!/usr/bin/env python3
"""Standalone GPS cleaner (standard library only).

Usage:
    python clean_gps.py VID_20261015_153446_00_042.json
    python clean_gps.py VID_20261015_153446_00_042.json --out data/cleaned_json/survey7

Writes <name>_segment_<k>.json for every clean segment into the output folder
(default: ./cleaned_json). Same cleaning logic as the pipeline's cleaner.

Clean GPS survey drift: remove noise spikes, split on genuine breaks.

Preserves the original recording JSON structure exactly. Each detected
segment is written out as its own JSON file, identical to the input
structure, with only `gpsTrackJson` replaced (outliers removed) and one
new `segment_id` key added.
"""

import argparse
import copy
import json
import math
import os
from dataclasses import dataclass
from typing import List, Tuple


@dataclass
class GPSPoint:
    lat: float
    lon: float
    t_ms: int
    idx: int = -1


@dataclass
class Config:
    max_speed_mps: float = 20.0       # plausible max speed for this survey mode
                                       # (~1.5-3 m/s foot, ~15-25 m/s local-road vehicle)
    distance_threshold_m: float = 30.0  # fallback absolute jump distance
    min_dt_s: float = 0.5             # floor on dt to avoid divide-by-~0
    lookahead_window: int = 5         # points to inspect after a jump
    return_tolerance_m: float = 10.0  # "back near anchor" tolerance; also the
                                       # floor below which a step is never a jump
    min_segment_points: int = 5       # segments smaller than this are dropped


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dlambda = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def is_jump(a: GPSPoint, b: GPSPoint, cfg: Config) -> bool:
    """Jump = distance clears the hard floor, OR implied speed is implausible.

    Distance alone (not speed) is the primary signal: a large physical gap
    is suspicious regardless of how much time elapsed, because a long pause
    (GPS lost lock, camera paused) diluting the average speed doesn't make
    a 600m relocation any less of a break. Speed is only used to ALSO catch
    fast small-distance teleports that sit under the distance floor.
    """
    d = haversine_m(a.lat, a.lon, b.lat, b.lon)
    if d > cfg.distance_threshold_m:
        return True
    if d <= cfg.return_tolerance_m:
        return False  # small movement, never a jump regardless of implied speed
    dt = max((b.t_ms - a.t_ms) / 1000.0, cfg.min_dt_s)
    return d / dt > cfg.max_speed_mps


def clean_gps_track(points: List[GPSPoint], cfg: Config = Config()) -> Tuple[List[List[GPSPoint]], List[GPSPoint]]:
    """Returns (segments, removed_points)."""
    if len(points) <= 1:
        return ([points[:]] if points else []), []

    segments: List[List[GPSPoint]] = []
    removed: List[GPSPoint] = []
    current = [points[0]]
    anchor = points[0]
    i, n = 1, len(points)

    while i < n:
        pt = points[i]
        if not is_jump(anchor, pt, cfg):
            current.append(pt)
            anchor = pt
            i += 1
            continue

        window_end = min(i + cfg.lookahead_window, n)

        # Does the track come back near `anchor` soon? -> noise spike, discard it.
        return_idx = next(
            (j for j in range(i, window_end)
             if haversine_m(anchor.lat, anchor.lon, points[j].lat, points[j].lon) <= cfg.return_tolerance_m),
            None,
        )
        if return_idx is not None:
            removed.extend(points[i:return_idx])
            i = return_idx
            continue

        # No return: is the path ahead internally coherent? -> genuine break.
        probe_end = min(i + cfg.lookahead_window - 1, n - 1)
        coherent = all(not is_jump(points[j], points[j + 1], cfg) for j in range(i, probe_end))

        if coherent:
            segments.append(current)
            current = [pt]
            anchor = pt
        else:
            removed.append(pt)  # still noisy, drop and keep testing from same anchor
        i += 1

    segments.append(current)

    kept, dropped = [], []
    for seg in segments:
        (kept if len(seg) >= cfg.min_segment_points else dropped).append(seg)
    for seg in dropped:
        removed.extend(seg)
    removed.sort(key=lambda p: p.idx)

    return kept, removed


# --- I/O: preserves the original recording JSON structure exactly ---

def load_points(record: dict) -> List[GPSPoint]:
    track = json.loads(record["gpsTrackJson"])
    return [GPSPoint(p["latitude"], p["longitude"], p["capturedAtEpochMs"], i) for i, p in enumerate(track)]


def write_segment_files(input_path: str, records: list, segments: List[List[GPSPoint]], output_dir: str) -> List[str]:
    """One output file per segment, same top-level structure as the input,
    with gpsTrackJson replaced and segment_id/cameraFileName/gpsLatitude/
    gpsLongitude updated to reflect that segment."""
    os.makedirs(output_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(input_path))[0]
    written = []

    for seg_id, seg in enumerate(segments, start=1):
        out_records = copy.deepcopy(records)
        record = out_records[0]  # original format is a single-record list
        out_name = f"{stem}_segment_{seg_id}"

        record["gpsTrackJson"] = json.dumps(
            [{"latitude": p.lat, "longitude": p.lon, "capturedAtEpochMs": p.t_ms} for p in seg]
        )
        record["segment_id"] = seg_id

        cam_ext = os.path.splitext(record.get("cameraFileName", ""))[1]
        record["cameraFileName"] = f"{out_name}{cam_ext}"

        second_last = seg[-2] if len(seg) >= 2 else seg[-1]
        record["gpsLatitude"] = second_last.lat
        record["gpsLongitude"] = second_last.lon

        out_path = os.path.join(output_dir, f"{out_name}.json")
        with open(out_path, "w") as f:
            json.dump(out_records, f, indent=2)
        written.append(out_path)

    return written


def process_file(input_path: str, output_dir: str, cfg: Config) -> Tuple[int, List[List[GPSPoint]], List[GPSPoint], List[str]]:
    """Run the cleaner on one recording JSON and write segment files."""
    with open(input_path) as f:
        records = json.load(f)

    points = load_points(records[0])
    segments, removed = clean_gps_track(points, cfg)
    out_files = write_segment_files(input_path, records, segments, output_dir)
    return len(points), segments, removed, out_files


def print_file_summary(input_path: str, num_points: int, segments: List[List[GPSPoint]],
                       removed: List[GPSPoint], out_files: List[str]) -> None:
    print(f"\n--- {input_path} ---")
    print(f"Input points: {num_points}")
    print(f"Segments: {len(segments)} -> sizes {[len(s) for s in segments]}")
    print(f"Removed outliers: {len(removed)} -> original indices {[p.idx for p in removed]}")
    for path in out_files:
        print(f"Wrote: {path}")


def list_json_files(folder_path: str) -> List[str]:
    return sorted(
        os.path.join(folder_path, name)
        for name in os.listdir(folder_path)
        if name.endswith(".json") and os.path.isfile(os.path.join(folder_path, name))
    )


def main():
    ap = argparse.ArgumentParser(description="Clean GPS survey drift/outliers from a recording JSON.")
    ap.add_argument("json_path", help="Input recording JSON file, or a folder of JSON files")
    ap.add_argument("-o", "--out", dest="output_path", default="cleaned_json",
                    help="Output directory for the cleaned segment JSON files (default: ./cleaned_json)")
    ap.add_argument("--max-speed", type=float, default=Config.max_speed_mps,
                     help=f"Plausible max speed in m/s for this survey mode (default: {Config.max_speed_mps})")
    args = ap.parse_args()

    cfg = Config(max_speed_mps=args.max_speed)

    if os.path.isdir(args.json_path):
        json_files = list_json_files(args.json_path)
        if not json_files:
            raise SystemExit(f"No JSON files found in {args.json_path}")

        print(f"Processing {len(json_files)} JSON file(s) from {args.json_path}")
        for json_file in json_files:
            summary = process_file(json_file, args.output_path, cfg)
            print_file_summary(json_file, *summary)
            if not summary[3]:
                print(f"WARNING: no segments written for {json_file} (track too short or all dropped)")
    else:
        summary = process_file(args.json_path, args.output_path, cfg)
        print_file_summary(args.json_path, *summary)
        if not summary[3]:
            raise SystemExit("No segments written (track too short or all segments dropped)")


if __name__ == "__main__":
    main()