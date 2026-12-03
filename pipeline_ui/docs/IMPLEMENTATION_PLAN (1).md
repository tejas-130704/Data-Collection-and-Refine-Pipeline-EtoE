# Survey Pipeline Control UI: Implementation Plan

Scope: a standalone Flask module (blueprint) to run, monitor, resume, reprocess and delete survey pipeline work end to end. Auth is a no-op hook. Built to be mounted into the annotation editor backend later.

---

## 0. Decisions locked from the discussion

| Topic | Decision |
|---|---|
| Terms | survey = `survey<n>`; segment = `VID_XXXXXXXX_XXXX_XX` |
| Layout | `surveyed/survey<n>/<segment>/` (frames directly inside); `processed/survey<n>/<segment>/frames/` + `<segment>.json` |
| Colours | grey = not touched, yellow = running, **red = failed**, green = complete. "Incomplete, not running" = hatched yellow (stopped midway) |
| Module | separate package now, mountable into the editor later (`create_blueprint(...)`) |
| Perf | process pools for CPU work, thread pools for I/O, one GPU job at a time |
| Delete | trash folder with undo window |
| Phases | 0 convert, 1 gps, 2 clean, 3 detect, 4 webp |

---

## 1. Architecture

```
Browser (vanilla JS / small SPA, polls every 2s)
   │ REST
Flask Blueprint /pipeline  (read state, validate, enqueue; NEVER does heavy work)
   │ writes job files            ▲ reads
Scheduler thread (in Flask) ──► detached subprocess: python run.py ... ──► writes survey.json + events.jsonl
                                     │
                                     └─ stages use ProcessPool / ThreadPool internally
```

Principles:
1. **Single writer.** Only the pipeline process (Recorder) writes `survey.json` / `events.jsonl`. Flask only reads them and writes job request files. No write races.
2. **Disk is the final truth.** A Scanner derives file-level status from the folders. Logs add history and failure reasons. If they disagree, disk wins for done/not-done; the log explains failures.
3. **Detached jobs.** `subprocess.Popen(start_new_session=True)`, so a Flask restart never kills a run. On startup Flask re-attaches via `job.json` (pid + heartbeat).
4. **Everything atomic.** JSON writes use temp file + `os.replace`. Events are appended with a single `write()` per line, `fsync` on phase boundaries.
5. **Idempotent phases.** Each phase can be re-run on a file safely. Reprocess = clear outputs of that unit, then run.

---

## 2. Package layout

```
pipeline_ui/
├── __init__.py              create_blueprint(base_dir, pipeline_root, auth_hook=None)
├── app.py                   standalone dev app (python -m pipeline_ui.app)
├── auth.py                  admin_required (no-op now)
├── settings.py              BASE_DIR, PIPELINE_ROOT, TRASH_DIR, poll/heartbeat constants
├── api/
│   ├── surveys.py           list, detail, scan, segments
│   ├── actions.py           plan (dry-run) + execute: reprocess / resume / delete / create / single-phase
│   ├── jobs.py              queue, current job, cancel, log tail
│   └── insv.py              inbox listing + checks
├── core/
│   ├── phases.py            PHASES registry: id, name, unit type, inputs, outputs, param schema
│   ├── scanner.py           disk -> per-unit per-phase status (fast, cached)
│   ├── state.py             read survey.json / events.jsonl, merge with scanner
│   ├── planner.py           phase range rule, dependency expansion, dry-run plan
│   ├── jobstore.py          job files, queue, pid/heartbeat, recovery
│   ├── scheduler.py         single-flight worker thread, launches run.py
│   ├── cleaner.py           clear outputs of unit+phase (to trash), orphan removal
│   ├── trash.py             move to trash, list, restore, purge after TTL
│   └── insv_locator.py      inbox -> ignored/insv -> done_insv lookup + move back
├── static/ (index.html, survey.html, create.html, app.js, api.js, style.css)
└── tests/
```

Pipeline-side additions (small, additive) live in `pipeline/core/recorder.py`, `pipeline/stages/webp.py`, `pipeline/modules/webp/`, plus `run.py` flags.

---

## 3. Data model

### 3.1 `logs/survey<N>/survey.json` (current picture, rewritten atomically)

```json
{
  "schema": 1,
  "survey": "survey3",
  "created_at": "...",
  "insv": {
    "started_with": ["VID_..._00_001.insv", "..."],
    "files": {
      "VID_..._001.insv": {
        "location": "done_insv|ignored|inbox",
        "convert": {"status": "done|failed|pending", "error": null, "at": "..."}
      }
    }
  },
  "recordings": {
    "VID_20260503_0000_00": {
      "video": "VID_....mp4",
      "phases": {
        "0": {"status": "done", "at": "...", "run": "r12"},
        "1": {"status": "failed", "error": "API 504", "at": "...", "run": "r12"},
        "2": {"status": "pending"}
      },
      "segments": ["VID_..._001_001", "..."]
    }
  },
  "segments": {
    "VID_..._001_001": {
      "recording": "VID_...",
      "phases": {"2": {"status": "done"}, "3": {"status": "running", "progress": [120, 800]}, "4": {"status": "pending"}},
      "outdated": {"4": true}
    }
  },
  "runs": [{"id": "r12", "job": "j-...", "phases": [1,2,3], "params": {}, "mode": "reprocess|resume|create|single", "started": "...", "ended": "...", "result": "ok|failed|cancelled|interrupted"}]
}
```

### 3.2 `logs/survey<N>/events.jsonl` (append-only history)

One line per event: `{ts, run, level, type, phase, unit, msg, data}`. Types: `run_start`, `phase_start`, `unit_start`, `unit_done`, `unit_failed`, `unit_skipped`, `progress`, `phase_end`, `run_end`, `insv_moved`, `cleanup`.
`run_start` records the insv list at start (names + sizes). `unit_done/failed` records success/failure per insv file, so failed files can be rescheduled individually.

### 3.3 Job files `jobs/<job_id>/`

`job.json` (request: survey, units, phases, mode, params, status, pid, pgid, started, heartbeat, exit_code), `stdout.log`. Queue = `jobs/queue/<seq>-<job_id>` markers. Status: `queued | running | done | failed | cancelled | interrupted`.

### 3.4 Status vocabulary (per unit per phase)

`pending` (grey), `running` (yellow, pulse), `incomplete` (hatched yellow), `failed` (red), `done` (green), `outdated` (green with amber dot: output exists but an earlier phase was redone later).

**Roll-up** (survey / recording / phase chip):
red if any unit failed → yellow if any running → hatched yellow if some done and some not → green if all expected units done → grey if none touched.
A unit whose earlier phase failed is not "expected" in later phases (shown dimmed), and its later phases are `pending`.

---

## 4. Scanner (disk truth) and performance

Per phase, a unit is **done** when:

| Phase | Unit | Done when |
|---|---|---|
| 0 | insv file | mp4 exists in `videos/survey<N>` (size > 0) and insv is in `done_insv` (or insv in `ignored/insv` = failed) |
| 1 | recording (video) | json in `gps_tracks/survey<N>`; video in `ignored/noGPS` = failed |
| 2 | recording | `cleaned_json` file exists and ≥1 segment folder under `surveyed/survey<N>/` for it |
| 3 | segment | `processed/survey<N>/<seg>/<seg>.json` exists and `frames/` frame count == source frame count |
| 4 | segment | no jpg/jpeg/png left in `surveyed/.../<seg>/` and `processed/.../<seg>/frames/`, no `old_*` folder, JSON `frame` names end `.webp` |

Rules:
- Scanning uses `os.scandir` only (no recursive `glob`), parallelised with a `ThreadPoolExecutor` across segments.
- Cache keyed by `(path, mtime_ns)` of each segment folder. Survey list endpoint returns cached roll-up in well under 100 ms; segment detail rescans only changed folders.
- Frame counts are cheap (`scandir` count). Never open images in the scanner.
- Ignore any folder starting with `old_`, `.`, or ending `.__webp_tmp` when listing segments. Surface them as a warning ("leftover from interrupted webp").
- Old surveys without `survey.json`: **bootstrap** it from folders (recordings from `videos/`, segments from `surveyed/`), mark history as "reconstructed".
- Recording → segments mapping comes from `survey.json`, falling back to name prefix `VID_<date>_<time>_<n>` of the segment.

---

## 5. Phase registry and parameter forms

`core/phases.py` holds one `PhaseSpec` per phase:

```python
PhaseSpec(id=2, key="clean", label="GPS Clean", unit="recording",
          inputs=[...], outputs=[...], depends_on=[1],
          params=[Param(name="max_speed", label="Max speed (m/s)", type="float", default=..., min=..., max=...), ...])
```

Param types: `text, int, float, bool, select, multiselect, units` (units = checkbox list of files/segments the phase can act on, filled from the scanner). The form renderer in JS is generic. Server validates every value against the spec and stores them in the run record. Forms are dynamic, so a new phase needs only a registry entry.

Starting defaults (confirm against the real stage signatures when reading the repo):
- convert: units (insv names)
- gps: units (videos)
- clean: max_speed, skip_seconds, leading_points, fps, keep_staging, units (recordings)
- detect: classes (multiselect from `config/detection.toml`), units (segments)
- webp: lossless (bool, default true), keep_old (bool, default false), verify_pixels (bool, default true), units (segments)

Pipeline side receives them as `--param key=value` (repeatable), `--only name1,name2`, `--force`. Params go through the settings object, so stage signatures stay unchanged.

---

## 6. Planner (the logic you expected from me)

`planner.plan(action, survey, selection, phases, options) -> Plan` is pure, deterministic, and used for both the preview and the execution (execution re-plans server-side and rejects a stale plan hash).

### 6.1 Phase range rule
1. Sort selected phases. **Fill gaps**: ticking k and k+2 forces k+1.
2. **Backward extension**: if the chosen first phase k has missing inputs for any selected unit (earlier phase output not present), extend the range back to the earliest phase whose output is missing. Show it as "auto-added (required)".
3. **Forward warning**: if later phases already have outputs, show "N units will become outdated" with a "include them" shortcut. Not forced.
4. The UI shows the same rule live (disabled/checked states) and the server enforces it.

### 6.2 Unit expansion
- Phases 0, 1, 2 are **recording-level**. If a segment is selected with a phase ≤ 2, the plan upgrades the selection to the whole recording and says so ("redoes recording X, N segments").
- Before phase 2 re-runs, the old segment folders of that recording (in `surveyed` and `processed`) go to trash so no orphans remain, since segment counts can change.
- Phases 3, 4 are segment-level.
- Selecting a whole survey = all recordings and segments of it.
- Phase 0 for an insv file selects the recording(s) produced from it.

### 6.3 Actions
- **Reprocess**: for each selected unit, clear outputs of the chosen phases (to trash), then run. Done units outside the selection are untouched.
- **Resume, from start**: whole survey, all phases currently not done, clean slate on each unit of those phases.
- **Resume, where it stopped**: only units that are failed/incomplete/pending restart **from their own beginning for that phase**, overwriting partial output. Done units are skipped, later phases continue for units that have their inputs. This is a per-unit `--only` list per phase.
- **Delete**: same checklist. Deleting phase k auto-selects all later phases. Moves to trash. Typing the survey number is required. Raw insv are kept unless a separate checkbox is ticked. Blocked while the survey has a queued/running job.
- **Create survey**: new number (default = next free by scanning `data` folders and logs, digits only, rejects an existing survey), phases default all ticked, same range rule. A start at phase k > 0 is blocked if inputs are missing (reuses 6.1 backward check, which shows the reason).
- **Single phase run** (survey page buttons): runs one phase with the form params on chosen units. Planner still shows what will be overwritten.

### 6.4 Plan preview payload
`{plan_id, hash, steps:[{phase, units:[...], clears:[paths summary], overwrites:N files, notes}], warnings:[], auto_added:[], blocked:[reason?]}`. Rendered as a confirm modal. "Run" posts `{plan_id, hash}`.

---

## 7. Insv rescheduling (edge case from the brief)

`insv_locator.find(name, survey)` searches in order: `insv/` (inbox) → `ignored/insv/survey<N>/` → `done_insv/survey<N>/`. First match wins; the choice is logged (`insv_moved`).
- Before phase 0, selected insv files are moved (rename, same filesystem, so atomic) into the inbox the converter reads. Move back is not needed: the pipeline already moves them to `done_insv` / `ignored` after convert.
- Missing in all three places → plan `blocked` with the file named.
- If the mp4 already exists, reprocess phase 0 first trashes the old mp4 (and the dependent GPS/clean/frames, since 0 forces everything after it for that recording).
- A failed conversion lands the insv in `ignored/insv` again and the event is recorded.
- Insv pairs (front/back lens files of one recording): treat as one unit if the converter takes them as a pair. Check this in the repo before deciding the unit key.
- A file whose size is still changing (copy in progress) is flagged in the inbox listing and blocks Create.

---

## 8. Job system

- **Queue**: one global GPU/CPU lock = single worker. FIFO. `queued` jobs are listed with position and cancel button.
- **Dedup**: job key = `(survey, mode, phases, units, params-hash)`; a duplicate submit while queued/running returns the existing job (stops double-click double-starts). Plan hash also guards stale submissions.
- **Per-survey lock**: one active job per survey. Delete/clear actions refuse while a job for that survey is queued or running.
- **Launch**: scheduler thread pops the queue, writes `job.json`, `Popen([python, "run.py", "--survey", N, "--phases", ..., "--only", ..., "--force", "--param", ...], cwd=PIPELINE_ROOT, stdout->jobs/<id>/stdout.log, start_new_session=True)`.
- **Heartbeat**: the pipeline Recorder touches the `heartbeat` field every 5 s (separate tiny file `heartbeat`, not the big JSON). The scheduler marks a running job `interrupted` if the pid is dead or the heartbeat is older than 60 s. Interrupted units become `incomplete`, never silently "done".
- **Recovery on Flask start**: scan `jobs/*/job.json` with status running/queued; re-attach (pid alive) or mark interrupted; resume the queue.
- **Cancel**: SIGTERM to the process group, then SIGKILL after 15 s. Windows: `CTRL_BREAK_EVENT` then `taskkill /T`. The Recorder handles SIGTERM, writes `cancelled`, flushes.
- **Progress & logs**: stage reports `progress [done,total]` into `survey.json`; UI polls `GET /jobs/<id>` and `GET /jobs/<id>/log?offset=N` (returns the new bytes only, so tailing is cheap).
- **Poll cost**: state endpoints use ETag from the `survey.json` mtime and return 304 when unchanged.

---

## 9. Pipeline-side work (small, additive)

1. **`pipeline/core/recorder.py`**: `Recorder(survey_no)` with `run_start`, `phase_start`, `unit_done/failed/skipped`, `progress`, `phase_end`, `run_end`. It owns `survey.json` (atomic) and `events.jsonl`, plus the heartbeat. Thread-safe (a lock), and safe to call from worker processes via a multiprocessing queue back to the parent, so only the parent writes.
2. **Runner/stage changes**: stages return a per-unit result list `[(unit, ok, error, outputs)]` in addition to counts. The runner feeds the Recorder. Existing stdout summary and the `RESUME WITH` line stay.
3. **`run.py` flags**: `--phases 1,2,3` (or the existing `--start`), `--only a,b,c`, `--force` (overwrite instead of skip), `--param k=v` (repeatable). `--only` accepts names per phase via `--only 3=segA,segB` too.
4. **Performance inside stages**:
   - Phase 0: the SDK binary is the limit; run `N = min(2, cpu//4)` converters concurrently only if the binary tolerates it (test it, default 1). Use a thread pool to supervise subprocesses and a thread for post-move.
   - Phase 1: `ThreadPoolExecutor` (I/O bound API), 4-8 workers, retry with backoff, connection reuse.
   - Phase 2: `ProcessPoolExecutor` per recording (cleaning and frame mapping are CPU and disk); frame extraction through ffmpeg subprocesses, bounded by `cpu_count - 1`.
   - Phase 3: strictly serial on GPU, but a prefetch thread decodes the next segment's frames; a writer thread flushes JSON and annotated frames so the GPU never waits on disk.
   - Phase 4: `ProcessPoolExecutor` over **images** (chunked, 64 per task) across all segments, `cpu_count - 1` workers, Pillow, `lossless=True, method=4` (method 6 only if the user selects "max compression").
5. **New stage `webp`** (phase 4), per segment (a surveyed folder and a processed `frames/` folder are two targets of one unit):
   1. Pre-check: list jpg/jpeg/png; if none, mark done (idempotent).
   2. Convert to `<target>.__webp_tmp/` (same filesystem). Name = same stem + `.webp`. Preserve EXIF/ICC if present, preserve alpha, preserve mtime.
   3. Non-image files in the folder are copied/moved across unchanged.
   4. Verify: count equal; every output opens (`Image.open(...).verify()` plus size match); optional pixel-equality check against the source (lossless means exact, default on, can be turned off for speed).
   5. Swap: rename `<target>` → `old_<target>`, rename tmp → `<target>`. Two renames, each atomic. A journal file `.webp_swap.json` in the survey log directory records the step, so a crash is recoverable.
   6. Update `processed/.../<seg>.json`: `frame` names `.jpg/.jpeg/.png` → `.webp` (atomic rewrite, backup kept as `<seg>.json.bak` until verify passes).
   7. Delete `old_<target>` only after everything passed (move to trash if `keep_old` is true).
   - **Resume after interruption**: if tmp exists and target intact → reuse already converted valid files, convert the rest. If `old_` exists and target is missing/partial → detect the half-swap from the journal and finish or roll back.
   - Add `.webp` to detection `image_extensions` in `config/detection.toml` and any frame glob in `frame_mapper.py` / `outputs.py` / annotation editor loaders.
6. **Disk-space guard**: before phase 4 on a survey, check free space ≥ size of the largest in-flight segment × 1.2 (only one `old_` + tmp pair per worker segment). Refuse with a clear message otherwise.

---

## 10. REST API (all under `/pipeline/api`)

| Method | Path | Purpose |
|---|---|---|
| GET | `/surveys` | list: roll-up chips per phase, counts, active job (ETag) |
| GET | `/surveys/<s>` | recordings, segments, per-phase status, runs, warnings |
| POST | `/surveys/<s>/rescan` | force scanner refresh |
| GET | `/surveys/<s>/events?offset=N&phase=&level=` | tail the event log |
| GET | `/surveys/<s>/files` | table data (insv, videos, gps, segments, counts) |
| GET | `/phases` | registry with param schemas (drives forms) |
| GET | `/insv` | inbox listing: name, size, mtime, growing?, previously used in survey X |
| GET | `/surveys/next-number` | next free number |
| POST | `/plan` | `{action, survey, selection, phases, params, mode}` → preview payload |
| POST | `/execute` | `{plan_id, hash}` → enqueue, return job |
| GET | `/jobs` | queue + running + recent |
| GET | `/jobs/<id>` and `/jobs/<id>/log?offset=` | status, log tail |
| POST | `/jobs/<id>/cancel` | cancel |
| GET | `/trash` / POST `/trash/<id>/restore` / DELETE `/trash/<id>` | undo window |

Errors: `{error, code, details}`, status 400/404/409 (`409` when blocked by a running job or a stale plan).
Auth: every route goes through `admin_required` (no-op).

---

## 11. UI

### 11.1 Survey list (`/pipeline/`)
- Rows: checkbox, `survey<n>`, 5 chips (phase 0-4), counts (segments done/total), last run result, expand arrow.
- Expand: segment rows with checkbox and 5 chips; recordings are shown as a thin grouping line (so the "whole recording" rule is understandable).
- Parent checkbox is tri-state; selecting a survey selects all children.
- Toolbar: **Create new survey**, **Reprocess**, **Delete** (enabled when anything is selected), global job indicator (queue count).
- Chip tooltip: status, counts, last error. Chip colours: grey / yellow (pulse if running, hatched if incomplete) / green (amber dot if outdated) / red.
- Clicking the survey name opens the survey page.

### 11.2 Reprocess modal
Phase checklist 0-4 (5 boxes). Behaviour:
- Click k: if another selected phase exists beyond k+1, fill the gap. Un-ticking a middle phase is blocked while both neighbours are selected (shows "range must be continuous").
- Auto-added phases are shown ticked + locked with the badge "required".
- Forward warning row with "include them".
- Below: the **plan preview** (steps, file counts, overwritten count, warnings, recordings upgraded). Buttons: Cancel, **Run**.
- Resume lives on the survey page (see below) and as a split button in the survey list row action.

### 11.3 Delete modal
Same checklist, but ticking k forces every later phase. Checkbox "also delete raw insv" (off). Shows counts/sizes to trash, "recoverable for N days". Requires typing `survey<n>` to confirm. Disabled while a job is active for that survey.

### 11.4 Create survey (`/pipeline/new`)
- Insv table from the inbox: name, size, mtime, status flag (growing, previously processed in survey X, duplicate), select/deselect all (default all). Refresh button.
- Survey number input (digits only, default next free; inline validation for existing).
- Phase checklist, all ticked by default, range rule applied; start at k > 0 shows inputs check result.
- Preview + **Start** → redirects to the survey page with the live job panel open.

### 11.5 Survey page (`/pipeline/<survey>`)
- Top bar: five phase buttons (with chip colour). Click → modal with dynamic form from the registry, with a unit picker (checkbox list). Shows plan preview, then **Run**.
- Resume panel (visible when failed/incomplete exist): **From start** and **Where it stopped** buttons, each with plan preview.
- Tabs/sections: File table (insv / recordings / segments with per-phase chip, error on hover, row-level Retry), Run history (mode, phases, params, result, duration), Live job panel (progress per phase, auto-scrolling log with level filter), Failed files list with **Retry** (= resume where stopped for just that unit).
- Insv section: starting list recorded at the first run, with success/failure per file.

### 11.6 UI stack
Vanilla ES modules + small CSS, no build step (matches the editor's footprint). One `api.js` with fetch + ETag polling + backoff. Poll rates: 2 s while a job is active, 10 s idle, paused when the tab is hidden. Everything is accessible by keyboard; modals trap focus.

---

## 12. Edge cases checklist

- Double submit, stale plan, two browser tabs → dedup + plan hash + 409.
- Flask restart during a run → job continues, re-attached.
- Pipeline process killed / machine reboot → heartbeat stale → interrupted, units incomplete, resumable.
- Manual file deletion/addition → scanner truth; status regresses to grey/yellow automatically.
- Empty or zero-byte outputs → treated as not done.
- Survey with no `survey.json` (6, 7) → bootstrap; history marked "reconstructed".
- Insv present in several places → priority order, logged.
- Insv missing everywhere → plan blocked with the name.
- Insv still copying → flagged, blocked.
- Conversion fails → insv to `ignored/insv`, red in UI, retry possible.
- No-GPS videos → `ignored/noGPS`, red in phase 1; reprocess phase 1 moves the video back first.
- Phase 2 re-run changes segment count → old segment folders trashed first; UI refreshes list.
- Segment selected with phase ≤ 2 → upgraded to the whole recording, stated in preview.
- Reprocess phase k with later phases already done → outdated markers, optional include.
- Webp interrupted mid-swap → journal-based recovery; `old_*` folders shown as warnings, never listed as segments.
- Frame JSON names stale after webp → rewritten in the same stage; scanner checks.
- Disk full → pre-check for phase 4; stages handle `ENOSPC` as unit failure, not crash.
- Long paths / Windows locks → retry on `PermissionError` with backoff (rename).
- Delete while running → blocked. Trash TTL purge job at startup.
- Cross-device moves → fall back to copy + verify + delete.
- Paths from the client are never trusted: only survey/segment names, validated by regex `^survey\d+$` and `^VID_\d{8}_\d{4}_\d{2}(_\d+)*$`, resolved against `BASE_DIR`, traversal rejected.
- Timezone: store UTC ISO-8601, display local.
- Log growth: `events.jsonl` rotates per run file segment above 50 MB; the tail endpoint reads by offset.

---

## 13. Integration with the editor (future)

- `create_blueprint(base_dir, pipeline_root, url_prefix="/pipeline", auth_hook=None)`, no globals; everything reads from the config object.
- No dependency on editor code. Shares only `BASE_DIR`. Static files served from the blueprint's own static folder.
- State files and API are stable and versioned (`schema` field, `/api/v1`-ready), so the editor can link to a segment's status or open the pipeline page for "reprocess this segment".
- A `status` helper (`pipeline_ui.core.state.segment_status(survey, segment)`) is importable by the editor for badges.

---

## 14. Testing

- Unit: planner (range rule matrix incl. gaps, backward extension, upgrades, forward warning), scanner (fixture trees), roll-up colours, insv locator, param validation, name regex/traversal.
- Webp: crash-injection tests at each step of the swap; equality of pixels, JSON rewrite, resume.
- Jobs: fake `run.py` (sleep + events) to test queue, dedup, cancel, heartbeat staleness, Flask restart recovery.
- API: Flask test client over a temp `BASE_DIR` fixture.
- UI: smoke e2e with Playwright (create → run fake pipeline → chips turn green; failure → red → resume).
- Load: a survey with 5,000 segments × 300 frames listing < 300 ms warm; webp throughput on a 10k-image sample reported.

---

## 15. Milestones

| M | Deliverable | Acceptance |
|---|---|---|
| M1 | Pipeline foundation: Recorder, `--only/--force/--param/--phases`, per-unit results, `webp` stage, `.webp` extension support | existing runs still work; survey.json/events.jsonl written; webp passes crash tests |
| M2 | Scanner + state merge + read-only list/detail API and UI with chips | surveys 6, 7 bootstrap; colours match disk |
| M3 | Job system + Create survey + phase forms + survey page live panel | start, watch, cancel, restart Flask mid-run |
| M4 | Planner + Reprocess + Resume (both modes) + Delete + Trash | all edge cases in section 12 covered by tests |
| M5 | Hardening: perf pass, docs, editor integration hooks | targets in section 14 met |

---

## 16. Open items to confirm while reading the repo (the agent decides if the code answers it)

1. Whether insv files come in front/back pairs and what the converter's unit and CLI is.
2. Real parameter names and defaults of each stage (to fill the param registry).
3. Whether one recording's segment names can be derived from the recording name, or only from `gps_clean` output.
4. How `done_insv`/`ignored` are laid out per survey (`/survey<N>/` subfolders assumed).
5. Whether a Windows or Linux host runs the pipeline (affects cancel and process-group code; both are covered).
