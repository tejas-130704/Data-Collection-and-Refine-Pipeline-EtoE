"""
survey_index.py – Discover all surveys and compute their status.

Does NOT open the annotation JSON files (would be slow for 100+ surveys).
Frame count comes from the [OPEN] line in the task log (or None for untouched).
"""

from __future__ import annotations

from pathlib import Path

import config
import task_log


def discover() -> list[dict]:
    """
    Glob ROOT/processed/survey*/VID*/VID*.json and return one row per VID.

    A row is kept only when the JSON stem equals the VID folder name
    (e.g. VID_1234.json inside VID_1234/).

    Rows are sorted by (survey_no ASC, vid ASC).

    Each row dict:
        survey_no     : int
        survey        : str  – "survey<n>"
        vid           : str  – folder name, e.g. "VID_1234"
        json_path     : str  – absolute path to the source JSON
        num_frames    : int | None
        status        : str  – "Complete" | "Incomplete" | "Not touched"
        edited_count  : int
        last_activity : str | None  – ISO timestamp
    """
    proc = config.processed_dir()
    if not proc.is_dir():
        return []

    rows: list[dict] = []

    for survey_dir in sorted(proc.iterdir()):
        if not survey_dir.is_dir():
            continue
        survey_no = config.parse_survey_no(survey_dir.name)
        if survey_no is None:
            continue  # ignores folders that don't match survey<n>

        for vid_dir in sorted(survey_dir.iterdir()):
            if not vid_dir.is_dir():
                continue
            vid = vid_dir.name

            # Keep only when the JSON stem matches the VID folder name.
            json_path = vid_dir / f"{vid}.json"
            if not json_path.exists():
                continue

            info = task_log.read_log(survey_no, vid)
            status = task_log.compute_status(info, config.LAST_N_FRAMES)

            last_edited_frame = (
                max(info.edited_positions) if (info and info.edited_positions) else None
            )
            rows.append({
                "survey_no":        survey_no,
                "survey":           survey_dir.name,
                "vid":              vid,
                "json_path":        str(json_path),
                "num_frames":       info.num_frames if info else None,
                "status":           status,
                "edited_count":     len(info.edited_positions) if info else 0,
                "last_activity":    info.last_activity if info else None,
                "last_edited_frame": last_edited_frame,
            })

    # Primary sort: survey_no (numeric), secondary: vid (lexicographic)
    rows.sort(key=lambda r: (r["survey_no"], r["vid"]))
    return rows


def group_by_survey(rows: list[dict]) -> list[dict]:
    """
    Group flat rows into survey-level dicts for the API response.

    Returns:
        [
          {
            "survey_no": 2,
            "vids": [
              {"vid": "...", "status": "...", "num_frames": ...,
               "edited_count": ..., "last_activity": "..."},
              ...
            ]
          },
          ...
        ]
    """
    from itertools import groupby

    grouped = []
    for survey_no, group in groupby(rows, key=lambda r: r["survey_no"]):
        vids = [
            {
                "vid":               r["vid"],
                "status":            r["status"],
                "num_frames":        r["num_frames"],
                "edited_count":      r["edited_count"],
                "last_activity":     r["last_activity"],
                "last_edited_frame": r["last_edited_frame"],
            }
            for r in group
        ]
        grouped.append({"survey_no": survey_no, "vids": vids})
    return grouped
