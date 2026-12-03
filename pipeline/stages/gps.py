"""Stage 1: Data gathering (GPS tracks).
Input : a folder of .mp4 files (or one file). Default: data/videos/survey<N>
Output: data/gps_tracks/survey<N>/*.json
        data/ignored/noGPS/survey<N>/   videos the server has no GPS for
Safe to re-run: videos whose track already exists are skipped.
"""
import logging

import requests

from pipeline.core.config import rel
from pipeline.core.storage import files_in, move, write_bytes
from pipeline.modules.gps_fetch.client import fetch_track
from pipeline.modules.gps_fetch.naming import fallback_name

log = logging.getLogger("gps")


def default_input(cfg):
    return cfg.folder("videos")


def run(cfg, input_path):
    videos = files_in(input_path, "*.mp4")
    if not videos:
        log.warning("No .mp4 files found in %s", input_path)
        return {"ok": 0, "skipped": 0, "no_gps": 0, "errors": 0}

    out_dir = cfg.folder("gps_tracks")
    ok = skipped = no_gps = errors = 0
    for n, mp4 in enumerate(videos, 1):
        name = mp4.stem
        tag = f"[{n}/{len(videos)}] {name}"
        if (out_dir / f"{name}.json").exists():
            log.info("%s SKIP (track already exists)", tag)
            skipped += 1
            continue

        alt = fallback_name(name)
        try:
            data = fetch_track(cfg, name)
            if not data and alt != name:
                log.info("%s not found, trying fallback name %s", tag, alt)
                data = fetch_track(cfg, alt)
        except requests.RequestException as e:
            log.error("%s request error, video left in place: %s", tag, e)
            errors += 1
            continue

        if data:
            write_bytes(out_dir, f"{name}.json", data)
            log.info("%s OK (%d bytes)", tag, len(data))
            ok += 1
        else:
            dest = move(mp4, cfg.folder("ignored/noGPS"))
            log.warning("%s NO GPS -> moved to %s", tag, rel(dest))
            no_gps += 1

    if errors:  # fail the stage so the runner prints the resume command
        raise RuntimeError(f"{errors} request(s) failed (network/server); "
                           f"ok={ok} skipped={skipped} no_gps={no_gps}. Re-run to retry them.")
    return {"ok": ok, "skipped": skipped, "no_gps": no_gps, "errors": errors}
