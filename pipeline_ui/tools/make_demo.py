"""python -m pipeline_ui.tools.make_demo <dir>   -> <dir>/data + <dir>/root with demo surveys."""
import sys
from pathlib import Path


def touch(p, data=b"x"):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


def seg(base, S, name, ext="webp", processed=True, with_json=True, n=6):
    for i in range(n):
        touch(base / "surveyed" / S / name / f"f{i:04d}.{ext}")
    if processed:
        for i in range(n):
            touch(base / "processed" / S / name / "frames" / f"f{i:04d}.{ext}")
        if with_json:
            touch(base / "processed" / S / name / f"{name}.json", b"{}")


def rec(base, S, r, upto=2, insv="done"):
    if insv:
        touch(base / ("done_insv" if insv == "done" else "ignored/insv") / S / f"{r}.insv")
    if upto >= 0 and insv == "done":
        touch(base / "videos" / S / f"{r}.mp4")
    if upto >= 1:
        touch(base / "gps_tracks" / S / f"{r}.json", b"{}")
    if upto >= 2:
        touch(base / "cleaned_json" / S / f"{r}.json", b"{}")


def main(out):
    out = Path(out)
    base, root = out / "data", out / "root"
    base.mkdir(parents=True, exist_ok=True)
    root.mkdir(parents=True, exist_ok=True)
    # survey1: complete
    S = "survey1"
    for r in ("VID_20260401_0900_00_001", "VID_20260401_0900_00_002"):
        rec(base, S, r)
        for i in (1, 2):
            seg(base, S, f"{r}_{i:03d}")
    # survey2: mixed (failed convert, no GPS, partial detect, partial webp)
    S = "survey2"
    a, b, c, d = ("VID_20260503_0000_00_001", "VID_20260503_0000_00_002", "VID_20260503_0000_00_BAD", "VID_20260503_0000_00_NOGPS")
    rec(base, S, a)
    seg(base, S, f"{a}_001", ext="jpg")
    seg(base, S, f"{a}_002", ext="jpg", with_json=False, n=3)
    rec(base, S, b)
    seg(base, S, f"{b}_001", ext="webp")
    seg(base, S, f"{b}_002", ext="jpg")
    rec(base, S, c, upto=-1, insv="ignored")
    rec(base, S, d, upto=0)
    touch(base / "ignored/noGPS" / S / f"{d}.mp4")
    (base / "videos" / S / f"{d}.mp4").unlink()
    # survey3: up to clean, nothing detected
    S = "survey3"
    r = "VID_20260510_1100_00_001"
    rec(base, S, r)
    for i in (1, 2, 3):
        seg(base, S, f"{r}_{i:03d}", ext="jpg", processed=False)
    # inbox for the Create page (+ one recently modified = 'growing')
    for n in ("VID_20260601_0800_00_001", "VID_20260601_0800_00_002", "VID_20260601_0830_00_BAD", "VID_20260601_0900_00_NOGPS"):
        touch(base / "insv" / f"{n}.insv", b"i" * 2048)
        import os, time
        os.utime(base / "insv" / f"{n}.insv", (time.time() - 3600,) * 2)
    touch(base / "insv" / "VID_20260601_1000_00_COPYING.insv", b"i" * 100)
    print(f"demo ready: --base {base} --root {root}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/pui_demo")
