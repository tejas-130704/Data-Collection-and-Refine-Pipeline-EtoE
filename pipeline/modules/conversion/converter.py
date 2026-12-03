"""Core logic: convert ONE .insv to .mp4 with the Insta360 SDK binary."""
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path

from pipeline.core.config import CONVERTER

log = logging.getLogger("convert")


def convert_one(insv: Path, out_dir: Path) -> Path | None:
    """Returns the mp4 path in out_dir, or None on failure.
    Works in a temp folder, so a failed run leaves no partial files behind."""
    if not CONVERTER.exists():
        raise FileNotFoundError(f"Converter not found: {CONVERTER}")

    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([str(CONVERTER), "-inputs", str(insv), "-output", tmp + "/"],
                           capture_output=True, text=True)
        log.debug("converter output for %s:\n%s%s", insv.name, r.stdout, r.stderr)  # file log only
        mp4 = Path(tmp) / f"{insv.stem}.mp4"
        if r.returncode != 0 or not mp4.exists() or mp4.stat().st_size == 0:
            log.warning("converter exit code=%s, mp4 %s", r.returncode,
                        "missing or empty" if not mp4.exists() or mp4.stat().st_size == 0 else "ok")
            return None
        out_dir.mkdir(parents=True, exist_ok=True)
        return Path(shutil.move(str(mp4), out_dir / mp4.name))
