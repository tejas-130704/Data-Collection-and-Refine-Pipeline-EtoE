"""
task_log.py – Append-only event log for the Annotation Editor.

Each VID gets its own plain-text log file at:
    Clean_processed/.workspace/survey<n>/VID/task.log

Log format (one event per line):
    [OPEN] ts=<iso> num_frames=<N>
    [EDIT] ts=<iso> frame_position=<P>

Status is *derived* from the log on demand; it is never stored separately.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

import config

# One lock per log file prevents interleaved writes when Flask handles
# concurrent requests in threaded mode.
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

# Optional parse cache: (mtime → LogInfo) so re-reading 100 logs is fast.
_parse_cache: dict[str, tuple[float, "LogInfo"]] = {}
_cache_guard = threading.Lock()


def _get_lock(path: Path) -> threading.Lock:
    key = str(path)
    with _locks_guard:
        if key not in _locks:
            _locks[key] = threading.Lock()
        return _locks[key]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Data types
# ---------------------------------------------------------------------------

@dataclass
class LogInfo:
    """Parsed content of a task.log file."""
    num_frames: int | None = None          # from the last [OPEN] line
    opened: bool = False
    edited_positions: set[int] = field(default_factory=set)
    last_activity: str | None = None       # ISO timestamp of last event


# ---------------------------------------------------------------------------
# Write operations
# ---------------------------------------------------------------------------

def log_open(survey_no: int, vid: str, num_frames: int) -> None:
    """Append an [OPEN] event to the log (creates the file + parent dirs)."""
    path = config.log_path(survey_no, vid)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = _get_lock(path)
    ts = _now_iso()
    line = f"[OPEN] ts={ts} num_frames={num_frames}\n"
    with lock:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
    _invalidate_cache(path)


def log_edit(survey_no: int, vid: str, frame_position: int) -> None:
    """Append an [EDIT] event to the log (thread-safe)."""
    log_edits(survey_no, vid, [frame_position])


def log_edits(survey_no: int, vid: str, frame_positions: Sequence[int]) -> None:
    """Append multiple [EDIT] events to the log in a single file write."""
    if not frame_positions:
        return
    path = config.log_path(survey_no, vid)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = _get_lock(path)
    ts = _now_iso()
    lines = "".join(f"[EDIT] ts={ts} frame_position={int(pos)}\n" for pos in frame_positions)
    with lock:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(lines)
    _invalidate_cache(path)


# ---------------------------------------------------------------------------
# Read + parse
# ---------------------------------------------------------------------------

def _invalidate_cache(path: Path) -> None:
    key = str(path)
    with _cache_guard:
        _parse_cache.pop(key, None)


def read_log(survey_no: int, vid: str) -> LogInfo | None:
    """
    Parse the log file and return a LogInfo, or None if no log exists.
    Uses an mtime-keyed cache so repeated calls are cheap.
    Garbled lines are skipped without crashing.
    """
    path = config.log_path(survey_no, vid)
    if not path.exists():
        return None

    key = str(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None

    with _cache_guard:
        cached = _parse_cache.get(key)
        if cached is not None and cached[0] == mtime:
            return cached[1]

    info = _parse_file(path)

    with _cache_guard:
        _parse_cache[key] = (mtime, info)

    return info


def _parse_file(path: Path) -> LogInfo:
    info = LogInfo()
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for raw_line in fh:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    _parse_line(line, info)
                except Exception:
                    # Garbled line – skip without crashing.
                    pass
    except OSError:
        pass
    return info


def _parse_line(line: str, info: LogInfo) -> None:
    """Update LogInfo in-place from one log line."""
    if line.startswith("[OPEN]"):
        info.opened = True
        parts = dict(tok.split("=", 1) for tok in line.split() if "=" in tok)
        try:
            info.num_frames = int(parts["num_frames"])
        except (KeyError, ValueError):
            pass
        info.last_activity = parts.get("ts") or info.last_activity

    elif line.startswith("[EDIT]"):
        parts = dict(tok.split("=", 1) for tok in line.split() if "=" in tok)
        try:
            info.edited_positions.add(int(parts["frame_position"]))
        except (KeyError, ValueError):
            pass
        info.last_activity = parts.get("ts") or info.last_activity


# ---------------------------------------------------------------------------
# Status computation (derived state)
# ---------------------------------------------------------------------------

def compute_status(info: LogInfo | None, last_n: int) -> str:
    """
    Derive status string from a LogInfo.

    Rules:
      - Not touched : no log file, or no [OPEN] event
      - Incomplete  : opened, but no [EDIT] in the last `last_n` frame positions
      - Complete    : at least one [EDIT] in positions max(0, N-last_n) .. N-1
    """
    if info is None or not info.opened:
        return "Not touched"

    n = info.num_frames
    if n is None or n == 0:
        # Opened but frame count unknown – treat as Incomplete
        return "Incomplete"

    window_start = max(0, n - last_n)
    if any(p >= window_start for p in info.edited_positions):
        return "Complete"
    return "Incomplete"
