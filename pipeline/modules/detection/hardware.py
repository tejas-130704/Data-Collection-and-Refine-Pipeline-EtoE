"""What machine are we on? Standard library only (torch/tensorrt are imported lazily).

detect_host()    before install: OS, CPU architecture, NVIDIA GPU via nvidia-smi, Jetson or not.
probe_runtime()  after install, inside the detection venv: the authoritative GPU / CUDA /
                 TensorRT values used to name engine files.
"""
from __future__ import annotations

import json
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class HostInfo:
    system: str                 # "linux" | "windows" | "darwin"
    machine: str                # "x86_64" | "aarch64" ...
    is_jetson: bool
    gpu_name: str | None
    vram_mib: int | None
    driver: str | None

    @property
    def has_nvidia(self) -> bool:
        return self.gpu_name is not None or self.is_jetson

    def describe(self) -> str:
        gpu = self.gpu_name or ("Jetson (integrated GPU)" if self.is_jetson else "no NVIDIA GPU found")
        vram = f", {self.vram_mib / 1024:.1f} GiB" if self.vram_mib else ""
        return f"{self.system}/{self.machine}, {gpu}{vram}"


def detect_host() -> HostInfo:
    system = {"win32": "windows", "darwin": "darwin"}.get(sys.platform, "linux")
    machine = platform.machine().lower()
    if machine in ("amd64", "x64"):
        machine = "x86_64"
    if machine == "arm64" and system == "linux":
        machine = "aarch64"
    jetson = Path("/etc/nv_tegra_release").exists()

    gpu = vram = driver = None
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total,driver_version",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=20, check=True).stdout
            name, mem, driver = [p.strip() for p in out.splitlines()[0].split(",")]
            gpu, vram = name, int(float(mem))
        except (subprocess.SubprocessError, OSError, ValueError, IndexError):
            pass
    return HostInfo(system, machine, jetson, gpu, vram, driver)


def probe_runtime() -> dict:
    """Run INSIDE the detection venv. Returns versions and the GPU actually seen by torch."""
    info: dict = {"python": sys.version.split()[0], "torch": None, "cuda": None,
                  "cuda_available": False, "gpu": None, "compute_capability": None,
                  "vram_mib": None, "tensorrt": None}
    try:
        import torch
        info["torch"], info["cuda"] = torch.__version__, torch.version.cuda
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            info.update(cuda_available=True, gpu=props.name,
                        compute_capability=f"{props.major}{props.minor}",
                        vram_mib=int(props.total_memory / 2**20))
    except ImportError:
        pass
    try:
        import tensorrt
        info["tensorrt"] = tensorrt.__version__
    except ImportError:
        pass
    return info


def probe_in_venv(venv_python: Path, project_root: Path) -> dict:
    """Ask the detection venv what hardware/software it sees."""
    code = ("import json; from pipeline.modules.detection.hardware import probe_runtime; "
            "print('PROBE ' + json.dumps(probe_runtime()))")
    out = subprocess.run([str(venv_python), "-c", code], cwd=project_root,
                         capture_output=True, text=True, timeout=300)
    for line in out.stdout.splitlines():
        if line.startswith("PROBE "):
            return json.loads(line[6:])
    raise RuntimeError(f"could not probe the detection environment:\n{out.stderr[-800:]}")


def hardware_key(probe: dict) -> str:
    """Engines only work on the same GPU architecture + TensorRT version, so name them by it."""
    if not probe.get("cuda_available") or not probe.get("tensorrt"):
        raise RuntimeError("CUDA GPU and TensorRT are both required to name TensorRT engines")
    gpu = re.sub(r"[^A-Za-z0-9]+", "_", probe["gpu"]).strip("_")
    return f"{gpu}_sm{probe['compute_capability']}_trt{probe['tensorrt']}"
