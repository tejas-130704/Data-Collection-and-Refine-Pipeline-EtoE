import sys
from pathlib import Path

KINDS = {
    "insv": "insv", "videos": "videos", "done_insv": "done_insv",
    "ignored_insv": "ignored/insv", "ignored_nogps": "ignored/noGPS",
    "gps": "gps_tracks", "clean": "cleaned_json",
    "surveyed": "surveyed", "processed": "processed",
}
PER_SURVEY = [k for k in KINDS if k != "insv"]


class Settings:
    def __init__(self, base_dir, pipeline_root, mock=False, python=None, trash_ttl_days=7):
        self.base = Path(base_dir).resolve()
        self.root = Path(pipeline_root).resolve()
        self.logs = self.root / "logs"
        self.state = self.logs / "_ui"
        self.jobs = self.state / "jobs"
        self.trash = self.base / ".trash"
        self.mock = bool(mock)
        root_py = self.root / ".venv" / "bin" / "python3"
        if not root_py.exists():
            root_py = self.root / ".venv" / "bin" / "python"
        self.python = str(root_py) if (root_py.exists() and not python) else str(python or sys.executable)
        self.trash_ttl_days = trash_ttl_days
        self.heartbeat_stale_s = 90

    def sdir(self, kind, survey=None):
        """Folder for a kind. 'insv' is the shared flat inbox."""
        if kind == "insv":
            return self.base / "insv"
        return self.base / KINDS[kind] / survey

    def log_dir(self, survey):
        return self.logs / survey

    def rel(self, p):
        return Path(p).resolve().relative_to(self.base)
