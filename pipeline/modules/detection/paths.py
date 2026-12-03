"""Where everything lives. One place, so setup, worker and stage always agree."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DetectionPaths:
    root: Path

    @property
    def config(self) -> Path:
        return self.root / "config" / "detection.toml"

    @property
    def dart_dir(self) -> Path:
        return self.root / "third_party" / "DART"

    @property
    def venv_dir(self) -> Path:
        return self.root / ".venv-dart"

    @property
    def venv_python(self) -> Path:
        sub = "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
        return self.venv_dir / sub

    @property
    def models_dir(self) -> Path:
        return self.root / "models"

    @property
    def engines_dir(self) -> Path:
        return self.root / "engines"

    @property
    def log_dir(self) -> Path:
        return self.root / "logs"

    def checkpoint(self, cfg) -> Path:
        return self.models_dir / cfg.checkpoint

    def text_cache(self, cfg) -> Path:
        return self.models_dir / cfg.text_cache_name
