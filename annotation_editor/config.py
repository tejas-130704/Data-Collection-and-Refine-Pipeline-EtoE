"""
config.py – Central path configuration for the Annotation Editor.

All path rules live here. If the folder layout ever changes, edit this file only.
Reads settings from a .env file (or environment variables) via python-dotenv.
"""

import os
import re
import sys
from pathlib import Path

# pyrefly: ignore[missing-import]
from dotenv import load_dotenv

# Load .env from the project root (same directory as this file).
_ENV_FILE = Path(__file__).parent / ".env"
load_dotenv(_ENV_FILE)

# ---------------------------------------------------------------------------
# Raw settings
# ---------------------------------------------------------------------------

def _load_root_dir() -> Path | None:
    """Return ROOT_DIR as a Path, or None if not set / not a directory."""
    raw = os.environ.get("ROOT_DIR", "").strip()
    if not raw:
        return None
    p = Path(raw)
    return p if p.is_dir() else None


def validate() -> None:
    """
    Fail fast with a clear message if ROOT_DIR is not set or not a directory.
    Call this from main() so tests can monkeypatch ROOT_DIR without hitting sys.exit.
    """
    if ROOT_DIR is None:
        raw = os.environ.get("ROOT_DIR", "").strip()
        if not raw:
            print(
                "[ERROR] ROOT_DIR is not set. "
                "Copy .env.example to .env and set ROOT_DIR.",
                file=sys.stderr,
            )
        else:
            print(
                f"[ERROR] ROOT_DIR={raw!r} is not an existing directory.",
                file=sys.stderr,
            )
        sys.exit(1)


ROOT_DIR: Path | None = _load_root_dir()
LAST_N_FRAMES: int = int(os.environ.get("LAST_N_FRAMES", "20"))
RAW_FRAMES_SUBDIR: str = (
    os.environ.get("RAW_FRAMES_SUBDIR", "frames").strip()
    if "RAW_FRAMES_SUBDIR" in os.environ
    else "frames"
)
HOST: str = os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1"
PORT: int = int(os.environ.get("PORT", "5000"))

# ---------------------------------------------------------------------------
# URL prefix  (set to /editor when running behind the FastAPI reverse proxy)
# ---------------------------------------------------------------------------

def _normalize_prefix(raw: str) -> str:
    """Return a prefix that is either '' or starts with '/' and has no trailing '/'."""
    p = raw.strip()
    if not p:
        return ""
    if not p.startswith("/"):
        p = "/" + p
    return p.rstrip("/")


EDITOR_URL_PREFIX: str = _normalize_prefix(os.environ.get("EDITOR_URL_PREFIX", ""))

# ---------------------------------------------------------------------------
# Workspace and storage settings
# ---------------------------------------------------------------------------

def _workspace_dir() -> Path:
    """Return EDITOR_WORKSPACE_DIR, defaulting to Clean_processed/.workspace."""
    raw = os.environ.get("EDITOR_WORKSPACE_DIR", "").strip()
    if raw:
        return Path(raw)
    r = _load_root_dir()
    if r is not None:
        return r / "Clean_processed" / ".workspace"
    return Path("/tmp/editor_ws")


EDITOR_WORKSPACE_DIR: Path = _workspace_dir()
STORAGE_PREFLIGHT: bool = os.environ.get("STORAGE_PREFLIGHT", "true").strip().lower() not in ("false", "0", "no")
STORAGE_WRITE_CHECK_FILE: str = os.environ.get("STORAGE_WRITE_CHECK_FILE", "")

# ---------------------------------------------------------------------------
# Survey number parsing
# ---------------------------------------------------------------------------

_SURVEY_RE = re.compile(r"^survey(\d+)$")


def parse_survey_no(folder_name: str) -> int | None:
    """Return the integer survey number from a folder name like 'survey2', or None."""
    m = _SURVEY_RE.fullmatch(folder_name)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------------------
# Path helpers  (all derived from ROOT_DIR)
# ---------------------------------------------------------------------------
# NOTE: helpers call _root() instead of ROOT_DIR directly so that
# monkeypatching config.ROOT_DIR in tests takes effect immediately.

def _root() -> Path:
    """Return the current ROOT_DIR (supports monkeypatching in tests)."""
    import config as _self
    return _self.ROOT_DIR  # type: ignore[return-value]


def processed_dir() -> Path:
    """ROOT_DIR/processed"""
    return _root() / "processed"


def surveyed_dir() -> Path:
    """ROOT_DIR/surveyed"""
    return _root() / "surveyed"


def clean_dir() -> Path:
    """ROOT_DIR/Clean_processed"""
    return _root() / "Clean_processed"


def src_json(survey_no: int, vid: str) -> Path:
    """processed/survey<n>/VID/VID.json"""
    return processed_dir() / f"survey{survey_no}" / vid / f"{vid}.json"


def raw_frames_dir(survey_no: int, vid: str) -> Path:
    """
    surveyed/survey<n>/VID/<RAW_FRAMES_SUBDIR> or surveyed/survey<n>/VID.

    Checks surveyed/ directory first. If RAW_FRAMES_SUBDIR exists inside the VID folder,
    that is used; if the frames are directly in VID folder, that is used.
    Falls back to processed/ if surveyed/ does not exist.
    """
    base = surveyed_dir() / f"survey{survey_no}" / vid
    if RAW_FRAMES_SUBDIR:
        sub = base / RAW_FRAMES_SUBDIR
        if sub.is_dir():
            return sub
        if base.is_dir():
            return base
        # Fallback to processed if surveyed does not exist
        proc_sub = processed_dir() / f"survey{survey_no}" / vid / RAW_FRAMES_SUBDIR
        if proc_sub.is_dir():
            return proc_sub
        return sub
    if base.is_dir():
        return base
    proc_base = processed_dir() / f"survey{survey_no}" / vid
    if proc_base.is_dir():
        return proc_base
    return base


def out_vid_dir(survey_no: int, vid: str) -> Path:
    """Clean_processed/survey<n>/VID"""
    return clean_dir() / f"survey{survey_no}" / vid


def out_frames_dir(survey_no: int, vid: str) -> Path:
    """Clean_processed/survey<n>/VID/frames"""
    return out_vid_dir(survey_no, vid) / "frames"


def out_json(survey_no: int, vid: str) -> Path:
    """Clean_processed/survey<n>/VID/VID.json"""
    return out_vid_dir(survey_no, vid) / f"{vid}.json"


def workspace_base(survey_no: int) -> Path:
    """
    Clean_processed/.workspace/survey<n>

    Passed to the parser as output_dir so the parser cache lands inside
    .workspace and the output VID folder stays clean.
    """
    return clean_dir() / ".workspace" / f"survey{survey_no}"


def log_path(survey_no: int, vid: str) -> Path:
    """Clean_processed/.workspace/survey<n>/VID/task.log"""
    return workspace_base(survey_no) / vid / "task.log"
