"""Stage 0: Data conversion.
Input : a folder of .insv files (or one file). Default: data/insv
Output: data/videos/survey<N>/*.mp4
        data/done_insv/survey<N>/      converted .insv
        data/ignored/insv/survey<N>/   failed .insv
"""
import logging
import time

from pipeline.core.config import DATA, rel
from pipeline.core.storage import files_in, move
from pipeline.modules.conversion.converter import convert_one

log = logging.getLogger("convert")


def default_input(cfg):
    return DATA / "insv"


def run(cfg, input_path):
    files = files_in(input_path, "*.insv")
    if not files:
        log.warning("No .insv files found in %s", input_path)
        return {"ok": 0, "failed": 0}

    ok = failed = 0
    for n, insv in enumerate(files, 1):
        tag = f"[{n}/{len(files)}] {insv.name}"
        log.info("%s converting...", tag)
        start = time.time()
        mp4 = convert_one(insv, cfg.folder("videos"))
        if mp4:
            move(insv, cfg.folder("done_insv"))
            log.info("%s OK in %.0fs -> %s", tag, time.time() - start, rel(mp4))
            ok += 1
        else:
            dest = move(insv, cfg.folder("ignored/insv"))
            log.warning("%s FAILED -> moved to %s", tag, rel(dest))
            failed += 1
    return {"ok": ok, "failed": failed}
