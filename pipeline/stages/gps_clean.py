"""Stage 2: GPS cleaning + video frame mapping.
Input : a folder of raw GPS .json files (or one file). Default: data/gps_tracks/survey<N>
        The matching videos are read from data/videos/survey<N> (same file name as the json).
Output: data/surveyed/survey<N>/<recording>_segment_<k>/frame_000000.jpg ...
        data/cleaned_json/survey<N>/<recording>_segment_<k>.json
Safe to re-run: a recording that is fully finished (segment json finalized and its frame
folder present) is skipped. To redo one, delete its files in cleaned_json and surveyed.
The cleaning/mapping logic itself lives in pipeline/modules/gps_clean/ and is unchanged.
"""
import logging
from pathlib import Path

from pipeline.core.config import rel
from pipeline.core.storage import files_in

log = logging.getLogger("gps_clean")

# Same defaults as the original script's command-line options
MAX_SPEED_MPS = None          # None = cleaner's own default (Config.max_speed_mps)
SKIP_VIDEO_SECONDS = 2.5
LEADING_GPS_COORDINATES = 0
SOURCE_FPS = None


def default_input(cfg):
    return cfg.folder("gps_tracks")


def _rmdir_if_empty(*folders: Path) -> None:
    for folder in folders:
        try:
            folder.rmdir()
        except OSError:
            pass


def run(cfg, input_path):
    # Imported here so the other stages still work if OpenCV is not installed.
    from pipeline.modules.gps_clean import clean_and_map as cm
    from pipeline.modules.gps_clean.cleaner import Config

    jsons = [p for p in files_in(input_path, "*.json") if cm.is_raw_recording_json(p)]
    if not jsons:
        log.warning("No raw GPS .json files found in %s", input_path)
        return {"ok": 0, "skipped": 0, "no_video": 0, "failed": 0}

    video_dir = cfg.folder("videos")
    segments_dir = cfg.folder("cleaned_json")
    output_dir = cfg.folder("surveyed")
    staging_dir = cfg.folder("staging")
    clean_cfg = Config() if MAX_SPEED_MPS is None else Config(max_speed_mps=MAX_SPEED_MPS)
    mapper = cm.get_mapper()

    def finished(stem: str) -> bool:
        segs = cm.find_existing_segment_jsons(stem, segments_dir)
        return bool(segs) and all(
            (output_dir / s.stem).is_dir()
            and mapper.load_recording(s)[1].get(mapper.INITIAL_GPS_REMOVED_KEY) is True
            for s in segs
        )

    ok = skipped = no_video = failed = 0
    for n, json_path in enumerate(jsons, 1):
        stem = json_path.stem
        tag = f"[{n}/{len(jsons)}] {stem}"
        if finished(stem):
            log.info("%s SKIP (already processed)", tag)
            skipped += 1
            continue
        try:
            cm.find_recording_video(json_path, video_dir)
        except FileNotFoundError:
            log.warning("%s NO VIDEO in %s - skipped", tag, rel(video_dir))
            no_video += 1
            continue

        log.info("%s cleaning GPS and mapping frames...", tag)
        try:
            r = cm.process_one_recording(
                json_path,
                video_dir=video_dir,
                segments_dir=segments_dir,
                output_dir=output_dir,
                staging_dir=staging_dir,
                clean_cfg=clean_cfg,
                skip_video_seconds=SKIP_VIDEO_SECONDS,
                leading_n=LEADING_GPS_COORDINATES,
                source_fps=SOURCE_FPS,
                keep_staging=False,
            )
        except Exception as e:  # one bad recording must not stop the others
            log.error("%s FAILED: %s", tag, e)
            log.debug("Traceback", exc_info=True)
            failed += 1
            continue

        per_segment = ", ".join(f"{k}={v}" for k, v in r["segment_frames"].items())
        reused = " (reused existing cleaned json)" if r["clean_skipped"] else ""
        log.info("%s OK: %d segment(s), %d frames mapped -> %s%s",
                 tag, r["segments"], r["mapped_full"], per_segment, reused)
        ok += 1

    _rmdir_if_empty(staging_dir, staging_dir.parent)  # temp folder: leave nothing behind
    if failed:
        raise RuntimeError(f"{failed} recording(s) failed (ok={ok} skipped={skipped} "
                           f"no_video={no_video}). See errors above; re-run to retry them.")
    return {"ok": ok, "skipped": skipped, "no_video": no_video, "failed": failed}
