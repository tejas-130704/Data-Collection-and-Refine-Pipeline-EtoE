# Prompt: Implement the Survey List + Status + Clean_processed feature

Copy everything below the line into your AI coding assistant (Claude Code, Cursor, etc.). Put `Editor.zip` (unzipped), `IMPLEMENTATION_PLAN.md` and `.env` / `.env.example` in the project folder first.

---

## ROLE

You are a senior Python/Flask engineer. You will extend an existing, working annotation editor. Your top priority is **not breaking existing behaviour**. You add features on top; you do not refactor the core.

## INPUTS (already in the project folder)

- The unzipped editor project: `app.py`, `parser/`, `templates/index.html`, `static/js/editor.js`, `static/css/style.css`, `tests/`, `run.sh`, `requirements.txt`, `README.md`
- `IMPLEMENTATION_PLAN.md`: the approved design. **Follow it. It is the spec.**
- `.env` and `.env.example`: contain `ROOT_DIR`, `LAST_N_FRAMES`, `RAW_FRAMES_SUBDIR`, `HOST`, `PORT`

## FIRST STEP (mandatory, before writing any code)

1. Read `IMPLEMENTATION_PLAN.md` fully.
2. Read `app.py`, `parser/annotation_parser.py`, `parser/sharding.py`, `templates/index.html`, and the relevant parts of `static/js/editor.js` (setup flow: `selectMode`, `startNewTask`, `continueTask`, `applySetupData`, `loadFrame`, `saveCurrentFrame`, `saveAllFrames`).
3. Reply with a short summary (max 15 lines) of what you will change per file, then start Phase 1. Do not wait for approval unless something in the plan contradicts the code.

## GOAL (what must work at the end)

1. Paths come only from `ROOT_DIR` in `.env`. No path typing in the UI.
2. First screen = list of all surveys found at `ROOT_DIR/processed/survey<n>/VID_X/VID_X.json`, grouped by survey, one row per VID, with status **Complete | Incomplete | Not touched**.
3. Status is **derived from a log file only** (append-only event log):
   - **Not touched**: no log or no `[OPEN]` event.
   - **Incomplete**: opened, but no `[EDIT]` in the last `LAST_N_FRAMES` (20) frame positions.
   - **Complete**: at least one `[EDIT]` in positions `max(0, N-20) .. N-1`.
4. Clicking a row opens the **existing editor, behaving exactly as before**.
5. Output goes to `ROOT_DIR/Clean_processed/survey<n>/VID_X/` and contains **only** `frames/` (annotated jpgs) and `VID_X.json`. `n` is parsed from the `survey<n>` folder of the source JSON path.

## HARD CONSTRAINTS (do not violate)

- **Do NOT modify anything inside `parser/`.** Not one line.
- Do NOT change canvas drawing, tools, undo/redo, bulk delete, road-line logic, rendering (`render_frame_with_boxes`, colours, overlay), or the existing API payload shapes.
- Do NOT delete legacy routes (`/api/setup`, `/api/new_task`, `/api/continue_task`, `/api/log_frame_saved`). Leave them in the code, unused by the UI.
- Do NOT touch `_normalize_encroachment_on_load` behaviour (known existing behaviour, out of scope).
- Keep code **clean, minimal and simple**; each new concern in its own module; clear names; short docstrings; no over-engineering, no new heavy dependencies (only `python-dotenv`).
- Logs printed by the app must be clear and understandable.
- Windows and Linux paths must both work (use `pathlib`).

## KEY DESIGN FACTS (verified against the code, rely on these)

- **Parser cache trick:** `AnnotationParser.load(json_path, output_dir)` builds its cache at `<output_dir>/<json_stem>/.cache`. Pass `output_dir = ROOT_DIR/Clean_processed/.workspace/survey<n>`, so the cache and log live in a hidden workspace and the output VID folder stays clean.
- **Workspace layout:** `Clean_processed/.workspace/survey<n>/VID_X/task.log` (the event log) and the parser cache beside it.
- **Resume rule:** on open, if `Clean_processed/survey<n>/VID_X/VID_X.json` exists, load that; else load the original `processed/.../VID_X.json`.
- **Frame positions** are the editor's 0-based list positions (`frame_indices = range(N)`), the same value routes receive as `frame_position`.
- **Raw frames dir** = `ROOT_DIR/processed/survey<n>/VID_X/<RAW_FRAMES_SUBDIR>`; pass it to `parser_state.set_frames_dir()` and `CONFIG["frames_dir"]`.
- **Frontend reuse:** `/api/open_survey` must return the same payload as `/api/new_task` (`frame_count, frame_indices, concepts, class_configuration, video_info, class_colors`) plus `survey_no, vid`, so the existing `applySetupData(data)` works unchanged.
- `state.logPath` must stay `null` in the new flow so the old `/api/log_frame_saved` calls are skipped.
- The save helpers to re-point are `save_annotated_frame` and `save_all_frames` (and `/api/export_json`, `/api/save_all` response). Only the destination changes.

## DECISIONS (edit these before pasting if you want different choices)

- [x] Road-line (geometry) edits count as edits, same as box edits.
- [x] Include **debounced autosave**: ~3 s after the last `[EDIT]`, export the JSON only (no images) to `Clean_processed/survey<n>/VID_X/VID_X.json`; also save on "← Surveys".
- [ ] Include "Mark complete" button + `[COMPLETE]` event (default: NOT included).
- Survey with several VID folders: one row per VID, grouped under the survey header.

## IMPLEMENTATION PHASES (do in order; run tests after each)

**Phase 1: Config**
- `config.py`: `load_dotenv()`, expose `ROOT_DIR, LAST_N_FRAMES, RAW_FRAMES_SUBDIR, HOST, PORT` and path helpers: `processed_dir, clean_dir, src_json, raw_frames_dir, out_vid_dir, out_frames_dir, out_json, workspace_base, log_path`. Parse survey number with `re.fullmatch(r"survey(\d+)", name)`.
- Fail fast with a clear message if `ROOT_DIR` is empty or not a directory.
- Add `python-dotenv` to `requirements.txt`. Update `run.sh` to stop using `FRAMES/JSON/OUTPUT` and to rely on `.env`.
- `main()` in `app.py`: remove `--frames/--json/--output` from the normal flow; read `HOST/PORT` from config (keep `--host/--port` as optional overrides).

**Phase 2: Event log**
- `task_log.py` with `log_open`, `log_edit` (thread-safe via a lock; Flask runs `threaded=True`), `read_log`, `compute_status`.
- Log format (plain text, append-only):
  ```
  [OPEN] ts=<iso> num_frames=<N>
  [EDIT] ts=<iso> frame_position=<P>
  ```
- Skip garbled lines without crashing. Optional mtime-keyed parse cache.
- Write `tests/test_task_log.py` covering: no log; only `[OPEN]`; edits only before `N-20`; edit at exactly `N-20` (Complete); at `N-21` (Incomplete); at `N-1`; `N<20`; garbled lines.

**Phase 3: Discovery + list API**
- `survey_index.py`: glob `processed/survey*/VID*/VID*.json`, keep only where JSON stem == folder name; **do not open the JSONs** (frame count comes from the log's `[OPEN]` line, else `null`). Return rows with `survey_no, vid, json_path, num_frames, status, edited_count, last_activity`.
- `GET /api/surveys` returns the contract in `IMPLEMENTATION_PLAN.md` §6.1.
- Tests: `tests/test_survey_index.py` (ignores mismatched stems, ordering `survey2 < survey10`).

**Phase 4: Open / close / new save paths**
- `POST /api/open_survey {survey_no, vid}`: validate source JSON and raw frames dir (clear error naming the missing path); apply the resume rule; load via parser with `output_dir=workspace_base(n)`; set frames dir; update `CONFIG` (add `survey_no, vid, out_dir`, keep existing keys); clear `_image_cache`; `log_open`; return the payload described above.
- `POST /api/close_survey`: save JSON + frames, then reset state so another VID can be opened.
- Re-point `save_annotated_frame`, `save_all_frames`, `/api/export_json`, `/api/save_all` to `Clean_processed/survey<n>/VID_X/frames/` and `.../VID_X.json`. Create folders on demand. Verify the output VID folder contains nothing else.

**Phase 5: Edit hooks**
- Add helper `_log_edit(pos)` (no-op if no survey is open).
- Call it, only on success, in: `detection/add`, `detection/delete`, `detection/bulk_delete` (every position in `snapshots`), `detection/bulk_update`, `frame/restore`, `frame/bulk_restore` (every restored position), `geometry/update`.
- In `detection/update`, log **only if something really changed** (compare label/box/score before vs after) so a plain select click or zero-distance drag is not an edit.
- Debounced autosave (per DECISIONS): `threading.Timer` that resets on every edit and exports JSON only; guard with a lock; failures are logged, never crash the request.

**Phase 6: Frontend**
- `index.html`: add a survey-list screen (`#survey-screen`); hide the old `#setup-modal` (keep markup, do not delete); add a "← Surveys" button in the sidebar header.
- New `static/js/surveys.js`: `loadSurveyList()` (fetch `/api/surveys`), render grouped table with columns Survey | VID | Frames | Status | Last activity; status badges (Complete green, Incomplete amber, Not touched grey); filter (All/Complete/Incomplete/Not touched) + search box; Refresh button; row click → `openSurvey(n, vid)`.
- `editor.js` (minimal edits only): on `DOMContentLoaded` show the survey screen and call `loadSurveyList()` instead of showing the setup modal; add `openSurvey()` mirroring the success path of `startNewTask()` (call `applySetupData`, hide list, show `#main-layout`, `loadFrame(startPos)`); start at frame 0 for new VIDs, and for re-opened ones at the frame after the highest edited position if the API provides it (else 0); wire "← Surveys" to `/api/close_survey` then refresh the list.
- `style.css`: append badge and table styles; do not alter existing rules.

**Phase 7: Docs and hardening**
- Update `README.md` (new structure, `.env`, status rules, output layout). Remove stale CLI/path instructions.
- Run the full verification below.

## VERIFICATION (must all pass before you say you're done)

1. `pytest` passes: all **existing** tests unchanged + new tests.
2. Integration test with Flask test client on a fake root built from `tests/fixtures/sample_struct2.json`:
   - build `ROOT/processed/survey2/VID_A/{VID_A.json, frames/}` (+ a third VID in `survey10` to check ordering);
   - `GET /api/surveys` → `Not touched`;
   - `POST /api/open_survey` → list shows `Incomplete`;
   - `POST /api/detection/add` on an early frame → still `Incomplete`; on a frame inside the last 20 (or any frame when `N<20`) → `Complete`;
   - a no-op `detection/update` does **not** add an `[EDIT]` line;
   - `POST /api/save_all` → `Clean_processed/survey2/VID_A/` contains exactly `frames/` and `VID_A.json` (no `.cache`, no `.log`);
   - re-open → boxes come from the saved JSON.
3. `git diff --stat parser/` shows **no changes**.
4. Manual smoke test checklist (write it into your final report, mark what you could/could not run): draw, move, resize, class change, delete, undo/redo, road line, bulk delete, frame jump, save frame, save all.

## OUTPUT FORMAT

- Work phase by phase; after each phase say in 2-3 lines what was done and the test result.
- Final report: list of files created/changed, how to run (`pip install -r requirements.txt`, set `ROOT_DIR` in `.env`, `python app.py`), what was verified, and any assumption or deviation from the plan (with reason).
- If something in the plan conflicts with the real code, stop and state the conflict with a proposed fix instead of silently improvising.
- Do not add features that are not in the plan.
