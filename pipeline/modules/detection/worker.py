"""Detection worker. Runs INSIDE the detection environment (.venv-dart).

    python -m pipeline.modules.detection.worker run --input data/surveyed/survey7 \
                                                    --output data/processed/survey7
    python -m pipeline.modules.detection.worker selftest

Input : a folder of frames (one job), or a folder of such job folders.
Output: <output>/<job>/frames/*.jpg   (annotated)   and   <output>/<job>/<job>.json
A job whose JSON already exists is skipped, so a re-run continues where it stopped.
Log lines look like  LEVEL|message ; the last line is  RESULT {json counts}.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

from .config import DetectionConfig, load_config
from .engines import EngineStore
from .hardware import hardware_key, probe_runtime
from .paths import DetectionPaths

log = logging.getLogger("detect")
ROOT = Path(__file__).resolve().parents[3]
PROGRESS_EVERY = 25


def find_jobs(root: Path, exts: tuple[str, ...]) -> list[Path]:
    def has_images(p: Path) -> bool:
        return p.is_dir() and any(f.suffix.lower() in exts for f in p.iterdir())
    if has_images(root):
        return [root]
    return sorted(p for p in root.iterdir() if has_images(p))


def frame_paths(job: Path, exts) -> list[Path]:
    return sorted(p for p in job.iterdir() if p.suffix.lower() in exts)


def make_detector(cfg: DetectionConfig, paths: DetectionPaths):
    from .detector import Detector, build_predictor
    engines = None
    if cfg.needs_engines:
        engines = EngineStore(paths.engines_dir, hardware_key(probe_runtime()))
        missing = engines.missing(cfg)
        if missing:
            raise RuntimeError(f"TensorRT engine(s) not built for this GPU: {missing} "
                               f"(expected in {engines.dir}). Run: python setup_detection.py")
    log.info("loading detector (backbone=%s, enc_dec=%s, imgsz=%d, classes=%d, max_classes=%d)",
             cfg.backbone, cfg.enc_dec, cfg.imgsz, len(cfg.classes), cfg.max_classes)
    return Detector(cfg, build_predictor(cfg, paths, engines))


def run_job(job: Path, out_root: Path, detector, cfg: DetectionConfig, n: int, total: int,
            bbox_filter=None) -> int:
    from PIL import Image
    from .detector import Timing
    from .outputs import frame_record, save_annotated, write_json
    name = job.name
    json_path = out_root / name / f"{name}.json"
    tag = f"[{n}/{total}] {name}"
    if json_path.exists():
        log.info("%s SKIP (already processed)", tag)
        return -1

    frames = frame_paths(job, cfg.image_extensions)
    log.info("%s %d frames", tag, len(frames))
    records, started = [], time.perf_counter()
    detector.timing = Timing()
    for i, path in enumerate(frames, 1):
        try:
            with Image.open(path) as im:
                image = im.convert("RGB")
            dets = detector.detect(image)
            if bbox_filter is not None:
                dets = bbox_filter.filter(dets, image.width, image.height)
            records.append(frame_record(path.name, dets, cfg))
            if cfg.annotated_frames:
                save_annotated(image, dets, out_root / name / "frames" / f"{path.stem}.jpg", cfg)
        except Exception as e:
            raise RuntimeError(f"{tag} failed on {path.name}: {e}") from e
        if i % PROGRESS_EVERY == 0 or i == len(frames):
            fps = i / (time.perf_counter() - started)
            log.info("%s %d/%d frames (%.1f fps)", tag, i, len(frames), fps)
    write_json(name, records, json_path, cfg)
    found = sum(sum(r["class_count"].values()) for r in records)
    log.info("%s DONE: %d detections | %s | -> %s", tag, found, detector.timing.summary(), json_path)
    return len(frames)


def cmd_run(args, cfg: DetectionConfig, paths: DetectionPaths) -> int:
    from .bbox_filter import BBoxFilter
    jobs = find_jobs(args.input, cfg.image_extensions)
    if not jobs:
        log.error("no frame folders found in %s", args.input)
        return 1
    log.info("input %s | %d job(s) | output %s", args.input, len(jobs), args.output)
    detector = make_detector(cfg, paths)
    from PIL import Image
    detector.warmup(Image.new("RGB", (cfg.imgsz, cfg.imgsz)), cfg.warmup)
    bbox_filter = BBoxFilter() if getattr(cfg, "filter_enabled", True) else None

    done = skipped = frames = 0
    for n, job in enumerate(jobs, 1):
        count = run_job(job, args.output, detector, cfg, n, len(jobs), bbox_filter=bbox_filter)
        if count < 0:
            skipped += 1
        else:
            done, frames = done + 1, frames + count
    print("RESULT " + json.dumps({"jobs": done, "skipped": skipped, "frames": frames}), flush=True)
    return 0


def cmd_selftest(args, cfg: DetectionConfig, paths: DetectionPaths) -> int:
    """Load everything and run one synthetic image: proves engines + weights + classes work."""
    from PIL import Image
    from .bbox_filter import BBoxFilter
    detector = make_detector(cfg, paths)
    bbox_filter = BBoxFilter() if getattr(cfg, "filter_enabled", True) else None
    image = Image.effect_noise((cfg.imgsz, cfg.imgsz), 40).convert("RGB")
    detector.warmup(image, max(cfg.warmup, 1))
    for _ in range(5):
        dets = detector.detect(image)
        if bbox_filter is not None:
            dets = bbox_filter.filter(dets, image.width, image.height)
    log.info("selftest OK: %s", detector.timing.summary())
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", type=Path, default=None)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--input", type=Path, required=True)
    r.add_argument("--output", type=Path, required=True)
    sub.add_parser("selftest")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(levelname)s|%(message)s")
    paths = DetectionPaths(ROOT)
    cfg = load_config(args.config or paths.config)
    try:
        return {"run": cmd_run, "selftest": cmd_selftest}[args.cmd](args, cfg, paths)
    except Exception as e:  # reported as one clear line; the stage turns it into a failure
        log.error("%s", e)
        log.debug("traceback", exc_info=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
