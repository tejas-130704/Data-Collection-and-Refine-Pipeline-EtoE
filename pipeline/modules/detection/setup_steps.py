"""The individual steps of setting up DART. Each step checks if it is already done, so the
whole setup can be re-run any time and only does what is missing. Standard library only
(it has to run BEFORE the detection environment exists)."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import hardware
from .config import DetectionConfig
from .engines import EngineStore
from .paths import DetectionPaths

# ---- versions that were tested together (change here, nowhere else) ------------------------
DART_REPO = "https://github.com/mkturkcan/DART"
DART_COMMIT = "6a32cab77784c0d8786ca29332fefcf74374e99f"
TORCH_SPEC = "torch==2.11.0"
TORCH_INDEX = "https://download.pytorch.org/whl/cu128"
TENSORRT_SPEC = "tensorrt-cu12==10.16.1.11"   # TensorRT 11 does not work with DART's build scripts
HF_REPO, HF_FILE = "facebook/sam3", "sam3.pt"
MIN_PYTHON = (3, 11)
MIN_FREE_GIB = 20


class SetupError(RuntimeError):
    pass


def say(msg: str) -> None:
    print(f"[setup {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def run(cmd: list, *, cwd: Path | None = None, env: dict | None = None, log_file: Path | None = None) -> None:
    """Run a command, show its output live, keep a copy in the log file."""
    full_env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", **(env or {})}
    say("$ " + " ".join(str(c) for c in cmd))
    proc = subprocess.Popen([str(c) for c in cmd], cwd=cwd, env=full_env, text=True, encoding="utf-8",
                            errors="replace", stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    tail: list[str] = []
    log = open(log_file, "a", encoding="utf-8") if log_file else None
    for line in proc.stdout:
        print("    " + line.rstrip(), flush=True)
        tail = (tail + [line])[-25:]
        if log:
            log.write(line)
    if log:
        log.close()
    if proc.wait() != 0:
        raise SetupError(f"command failed (exit {proc.returncode}): {' '.join(str(c) for c in cmd)}\n"
                         + "".join(tail))


# ---- step 1: can this machine do it? -------------------------------------------------------
def preflight(host: hardware.HostInfo, root: Path, needs_trt: bool) -> None:
    if host.system == "darwin":
        raise SetupError("macOS has no NVIDIA GPU: DART/TensorRT cannot run here.")
    if not host.has_nvidia:
        raise SetupError("No NVIDIA GPU found (nvidia-smi is missing or failed). "
                         "Install the NVIDIA driver first, then re-run.")
    if needs_trt and host.is_jetson:
        say("NOTE: Jetson detected. PyTorch and TensorRT must come from JetPack (not pip); "
            "the setup reuses them via the system packages.")
    if not shutil.which("git"):
        raise SetupError("git is not installed.")
    free = shutil.disk_usage(root).free / 2**30
    if free < MIN_FREE_GIB:
        say(f"WARNING: only {free:.0f} GiB free; setup needs about {MIN_FREE_GIB} GiB "
            "(PyTorch, weights, ONNX files).")
    if host.vram_mib and host.vram_mib < 8 * 1024:
        say(f"WARNING: {host.vram_mib / 1024:.1f} GiB VRAM. Engine building may need ~6-8 GiB; "
            "lower engine.max_classes in config/detection.toml if it runs out of memory.")


# ---- step 2: DART source -------------------------------------------------------------------
def ensure_repo(paths: DetectionPaths) -> None:
    d = paths.dart_dir
    if not (d / ".git").exists():
        d.parent.mkdir(parents=True, exist_ok=True)
        run(["git", "clone", DART_REPO, d])
    head = subprocess.run(["git", "-C", str(d), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    if head != DART_COMMIT:
        say(f"checking out tested DART commit {DART_COMMIT[:10]}")
        run(["git", "-C", d, "fetch", "--quiet", "origin"])
        run(["git", "-C", d, "checkout", "--quiet", DART_COMMIT])
    else:
        say(f"DART source ready ({DART_COMMIT[:10]})")


# ---- step 3: python environment ------------------------------------------------------------
def find_python() -> str:
    """A Python >= 3.11 (DART requires it): this one, or one on PATH."""
    if sys.version_info >= MIN_PYTHON:
        return sys.executable
    for name in ("python3.12", "python3.11", "python3.13", "python3"):
        exe = shutil.which(name)
        if exe:
            out = subprocess.run([exe, "-c", "import sys;print(sys.version_info[:2]>=(3,11))"],
                                 capture_output=True, text=True).stdout.strip()
            if out == "True":
                return exe
    raise SetupError("Python 3.11 or newer is required (DART needs it). Install it and re-run.")


def _pin_fingerprint(host: hardware.HostInfo) -> str:
    text = "|".join([DART_COMMIT, TORCH_SPEC, TORCH_INDEX, TENSORRT_SPEC, host.system, host.machine,
                     str(host.is_jetson)])
    return hashlib.sha1(text.encode()).hexdigest()


def ensure_environment(paths: DetectionPaths, host: hardware.HostInfo, log_file: Path) -> None:
    py = paths.venv_python
    marker = paths.venv_dir / ".setup_done"
    fingerprint = _pin_fingerprint(host)
    if py.exists() and marker.exists() and marker.read_text() == fingerprint:
        say("detection environment ready (.venv-dart)")
        return

    if not py.exists():
        args = [find_python(), "-m", "venv", paths.venv_dir]
        if host.is_jetson:                    # JetPack's torch/TensorRT live in the system packages
            args.append("--system-site-packages")
        run(args)
    pip = [py, "-m", "pip"]
    run(pip + ["install", "--upgrade", "pip"], log_file=log_file)
    if not host.is_jetson:
        run(pip + ["install", TORCH_SPEC, "torchvision", "--index-url", TORCH_INDEX], log_file=log_file)
        run(pip + ["install", TENSORRT_SPEC], log_file=log_file)
    run(pip + ["install", "-e", paths.dart_dir], log_file=log_file)
    marker.write_text(fingerprint)


# ---- step 4: model weights -----------------------------------------------------------------
def ensure_checkpoint(paths: DetectionPaths, cfg: DetectionConfig, token: str | None, log_file: Path) -> None:
    target = paths.checkpoint(cfg)
    if target.is_file() and target.stat().st_size > 0:
        say(f"checkpoint ready ({target.name})")
        return
    if not token and not os.environ.get("HF_TOKEN"):
        raise SetupError(
            f"{target.name} is not downloaded and no Hugging Face token was given.\n"
            f"  1. Accept access to the gated model: https://huggingface.co/{HF_REPO}\n"
            "  2. Create a token (read access): https://huggingface.co/settings/tokens\n"
            "  3. Re-run with:  HF_TOKEN=hf_xxx python setup_detection.py   (or --hf-token hf_xxx)")
    paths.models_dir.mkdir(parents=True, exist_ok=True)
    code = ("from huggingface_hub import hf_hub_download;"
            f"hf_hub_download('{HF_REPO}', '{HF_FILE}', local_dir=r'{paths.models_dir}')")
    run([paths.venv_python, "-c", code], env={"HF_TOKEN": token} if token else None, log_file=log_file)
    downloaded = paths.models_dir / HF_FILE
    if downloaded != target:
        downloaded.replace(target)


# ---- step 5: TensorRT engines --------------------------------------------------------------
def _sample_image(paths: DetectionPaths, cfg: DetectionConfig, given: Path | None, tmp: Path) -> Path:
    """The backbone export needs one image to trace the model and check TensorRT against PyTorch."""
    if given:
        return given
    out = tmp / "sample.jpg"
    code = ("import numpy as np; from PIL import Image; r=np.random.default_rng(0);"
            f"Image.fromarray(r.integers(0,255,({cfg.imgsz},{cfg.imgsz},3),dtype=np.uint8)).save(r'{out}')")
    run([paths.venv_python, "-c", code])
    return out


def build_engines(paths: DetectionPaths, cfg: DetectionConfig, store: EngineStore, *,
                  force: bool, keep_onnx: bool, sample: Path | None, log_file: Path) -> None:
    required = store.required(cfg)
    todo = {k: p for k, p in required.items() if force or k in store.missing(cfg)}
    if not todo:
        say(f"TensorRT engines ready for this GPU ({store.hw_key})")
        return
    store.dir.mkdir(parents=True, exist_ok=True)
    py, dart, ckpt = paths.venv_python, paths.dart_dir, paths.checkpoint(cfg)
    info = {"imgsz": cfg.imgsz, "tensorrt": store.hw_key.rsplit("trt", 1)[-1], "dart_commit": DART_COMMIT}

    with store.workspace() as tmp:
        if "enc_dec" in todo:
            say(f"[engine] encoder-decoder, max_classes={cfg.max_classes} (a few minutes)")
            onnx, built = tmp / "enc_dec.onnx", tmp / "enc_dec.engine"
            run([py, "-m", "sam3.trt.export_enc_dec", "--checkpoint", ckpt, "--output", onnx,
                 "--max-classes", cfg.max_classes, "--imgsz", cfg.imgsz], cwd=dart, log_file=log_file)
            # cwd=tmp on purpose: the ONNX keeps its weights in enc_dec.onnx.data, and DART's
            # build_engine parses the raw bytes (parser.parse(f.read())), so TensorRT looks for
            # that .data file in the CURRENT directory, not next to the .onnx. (`sam3` is still
            # importable from here because DART is installed with `pip install -e`.)
            run([py, "-m", "sam3.trt.build_engine", "--onnx", onnx, "--output", built,
                 "--fp16", "--mixed-precision", "none"], cwd=tmp, log_file=log_file)
            store.publish(built, todo["enc_dec"], {**info, "max_classes": cfg.max_classes})
        if "backbone" in todo:
            say("[engine] ViT-H backbone (a few minutes)")
            image = _sample_image(paths, cfg, sample, tmp)
            onnx, built = tmp / "onnx" / "backbone.onnx", tmp / "backbone.engine"
            onnx.parent.mkdir()
            run([py, "scripts/export_hf_backbone.py", "--image", image, "--imgsz", cfg.imgsz,
                 "--output-onnx", onnx, "--output-engine", built], cwd=dart, log_file=log_file)
            store.publish(built, todo["backbone"], info)
        if keep_onnx:
            for f in tmp.rglob("*.onnx*"):
                keep = paths.models_dir / "onnx"
                keep.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, keep / f.name)


# ---- step 6: prove it works ----------------------------------------------------------------
def selftest(paths: DetectionPaths, log_file: Path) -> None:
    """Load engines + weights + classes and run a synthetic image. Also creates the text cache."""
    run([paths.venv_python, "-m", "pipeline.modules.detection.worker", "--config", paths.config, "selftest"],
        cwd=paths.root, env={"PYTHONPATH": str(paths.root)}, log_file=log_file)