"""Runs the chosen stages in order, logs clearly, and prints a resume command on failure.

A stage is any module with:
    default_input(cfg) -> Path           where it reads from when no --input is given
    run(cfg, input_path) -> dict | None  does the work, returns counts like {"ok": 3, "failed": 1}
"""
import logging
import time

from .config import rel

log = logging.getLogger("pipeline")
LINE = "=" * 78


def _fmt(counts: dict) -> str:
    return " ".join(f"{k}={v}" for k, v in counts.items())


def run_pipeline(stages: dict, names: list[str], cfg, first_input=None) -> bool:
    """Run `names` in order. first_input overrides the input of the first stage only;
    every later stage reads the output folder of the one before it. Returns True if none failed."""
    log.info(LINE)
    log.info("SURVEY %d | stages: %s", cfg.survey_no, " -> ".join(names))
    log.info("first input: %s", rel(first_input) if first_input else "(default for that stage)")
    log.info(LINE)

    results = []  # (stage, status, seconds, counts)
    for i, name in enumerate(names, 1):
        stage = stages[name]
        inp = first_input if (i == 1 and first_input) else stage.default_input(cfg)
        log.info("-" * 78)
        log.info("STAGE %d/%d: %s | input: %s", i, len(names), name, rel(inp))
        start = time.time()
        try:
            if not inp.exists():
                if i > 1:
                    log.warning("Input not found (previous stage produced nothing) - skipping")
                    results.append((name, "SKIPPED", 0.0, {}))
                    continue
                raise FileNotFoundError(f"input path not found: {inp}")
            counts = stage.run(cfg, inp) or {}
        except (Exception, KeyboardInterrupt) as e:
            secs = time.time() - start
            log.error("Stage '%s' FAILED after %.1fs: %s", name, secs, str(e) or type(e).__name__)
            log.debug("Traceback", exc_info=True)
            log.error('RESUME WITH: python run.py --all-nodes --start %s --survey %d --input "%s"',
                      name, cfg.survey_no, rel(inp))
            results.append((name, "FAILED", secs, {}))
            break
        secs = time.time() - start
        log.info("Stage '%s' finished in %.1fs | %s", name, secs, _fmt(counts))
        results.append((name, "OK", secs, counts))

    log.info(LINE)
    log.info("SUMMARY (survey %d)", cfg.survey_no)
    for name, status, secs, counts in results:
        log.info("  %-10s %-8s %7.1fs  %s", name, status, secs, _fmt(counts))
    not_run = names[len(results):]
    if not_run:
        log.warning("  not run: %s", ", ".join(not_run))
    log.info(LINE)
    return all(r[1] != "FAILED" for r in results)
