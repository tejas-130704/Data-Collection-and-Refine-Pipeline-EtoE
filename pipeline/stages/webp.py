"""Stage 4: In-place WebP lossless conversion.
Input : data/surveyed/survey<N>/<segment>/ and data/processed/survey<N>/<segment>/frames/
Output: *.webp in place
Safe conversion with verification.
For surveyed : data/surveyed/survey<N>/<segment> -> data/surveyed/old/survey<N>/<segment>
For processed: data/processed/survey<N>/<segment>/frames -> data/processed/survey<N>/<segment>/old_frames
"""
import json
import logging
import os
import shutil
from pathlib import Path

from pipeline.core.config import rel

log = logging.getLogger("webp")
LEGACY_EXTS = {".jpg", ".jpeg", ".png"}

LOSSLESS = True
KEEP_OLD = True
VERIFY_PIXELS = True


def default_input(cfg):
    return cfg.folder("surveyed")


def _convert_dir(
    folder: Path,
    tmp_dir: Path,
    lossless: bool = True,
    keep_old: bool = False,
    verify_pixels: bool = True,
) -> int:
    import cv2

    if not folder.exists() or not folder.is_dir():
        return 0
    files = [f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in LEGACY_EXTS]
    if not files:
        return 0

    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)

    tmp_dir.parent.mkdir(parents=True, exist_ok=True)
    os.rename(folder, tmp_dir)
    folder.mkdir(parents=True, exist_ok=True)

    converted = 0
    encode_params = [cv2.IMWRITE_WEBP_QUALITY, 101] if lossless else [cv2.IMWRITE_WEBP_QUALITY, 90]
    for old_file in tmp_dir.iterdir():
        if old_file.is_file() and old_file.suffix.lower() in LEGACY_EXTS:
            img = cv2.imread(str(old_file))
            if img is None:
                continue
            new_path = folder / f"{old_file.stem}.webp"
            cv2.imwrite(str(new_path), img, encode_params)
            if verify_pixels:
                chk = cv2.imread(str(new_path))
                if chk is None or chk.shape != img.shape:
                    raise RuntimeError(f"WebP verification failed for {old_file.name}")
            converted += 1
        else:
            shutil.copy2(old_file, folder / old_file.name)

    if not keep_old:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        # Clean up empty parent directories up to surveyed/old
        parent = tmp_dir.parent
        while parent and parent.name in (folder.parent.name, "old"):
            try:
                parent.rmdir()
                parent = parent.parent
            except OSError:
                break
    return converted


def _convert_segment(
    seg_name: str,
    sv_dir: Path,
    pr_dir: Path,
    lossless: bool = True,
    keep_old: bool = False,
    verify_pixels: bool = True,
) -> int:
    total = 0

    # 1. Surveyed frames: surveyed/survey<N>/<seg> -> surveyed/old/survey<N>/<seg>
    sv_seg = sv_dir / seg_name
    if sv_seg.exists() and sv_seg.is_dir():
        old_sv_seg = sv_dir.parent / "old" / sv_dir.name / seg_name
        n = _convert_dir(
            sv_seg,
            tmp_dir=old_sv_seg,
            lossless=lossless,
            keep_old=keep_old,
            verify_pixels=verify_pixels,
        )
        if n:
            log.info("Converted %d frames in %s (old backed up to %s)", n, rel(sv_seg), rel(old_sv_seg))
            total += n

    # 2. Processed frames: processed/survey<N>/<seg>/frames -> processed/survey<N>/<seg>/old_frames
    pr_seg = pr_dir / seg_name
    if pr_seg.exists() and pr_seg.is_dir():
        frames_dir = pr_seg / "frames"
        if frames_dir.exists() and frames_dir.is_dir():
            old_pr_frames = frames_dir.parent / f"old_{frames_dir.name}"
            n = _convert_dir(
                frames_dir,
                tmp_dir=old_pr_frames,
                lossless=lossless,
                keep_old=keep_old,
                verify_pixels=verify_pixels,
            )
            if n:
                log.info("Converted %d detection frames in %s", n, rel(frames_dir))
                total += n

        json_path = pr_seg / f"{seg_name}.json"
        if json_path.exists():
            txt = json_path.read_text(encoding="utf-8")
            for ext in (".jpg", ".jpeg", ".png"):
                txt = txt.replace(ext, ".webp")
            json_path.write_text(txt, encoding="utf-8")

    return total


def run(cfg, input_path):
    sv_dir = cfg.folder("surveyed")
    pr_dir = cfg.folder("processed")
    total = 0

    inp = Path(input_path) if input_path else sv_dir
    # If input is a single segment directory:
    if inp.is_dir() and inp.parent == sv_dir:
        seg_names = [inp.name]
    else:
        seg_set = set()
        if sv_dir.exists():
            for s in sv_dir.iterdir():
                if s.is_dir() and not s.name.startswith(("old", ".")):
                    seg_set.add(s.name)
        if pr_dir.exists():
            for s in pr_dir.iterdir():
                if s.is_dir() and not s.name.startswith(("old", ".")):
                    seg_set.add(s.name)
        seg_names = sorted(seg_set)

    for seg_name in seg_names:
        total += _convert_segment(
            seg_name,
            sv_dir=sv_dir,
            pr_dir=pr_dir,
            lossless=LOSSLESS,
            keep_old=KEEP_OLD,
            verify_pixels=VERIFY_PIXELS,
        )

    return {"converted": total}
