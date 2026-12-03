"""Stage 5: Annotation verification.
Input : data/processed/survey<N>/ (or single segment folder)
Output: data/Clean_processed/survey<N>/
Validates human-in-the-loop annotations from the Annotation Editor.
"""
import logging
from pathlib import Path
from pipeline.core.config import DATA, rel

log = logging.getLogger("annotate")


def default_input(cfg):
    return cfg.folder("processed")


def run(cfg, input_path):
    processed_dir = Path(input_path) if input_path else cfg.folder("processed")
    survey_str = f"survey{cfg.survey_no}"
    clean_dir = DATA / "Clean_processed" / survey_str
    workspace = clean_dir / ".workspace"

    if not processed_dir.exists():
        log.warning("No processed directory found for %s: %s", survey_str, rel(processed_dir))
        return {"ok": 0, "pending": 0}

    # Handle both a single segment input folder or the entire survey folder
    if (processed_dir / f"{processed_dir.name}.json").exists():
        segs = [processed_dir]
    else:
        segs = sorted([
            d for d in processed_dir.iterdir()
            if d.is_dir() and not d.name.startswith((".", "old_")) and (d / f"{d.name}.json").exists()
        ])

    if not segs:
        log.warning("No detected segment outputs found in %s", rel(processed_dir))
        return {"ok": 0, "pending": 0}

    ok = 0
    pending = 0
    for s in segs:
        clean_json = clean_dir / s.name / f"{s.name}.json"
        task_log = workspace / s.name / "task.log"
        if clean_json.exists():
            log.info("[%s] Verified clean annotation in %s", s.name, rel(clean_json))
            ok += 1
        else:
            log.warning("[%s] Pending review in Annotation Editor (http://127.0.0.1:5000/?survey=%d&vid=%s)",
                        s.name, cfg.survey_no, s.name)
            pending += 1

    log.info("Survey %d annotation status: %d completed, %d pending", cfg.survey_no, ok, pending)
    if pending > 0:
        log.info("Open http://127.0.0.1:5000/?survey=%d to review and complete annotations.", cfg.survey_no)
    return {"ok": ok, "pending": pending}
