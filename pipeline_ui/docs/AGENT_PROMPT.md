# Agent Prompt: Survey Pipeline Control UI

You are a senior systems engineer (30 years of experience in optimised, fault-tolerant systems). Implement the module described in `IMPLEMENTATION_PLAN.md` (read it fully first; it is the spec). Work milestone by milestone (M1 to M5). Do not skip ahead. After each milestone, run the tests, and report in 10 lines or fewer.

## Context

Existing project (read the repo before writing anything):

```
run.py, setup_detection.py, fetch_gps.py, clean_gps.py, .env, config/detection.toml
pipeline/core/{config,storage,survey,log,runner}.py
pipeline/stages/{convert,gps,gps_clean,detect,webp,annotate}.py   (registry in __init__.py)
pipeline/modules/{conversion,gps_fetch,gps_clean,detection}/...
data/{insv,videos,done_insv,ignored/{insv,noGPS},gps_tracks,cleaned_json,surveyed,processed,Clean_processed}/survey<N>/
logs/survey<N>/
```

Real layout: `surveyed/survey<n>/VID_XXXXXXXX_XXXX_XX/` (frames directly inside) and `processed/survey<n>/VID_.../frames/` + `VID_....json`.
Terms: survey = `survey<n>`; segment = `VID_XXXXXXXX_XXXX_XX...`.

Phases: 0 convert (.insv to .mp4), 1 GPS fetch, 2 GPS clean + frames, 3 SAM3 detection, 4 webp conversion (new).

## Task

Build a standalone Flask Blueprint module `pipeline_ui` (plus small additive pipeline changes) that lets an admin operate the pipeline end to end: list surveys and segments with phase status, create a new survey, run any phase with a parameter form, reprocess, resume (from start / where it stopped), delete with trash, and watch live job logs. Authorization is a no-op `admin_required` hook only.

## Hard rules

1. **Read first.** Explore the repo and `config/detection.toml`. Answer plan section 16 from the code. Where the code contradicts the plan, follow the code and note the deviation in `docs/DEVIATIONS.md`.
2. **Additive only.** Do not change existing stage signatures. Existing CLI usage and the `RESUME WITH` line must keep working. New behaviour comes through `--phases`, `--only`, `--force`, `--param k=v`.
3. **Single writer.** Only the pipeline process writes `survey.json` and `events.jsonl` (via `Recorder`). Flask only reads them and writes job request files.
4. **Disk is the truth.** The Scanner determines done/not-done. Logs supply history and error reasons.
5. **Atomic everything.** Temp file + `os.replace` for JSON. Append-only JSONL. Renames for swaps. A crash at any point must leave a recoverable state.
6. **Detached jobs.** Flask restart must not kill a running job; recover through `job.json` + pid + heartbeat. One job at a time (GPU), per-survey lock, dedup of identical submissions.
7. **Performance.** ThreadPool for I/O (GPS fetch, scanning, moves), ProcessPool for CPU (frame work, webp), serial GPU detection with a prefetch thread and a writer thread. Scanner uses `os.scandir`, cached by folder mtime. State endpoints use ETag/304. No recursive glob on hot paths. Measure and report numbers; do not guess.
8. **Safety.** Client input is only survey/segment names validated by regex, resolved against `BASE_DIR`; reject traversal. Delete = move to trash (with TTL), never `rmtree` directly. Raw insv are not deleted unless explicitly requested. Never delete `old_<name>` webp folders until verification passes.
9. **No build step for the UI.** Vanilla ES modules and CSS. Generic form renderer driven by the `/phases` registry (new phase = new registry entry only).
10. **Keep it integrable.** `create_blueprint(base_dir, pipeline_root, url_prefix="/pipeline", auth_hook=None)`, no globals, no editor imports, its own static folder.
11. Do not add dependencies other than Pillow (webp), Flask, and a file-lock library only if truly needed. Pin versions in requirements.
12. No placeholder code or TODOs in delivered paths. If something cannot be completed, say exactly what and why.

## Key behaviours that must be exactly right

**Status colours:** grey = not touched, yellow = running (pulse), hatched yellow = incomplete (stopped midway), green = done, red = failed, green + amber dot = outdated. Roll-up priority: red > yellow > hatched > green > grey. A unit that failed an earlier phase is not expected in later phases.

**Phase range rule (server + UI):** the selection is one continuous range. Ticking k and k+2 auto-selects k+1. If the first selected phase lacks inputs, extend backward to the earliest missing phase (locked, labelled "required"). If later phases already exist, warn and offer "include them". Delete: selecting phase k auto-selects every later phase.

**Unit rules:** phases 0, 1, 2 work on the whole recording; selecting a segment with a phase ≤ 2 upgrades to the recording (preview says so), and old segment folders of that recording are trashed before re-running phase 2. Phases 3 and 4 work per segment.

**Reprocess:** clear outputs of chosen phases for each selected unit (to trash), then run; finished units outside the selection untouched.
**Resume from start:** whole survey, clean slate for phases not done. **Resume where it stopped:** only failed/incomplete/pending units restart from their beginning of that phase and overwrite partial output; done units are skipped; later phases continue.

**Insv rescheduling:** locate each insv in `insv/` → `ignored/insv/survey<N>/` → `done_insv/survey<N>/` (first match wins, logged), move it into the inbox, convert only the selected names; missing everywhere = plan blocked with the name; a growing file blocks Create.

**Create survey page:** list inbox insv (name, size, flags), editable digits-only survey number defaulting to next free, all phases ticked by default with the range rule, start at k > 0 blocked if inputs are missing.

**Preview first:** every Reprocess/Resume/Delete/Create/Single run calls `POST /plan` and shows steps, file counts, overwritten counts and warnings. `POST /execute` re-plans on the server and rejects a stale hash (409).

**webp stage:** per segment, for surveyed folder and processed `frames/`: convert to `<target>.__webp_tmp`, lossless (`lossless=True, method=4`), keep EXIF/ICC/alpha/mtime, copy non-image files, verify count + every image opens + optional pixel equality, swap with `old_<target>`, rewrite JSON `frame` names to `.webp` (backup first), delete `old_` only after all checks (or trash if `keep_old`). Crash-safe via a journal; re-running resumes. Add `.webp` to the detection `image_extensions` and any frame globs. Disk-space pre-check. `old_*` and `*.__webp_tmp` folders are never listed as segments, but are shown as warnings.

**Logs:** `run_start` records the insv list at start (names and sizes); each insv gets success/failure; every unit per phase gets start/done/failed with error text; runs store phases, mode, and parameters used.

## Deliverables (milestones)

- **M1** Pipeline foundation: `pipeline/core/recorder.py`, per-unit stage results, runner integration, `run.py` flags, `webp` stage + module + config, tests (including crash injection in the swap).
- **M2** `pipeline_ui` core: phases registry, scanner, state merge/bootstrap for old surveys (6, 7), read-only API, survey list UI with chips.
- **M3** Jobstore, scheduler, heartbeat/recovery, cancel, create-survey page, phase forms, survey page with live log.
- **M4** Planner, reprocess, resume (both), delete + trash + restore, insv locator, all edge cases from plan section 12.
- **M5** Performance pass with measured numbers, docs (`pipeline_ui/README.md`: run, config, API, state-file schema, integration), final cleanup.

## Tests to deliver

Planner matrix (gaps, backward extension, upgrades, forward warning), scanner fixtures, roll-up colours, insv locator, param validation, path traversal, webp crash-injection at every swap step, fake `run.py` for queue/dedup/cancel/heartbeat/Flask-restart recovery, Flask test client API tests, a Playwright smoke test (create → run → green; failure → red → resume). Load check: 5,000 segments × 300 frames lists in under 300 ms warm.

## Output format (token-efficient)

- Return only new/changed files, with paths. No re-printing unchanged files.
- Per milestone: what was done, test results, measured numbers, deviations. Max 15 lines.
- Ask a question only if blocked and the repo cannot answer it; otherwise decide, and record the decision in `docs/DEVIATIONS.md`.

Start now: read the repo, write `docs/DEVIATIONS.md` with your answers to plan section 16, then begin M1.
