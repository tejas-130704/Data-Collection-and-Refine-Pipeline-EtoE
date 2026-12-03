#!/usr/bin/env python3
"""One-command setup of the detection module (DART + TensorRT). Standard library only.

    python setup_detection.py                       set everything up (safe to re-run)
    python setup_detection.py --check               only show what is ready / missing
    HF_TOKEN=hf_xxx python setup_detection.py       first run: needs a Hugging Face token
    python setup_detection.py --rebuild-engines     rebuild engines (e.g. after changing the GPU driver)

What it does, in order (each step is skipped when already done):
  1 check the machine   2 clone DART at a tested commit   3 create .venv-dart + install PyTorch,
  TensorRT, DART   4 download sam3.pt   5 build the TensorRT engines for THIS GPU
  6 self-test (also caches the class text embeddings)

Classes, thresholds, image size and engine settings: config/detection.toml
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pipeline.modules.detection import hardware, setup_steps as steps
from pipeline.modules.detection.config import ConfigError, load_config
from pipeline.modules.detection.engines import EngineStore
from pipeline.modules.detection.paths import DetectionPaths
from config.hf_auth import hf_token
ROOT = Path(__file__).resolve().parent


def status(paths: DetectionPaths, cfg, host) -> bool:
    """Print what is ready. Returns True if detection can run right now."""
    rows, ready = [], True
    def row(name, ok, detail=""):
        nonlocal ready
        ready &= bool(ok)
        rows.append(f"  {'OK     ' if ok else 'MISSING'}  {name:<22} {detail}")

    row("DART source", (paths.dart_dir / ".git").exists(), str(paths.dart_dir.relative_to(ROOT)))
    row("environment", paths.venv_python.exists(), str(paths.venv_dir.relative_to(ROOT)))
    row("checkpoint", paths.checkpoint(cfg).is_file(), paths.checkpoint(cfg).name)
    if paths.venv_python.exists():
        probe = hardware.probe_in_venv(paths.venv_python, ROOT)
        row("CUDA GPU", probe["cuda_available"], f"{probe['gpu']} (sm_{probe['compute_capability']})" if probe["gpu"] else "")
        row("PyTorch", probe["torch"], f"{probe['torch']} / CUDA {probe['cuda']}")
        if cfg.needs_engines:
            row("TensorRT", probe["tensorrt"], str(probe["tensorrt"]))
            if probe["cuda_available"] and probe["tensorrt"]:
                store = EngineStore(paths.engines_dir, hardware.hardware_key(probe))
                missing = store.missing(cfg)
                row("TensorRT engines", not missing, store.hw_key if not missing else f"missing: {', '.join(missing)}")
    print(f"\nHost: {host.describe()}\nConfig: {len(cfg.classes)} classes, imgsz {cfg.imgsz}, "
          f"backbone={cfg.backbone}, enc_dec={cfg.enc_dec}, max_classes={cfg.max_classes}\n" + "\n".join(rows))
    return ready


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="only report status, change nothing")
    ap.add_argument("--hf-token", default=None, help="Hugging Face token (or set HF_TOKEN)")
    ap.add_argument("--rebuild-engines", action="store_true", help="rebuild the TensorRT engines")
    ap.add_argument("--keep-onnx", action="store_true", help="keep the ONNX files (models/onnx/)")
    ap.add_argument("--sample-image", type=Path, default=None, help="real image for the backbone export check")
    ap.add_argument("--skip-selftest", action="store_true")
    args = ap.parse_args()

    paths = DetectionPaths(ROOT)
    try:
        cfg = load_config(paths.config)
    except (ConfigError, FileNotFoundError) as e:
        print(f"Configuration problem: {e}", file=sys.stderr)
        return 1
    host = hardware.detect_host()

    if args.check:
        return 0 if status(paths, cfg, host) else 1

    log_file = paths.log_dir / "setup_detection.log"
    log_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        steps.say(f"host: {host.describe()}")
        steps.preflight(host, ROOT, cfg.needs_engines)
        steps.ensure_repo(paths)
        steps.ensure_environment(paths, host, log_file)
        steps.ensure_checkpoint(paths, cfg, args.hf_token, log_file)
        if cfg.needs_engines:
            probe = hardware.probe_in_venv(paths.venv_python, ROOT)
            steps.say(f"GPU {probe['gpu']} (sm_{probe['compute_capability']}), PyTorch {probe['torch']}, "
                      f"TensorRT {probe['tensorrt']}")
            if not probe["cuda_available"]:
                raise steps.SetupError("PyTorch in .venv-dart cannot see the GPU (driver / CUDA mismatch).")
            if not probe["tensorrt"]:
                raise steps.SetupError("TensorRT is not importable in .venv-dart.")
            store = EngineStore(paths.engines_dir, hardware.hardware_key(probe))
            steps.build_engines(paths, cfg, store, force=args.rebuild_engines, keep_onnx=args.keep_onnx,
                                sample=args.sample_image, log_file=log_file)
        if not args.skip_selftest:
            steps.selftest(paths, log_file)
    except steps.SetupError as e:
        print(f"\nSETUP STOPPED: {e}\n(details: {log_file})", file=sys.stderr)
        return 1

    print()
    status(paths, cfg, host)
    print("\nReady. Run detection with:\n  python run.py --single-node detect --survey <N>\n"
          "  python run.py --all-nodes --start detect --survey <N>")
    return 0


if __name__ == "__main__":
    sys.exit(main())
