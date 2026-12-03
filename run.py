"""Pipeline entry point. Supports both CLI modes and UI runner contract."""
import argparse
import json
import logging
import os
import sys
import threading
import time
from pathlib import Path

from pipeline.core import log as logsetup
from pipeline.core import survey
from pipeline.core.config import DATA, ROOT, load, rel
from pipeline.core.runner import run_pipeline
from pipeline.stages import STAGES

PHASE_MAP = {
    0: "convert",
    1: "gps",
    2: "gps_clean",
    3: "detect",
    4: "webp",
    5: "annotate",
}
REV_PHASE_MAP = {v: k for k, v in PHASE_MAP.items()}


def run_ui_mode(args):
    """Execute pipeline according to the UI runner contract."""
    survey_no = int(args.survey)
    cfg = load(survey_no)
    log_dir = ROOT / "logs" / f"survey{survey_no}"
    log_dir.mkdir(parents=True, exist_ok=True)
    logfile = logsetup.setup(survey_no)
    log = logging.getLogger("pipeline")

    job_dir = Path(os.environ.get("PIPELINE_JOB_DIR", str(log_dir)))
    job_dir.mkdir(parents=True, exist_ok=True)

    # Background heartbeat
    stop_heartbeat = threading.Event()

    def _beat():
        while not stop_heartbeat.is_set():
            try:
                (job_dir / "heartbeat").write_text(str(time.time()), encoding="utf-8")
            except Exception:
                pass
            stop_heartbeat.wait(2.0)

    hb_thread = threading.Thread(target=_beat, daemon=True)
    hb_thread.start()

    phases = [int(x) for x in args.phases.split(",") if x.strip()]
    only = {}
    for o in args.only or []:
        k, sep, v = o.partition("=")
        if sep:
            only[int(k)] = [x.strip() for x in v.split(",") if x.strip()]

    params = {}
    for p in args.param or []:
        k, sep, v = p.partition("=")
        if sep and "." in k:
            ph_str, subk = k.split(".", 1)
            params.setdefault(int(ph_str), {})[subk] = v

    ov_path = log_dir / "survey.json"
    try:
        ov = json.loads(ov_path.read_text(encoding="utf-8")) if ov_path.exists() else {
            "schema": 1, "survey": f"survey{survey_no}", "recordings": {}, "segments": {}, "runs": []
        }
    except Exception:
        ov = {"schema": 1, "survey": f"survey{survey_no}", "recordings": {}, "segments": {}, "runs": []}

    run_meta = {"id": f"r{len(ov.get('runs', [])) + 1}", "phases": phases, "started": time.time(), "result": "running"}
    ov.setdefault("runs", []).append(run_meta)

    def save_ov():
        tmp = ov_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(ov, indent=2), encoding="utf-8")
        os.replace(tmp, ov_path)

    def ev(t, **k):
        try:
            with open(log_dir / "events.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": time.time(), "run": run_meta["id"], "type": t, **k}) + "\n")
        except Exception:
            pass

    def setst(kind, name, p, status, err=None):
        d = ov.setdefault(kind, {}).setdefault(name, {"phases": {}})
        entry = {"status": status}
        if err:
            entry["error"] = str(err)
        d["phases"][str(p)] = entry
        save_ov()

    ev("run_start", phases=phases, only=only)
    save_ov()

    overall_ok = True
    try:
        for p in phases:
            stage_name = PHASE_MAP.get(p)
            if not stage_name or stage_name not in STAGES:
                raise ValueError(f"Unknown phase {p}")

            stage = STAGES[stage_name]
            ev("phase_start", phase=p)
            log.info("Starting Phase %d (%s)...", p, stage_name)

            toks = only.get(p)
            # Configure phase-specific parameters
            if p == 2:
                from pipeline.stages import gps_clean
                p_params = params.get(2, {})
                if "max_speed" in p_params:
                    gps_clean.MAX_SPEED_MPS = float(p_params["max_speed"])
                if "skip_seconds" in p_params:
                    gps_clean.SKIP_VIDEO_SECONDS = float(p_params["skip_seconds"])
                if "leading_points" in p_params:
                    gps_clean.LEADING_GPS_COORDINATES = int(p_params["leading_points"])
                if "fps" in p_params and p_params["fps"] not in ("", "null", "none"):
                    gps_clean.SOURCE_FPS = float(p_params["fps"])
            elif p == 4:
                from pipeline.stages import webp
                p_params = params.get(4, {})
                if "lossless" in p_params:
                    webp.LOSSLESS = str(p_params["lossless"]).lower() in ("1", "true", "yes", "on")
                if "keep_old" in p_params:
                    webp.KEEP_OLD = str(p_params["keep_old"]).lower() in ("1", "true", "yes", "on")
                if "verify_pixels" in p_params:
                    webp.VERIFY_PIXELS = str(p_params["verify_pixels"]).lower() in ("1", "true", "yes", "on")

            kind = "recordings" if p <= 2 else "segments"
            units = toks if toks is not None else []

            # If units are not explicitly specified via --only, run on stage default folder
            if not units:
                inp = stage.default_input(cfg)
                res = stage.run(cfg, inp)
                log.info("Phase %d (%s) finished: %s", p, stage_name, res)
            else:
                for u in units:
                    clean_u = u[4:] if u.startswith("rec:") else u
                    setst(kind, clean_u, p, "running")
                    ev("unit_start", phase=p, unit=clean_u)
                    try:
                        if p == 0:
                            inp = DATA / "insv" / f"{clean_u}.insv"
                            if not inp.exists():
                                inp = cfg.folder("done_insv") / f"{clean_u}.insv"
                            stage.run(cfg, inp)
                        elif p == 1:
                            inp = cfg.folder("videos") / f"{clean_u}.mp4"
                            stage.run(cfg, inp)
                        elif p == 2:
                            inp = cfg.folder("gps_tracks") / f"{clean_u}.json"
                            stage.run(cfg, inp)
                        elif p == 3:
                            inp = cfg.folder("surveyed") / clean_u
                            stage.run(cfg, inp)
                        elif p == 4:
                            inp = cfg.folder("surveyed") / clean_u
                            stage.run(cfg, inp)
                        elif p == 5:
                            inp = cfg.folder("processed") / clean_u
                            stage.run(cfg, inp)
                        setst(kind, clean_u, p, "done")
                        ev("unit_done", phase=p, unit=clean_u)
                    except Exception as ex:
                        setst(kind, clean_u, p, "failed", str(ex))
                        ev("unit_failed", phase=p, unit=clean_u, level="error", msg=str(ex))
                        log.error("Phase %d unit '%s' FAILED: %s", p, clean_u, ex, exc_info=True)
                        raise

            ev("phase_end", phase=p)

    except Exception as e:
        overall_ok = False
        log.error("Pipeline run failed: %s", e, exc_info=True)
        run_meta.update(ended=time.time(), result="failed", error=str(e))
    else:
        run_meta.update(ended=time.time(), result="ok")

    stop_heartbeat.set()
    ev("run_end")
    save_ov()
    log.info("Full log: %s", logfile)
    sys.exit(0 if overall_ok else 1)


def main():
    # If launched by pipeline_ui with --phases
    if "--phases" in sys.argv:
        ap = argparse.ArgumentParser(description="Pipeline runner (UI mode)")
        ap.add_argument("--survey", required=True)
        ap.add_argument("--phases", required=True)
        ap.add_argument("--only", action="append", default=[])
        ap.add_argument("--force", action="store_true")
        ap.add_argument("--param", action="append", default=[])
        ap.add_argument("--base", default=None)
        ap.add_argument("--root", default=None)
        args, _ = ap.parse_known_args()
        return run_ui_mode(args)

    # Standard CLI mode
    names = list(STAGES)
    p = argparse.ArgumentParser(
        description=f"Survey pipeline. Stages in order: {' -> '.join(names)}",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""examples:
  python run.py --all-nodes                                  new survey, every stage
  python run.py --all-nodes --same-survey                    current survey, every stage
  python run.py --all-nodes --start gps --survey 7           resume from 'gps' to the end
  python run.py --all-nodes --start gps --survey 7 --input data/videos/survey7
  python run.py --single-node gps --survey 7                 only 'gps'
""")
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--all-nodes", action="store_true", help="run from --start (default: first stage) to the last stage")
    mode.add_argument("--single-node", metavar="STAGE", choices=names, help=f"run only this stage: {names}")
    p.add_argument("--start", choices=names, help="with --all-nodes: stage to start from (resume point)")
    p.add_argument("--survey", type=int, help="survey number for this run (.env is not changed)")
    p.add_argument("--input", type=Path, help="input file/folder for the FIRST stage that runs (default: that stage's default)")
    p.add_argument("--same-survey", action="store_true", help="fresh run only: do not bump SURVEY_NO")
    args = p.parse_args()

    if args.start and not args.all_nodes:
        p.error("--start can only be used with --all-nodes")
    if args.same_survey and args.survey is not None:
        p.error("use either --survey or --same-survey, not both")

    selected = names[names.index(args.start or names[0]):] if args.all_nodes else [args.single_node]

    # A fresh full run starts a new survey
    fresh = args.all_nodes and selected[0] == names[0] and args.survey is None and not args.same_survey
    old_no = load().survey_no
    if fresh:
        survey.bump()

    cfg = load(args.survey)
    logfile = logsetup.setup(cfg.survey_no)
    if fresh:
        logging.getLogger("survey").info("New survey: %d -> %d (.env updated)", old_no, cfg.survey_no)

    ok = run_pipeline(STAGES, selected, cfg, args.input)
    logging.getLogger("pipeline").info("Full log: %s", logfile)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
