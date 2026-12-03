"""Logging: readable INFO on screen, full DEBUG detail in logs/survey<N>/run_<time>.log"""
import logging
import sys
from datetime import datetime
from pathlib import Path

from .config import ROOT


def setup(survey_no: int) -> Path:
    log_dir = ROOT / "logs" / f"survey{survey_no}"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"run_{datetime.now():%Y%m%d_%H%M%S}.log"

    fmt = logging.Formatter("%(asctime)s | %(levelname)-7s | %(name)-8s | %(message)s", "%H:%M:%S")
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    file = logging.FileHandler(path, encoding="utf-8")
    file.setLevel(logging.DEBUG)
    for h in (console, file):
        h.setFormatter(fmt)

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.DEBUG)
    root.addHandler(console)
    root.addHandler(file)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return path
