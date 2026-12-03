"""Stage 3: Detection (DART / SAM3 on TensorRT).
Input : a folder of survey frames (default: data/surveyed/survey<N>, one sub-folder per segment)
        or one segment folder.
Output: data/processed/survey<N>/<segment>/frames/*.jpg   (annotated frames)
        data/processed/survey<N>/<segment>/<segment>.json (detections)
Heavy GPU work runs in its own environment (.venv-dart, created by setup_detection.py);
this stage only starts that worker and relays its log. Safe to re-run: finished segments are skipped.
Classes and thresholds: config/detection.toml
"""
import json
import logging
import os
import subprocess

from pipeline.core.config import ROOT, rel
from pipeline.modules.detection.paths import DetectionPaths

log = logging.getLogger("detect")
LEVELS = {"DEBUG": logging.DEBUG, "INFO": logging.INFO, "WARNING": logging.WARNING,
          "ERROR": logging.ERROR, "CRITICAL": logging.CRITICAL}


def default_input(cfg):
    return cfg.folder("surveyed")


def run(cfg, input_path):
    paths = DetectionPaths(ROOT)
    python = paths.venv_python
    if not python.exists():
        raise RuntimeError("Detection environment not found. Set it up once with: "
                           "python setup_detection.py")

    out_dir = cfg.folder("processed")
    cmd = [str(python), "-u", "-m", "pipeline.modules.detection.worker",
           "--config", str(paths.config), "run", "--input", str(input_path), "--output", str(out_dir)]
    log.info("starting detection worker -> output %s", rel(out_dir))

    env = {**os.environ, "PYTHONIOENCODING": "utf-8",
           "PYTHONPATH": os.pathsep.join(filter(None, [str(ROOT), os.environ.get("PYTHONPATH")]))}
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env, text=True, encoding="utf-8",
                            errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    result = None
    for line in proc.stdout:
        line = line.rstrip()
        if line.startswith("RESULT "):
            result = json.loads(line[7:])
            continue
        level, sep, message = line.partition("|")
        if sep and level in LEVELS:
            log.log(LEVELS[level], "%s", message)
        elif line:
            log.debug("%s", line)          # library noise (torch, TensorRT): file log only
    if proc.wait() != 0 or result is None:
        raise RuntimeError("detection worker failed (see the ERROR lines above)")
    return result
