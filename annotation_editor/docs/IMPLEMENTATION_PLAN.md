# Annotation Editor: Survey List + Status + Clean_processed Output

End-to-end implementation plan. The existing editor core (canvas, tools, undo, parser) is **not modified**. Everything new sits on top of it.

---

## 0. Plain-language glossary (system design terms used below)

| Term | Simple meaning |
|---|---|
| **Source of truth** | The one place that is allowed to say "this is the real answer". Here: the log file decides status. |
| **Append-only log** | A file you only ever add lines to, never edit. Safe, simple, easy to debug. |
| **Derived state** | A value you compute on demand from the source of truth instead of storing it separately (status is computed from the log). |
| **Separation of concerns** | Each file does one job (config, discovery, logging, serving). |
| **Hook / interception point** | A spot in existing code where we add one line to run our new logic, without rewriting the old logic. |
| **Idempotent** | Doing it twice gives the same result as doing it once (safe to re-run). |
| **Debounce** | Wait until the user stops doing something for a moment, then act once (avoids saving 50 times during a drag). |
| **Contract** | The agreed shape of data between backend and frontend (JSON fields). |

---

## 1. Goal and scope

**Why:** Today the user types a frames folder, a JSON path and an output path every time, and has no overview of which surveys are done.

**What changes for the user:**
1. Paths come from one `ROOT_DIR` in `.env`. No path typing.
2. The first screen is a **list of all surveys** with a status: `Complete | Incomplete | Not touched`.
3. Clicking a row opens the same editor as today.
4. Output is written to `ROOT_DIR/Clean_processed/survey<n>/VID_X/`.

**What does NOT change:** drawing, moving, resizing, class change, undo/redo, road line, bulk delete, parser, sharding, geometry remap.

---

## 2. Folder layout

### Input (read-only, produced by Stage 3)
```
ROOT_DIR/
└── processed/
    └── survey<n>/
        └── VID_XXXX/
            ├── VID_XXXX.json        ← annotation JSON (Struct2)
            └── frames/              ← raw frames
```

### Output (written by the editor)
```
ROOT_DIR/
└── Clean_processed/
    ├── survey<n>/
    │   └── VID_XXXX/
    │       ├── frames/              ← annotated frames (.jpg)
    │       └── VID_XXXX.json        ← editor output JSON
    └── .workspace/                  ← hidden internal area (not a deliverable)
        └── survey<n>/
            └── VID_XXXX/
                ├── task.log         ← event log (source of truth for status)
                └── VID_XXXX/.cache/ ← parser shard cache (created by existing parser)
```

**Why a hidden `.workspace`:** you asked that each output VID folder contain only `frames/` and the JSON. The log and the parser cache would pollute it, so they live in a separate hidden folder.

**Trick that avoids touching the parser:** the parser builds its cache at `<output_dir>/<json_stem>/.cache`. We pass `output_dir = ROOT_DIR/Clean_processed/.workspace/survey<n>`, so the cache lands inside `.workspace` automatically. `parser/` stays byte-for-byte unchanged.

> **Assumption to confirm:** raw frames are at `processed/survey<n>/VID_X/frames/`. If different, change `RAW_FRAMES_SUBDIR` in `.env`.

---

## 3. Architecture overview

```
 Browser                           Flask backend                        Disk
 ───────                           ─────────────                        ────
 Survey list screen  ──GET /api/surveys──►  survey_index.py ──glob──►  processed/survey*/VID*/VID*.json
        │                                        │ status
        │                                        ▼
        │                                  task_log.py  ◄──reads──   .workspace/.../task.log
        │
 click row ──POST /api/open_survey──►  config.py (paths)
        │                               write [OPEN] to log
        │                               parser.load(...)  (existing)
        ▼
 Existing editor  ──/api/detection/*──►  existing routes  ──hook──►  task_log.log_edit()
                  ──/api/save_all─────►  existing save (new dest) ──► Clean_processed/survey<n>/VID_X/
```

**Design pattern used:** *Event sourcing (lite)*. We don't store "status" anywhere. We store events (`OPEN`, `EDIT`) and **derive** the status when the list is requested. That removes the risk of a stored status going out of sync.

---

## 4. New and changed files

| File | Type | Purpose |
|---|---|---|
| `.env` / `.env.example` | new | `ROOT_DIR`, `LAST_N_FRAMES`, `RAW_FRAMES_SUBDIR`, `HOST`, `PORT` |
| `config.py` | new | Load `.env`, build every path from `ROOT_DIR` |
| `survey_index.py` | new | Discover surveys, return list with status |
| `task_log.py` | new | Write/read event log, compute status |
| `app.py` | changed (small) | New routes, edit hooks, new save destination, remove CLI path args from main flow |
| `templates/index.html` | changed | Add survey-list screen, hide old setup modal |
| `static/js/surveys.js` | new | Survey list UI logic |
| `static/js/editor.js` | changed (tiny) | Start on list screen, `openSurvey()` bridge, back button |
| `static/css/style.css` | changed | Status badges, table styles |
| `requirements.txt` | changed | add `python-dotenv` |
| `run.sh` | changed | read `.env`, drop `FRAMES/JSON/OUTPUT` env usage |
| `tests/test_task_log.py`, `tests/test_survey_index.py`, `tests/test_config.py` | new | Unit tests |
| `parser/*` | **unchanged** | |

---

## 5. Module designs

### 5.1 `.env`
```
ROOT_DIR=/path/to/ROOT_DIR
LAST_N_FRAMES=20
RAW_FRAMES_SUBDIR=frames
HOST=127.0.0.1
PORT=5000
```

### 5.2 `config.py`  (Separation of concerns: all path rules in one place)

**Why:** if the folder layout ever changes, you edit one file.

**What it exposes:**
```python
ROOT_DIR, LAST_N_FRAMES, RAW_FRAMES_SUBDIR, HOST, PORT

def processed_dir() -> Path                      # ROOT/processed
def clean_dir() -> Path                          # ROOT/Clean_processed
def src_json(survey_no, vid) -> Path             # processed/survey<n>/VID/VID.json
def raw_frames_dir(survey_no, vid) -> Path       # processed/survey<n>/VID/<RAW_FRAMES_SUBDIR>
def out_vid_dir(survey_no, vid) -> Path          # Clean_processed/survey<n>/VID
def out_frames_dir(survey_no, vid) -> Path       # .../VID/frames
def out_json(survey_no, vid) -> Path            # .../VID/VID.json
def workspace_base(survey_no) -> Path            # Clean_processed/.workspace/survey<n>   (passed to parser as output_dir)
def log_path(survey_no, vid) -> Path             # .workspace/survey<n>/VID/task.log
```

**How:**
- `load_dotenv()` once at import.
- Fail fast: if `ROOT_DIR` is empty or not a directory, print a clear error and exit.
- `survey_no` is parsed from the folder name with `re.fullmatch(r"survey(\d+)", name)`.

### 5.3 `task_log.py`  (the source of truth)

**Log format** (one file per VID, plain text, append-only, human readable):
```
[OPEN] ts=2026-10-21T10:02:11 num_frames=412
[EDIT] ts=2026-10-21T10:05:40 frame_position=37
[EDIT] ts=2026-10-21T10:05:52 frame_position=37
[OPEN] ts=2026-10-22T09:10:03 num_frames=412
[EDIT] ts=2026-10-22T09:30:00 frame_position=398
```

**Functions:**
```python
def log_open(survey_no, vid, num_frames) -> None
def log_edit(survey_no, vid, frame_position) -> None      # thread-safe (lock) because Flask is threaded
def read_log(survey_no, vid) -> LogInfo | None            # num_frames, set of edited positions, opened flag
def compute_status(info: LogInfo | None, last_n: int) -> str
```

**Status algorithm (derived state):**
```python
def compute_status(info, last_n):
    if info is None or not info.opened:
        return "Not touched"
    n = info.num_frames
    window_start = max(0, n - last_n)          # last 20 frame positions: n-20 .. n-1
    if any(p >= window_start for p in info.edited_positions):
        return "Complete"
    return "Incomplete"
```

| Status | Rule |
|---|---|
| **Not touched** | no log file, or no `[OPEN]` line |
| **Incomplete** | opened, but no edit in the last 20 frame positions |
| **Complete** | at least one edit in the last 20 frame positions |

Edge cases: `n < 20` means the window is the whole video. Missing/garbled lines are skipped, not fatal.

**Performance:** logs are tiny. Optionally cache parsed result keyed by file `mtime` so the list refresh is instant for hundreds of surveys.

### 5.4 `survey_index.py`

**Why it does not open the JSONs:** reading 100 big annotation files just to draw a list would be slow. The frame count is already stored in the log's `[OPEN]` line, and "Not touched" surveys don't need it.

```python
def discover() -> list[dict]:
    # glob ROOT/processed/survey*/VID*/VID*.json  (only where json stem == folder name)
    # returns rows sorted by survey_no, then vid:
    # {"survey_no": 2, "survey": "survey2", "vid": "VID_..", "json_path": "..",
    #  "num_frames": 412 | None, "status": "Complete",
    #  "edited_count": 17, "last_activity": "2026-10-22T09:30:00" | None}
```

The UI groups rows by `survey_no`. A survey with several VID folders shows one row per VID (the VID is the unit that gets edited). A survey header can show a small summary like "3/5 complete".

---

## 6. Backend changes in `app.py`

### 6.1 New routes

| Route | Purpose |
|---|---|
| `GET /api/surveys` | Return grouped list with statuses (contract below) |
| `POST /api/open_survey` | Body `{survey_no, vid}`. Opens a VID for editing |
| `POST /api/close_survey` | Save JSON + frames, release state (used by "← Surveys") |

**`GET /api/surveys` response contract:**
```json
{
  "ok": true,
  "last_n": 20,
  "surveys": [
    {
      "survey_no": 2,
      "vids": [
        {"vid": "VID_20261307_7634_8638", "status": "Incomplete",
         "num_frames": 412, "edited_count": 17, "last_activity": "2026-10-22T09:30:00"}
      ]
    }
  ]
}
```

**`POST /api/open_survey` flow (reuses the existing `/api/new_task` logic):**
1. Validate that `src_json` exists and the raw frames directory exists, otherwise return a clear error.
2. **Pick what to load:** if `Clean_processed/survey<n>/VID/VID.json` already exists, load that (resume on top of saved work); otherwise load the original JSON. This mirrors what `/api/continue_task` does today.
3. `parser_state.load(json_to_load, output_dir=workspace_base(n))`
4. `parser_state.set_frames_dir(raw_frames_dir)`
5. Update `CONFIG`: add `survey_no`, `vid`, `out_dir`; keep existing keys.
6. `_image_cache.clear()`
7. `task_log.log_open(n, vid, parser_state.frame_count())`
8. Return the **same payload** `/api/new_task` returns today (`frame_count`, `frame_indices`, `concepts`, `class_configuration`, `video_info`, `class_colors`) plus `survey_no`, `vid`. So `applySetupData()` in the frontend works unchanged.

### 6.2 Edit hooks (the only way status gets updated)

One helper:
```python
def _log_edit(pos: int) -> None:
    if CONFIG.get("survey_no") is not None:
        task_log.log_edit(CONFIG["survey_no"], CONFIG["vid"], int(pos))
```

Add one call to it in each **existing** edit route, only when the operation succeeded:

| Route | When to call `_log_edit` |
|---|---|
| `/api/detection/add` | after successful add |
| `/api/detection/update` | **only if something actually changed** (compare box/label/score with the value before the update). This avoids counting a plain click-select or a zero-distance drag as an edit |
| `/api/detection/delete` | after successful delete |
| `/api/detection/bulk_delete` | for every position that had objects removed (`snapshots` keys) |
| `/api/detection/bulk_update` | after success |
| `/api/frame/restore` (undo/redo) | after success |
| `/api/frame/bulk_restore` | for every restored frame |
| `/api/geometry/update` | after success (road line edits count as edits; flag below if you want boxes only) |

**Why server-side logging and not in the JS:** it cannot be skipped by a browser crash or a missed `fetch`, and it needs no frontend change. The log records the edit the moment it is applied, not when the user presses Save.

### 6.3 Save destinations (only the paths change)

| Function | Old destination | New destination |
|---|---|---|
| `save_annotated_frame` | `output/<stem>/annotation frames/<img>.jpg` | `Clean_processed/survey<n>/VID/frames/<img>.jpg` |
| `save_all_frames` / `/api/export_json` | `output/<stem>/<stem>.json` | `Clean_processed/survey<n>/VID/VID.json` |
| `/api/save_all` response `output_dir` | old folder | `Clean_processed/survey<n>/VID` |

Rendering code (`render_frame_with_boxes`, colours, geometry overlay) is untouched.

### 6.4 Legacy routes and CLI
- `/api/setup`, `/api/new_task`, `/api/continue_task`, `/api/log_frame_saved` stay in the code but the UI no longer calls them. Nothing is deleted, so there is no regression risk. They can be removed in a later cleanup.
- `main()` drops `--frames/--json/--output`; it reads `HOST/PORT` from `.env` (CLI `--host/--port` remain as overrides).

---

## 7. Frontend changes

### 7.1 Survey list screen (`index.html` + `surveys.js`)

```
┌────────────────────────────────────────────────────────────┐
│ 🎯 Annotation Editor                     [Refresh] [Filter ▾]│
│ ROOT: /data/ROOT_DIR      Last-N window: 20 frames          │
├────────────────────────────────────────────────────────────┤
│ ▼ survey2                                  3 / 5 complete   │
│    VID_20261307_7634_8638   412 frames   ● Incomplete        │
│    VID_20261307_7634_9001   388 frames   ● Complete          │
│ ▼ survey3                                                    │
│    VID_20261408_1022_1100   —            ● Not touched       │
└────────────────────────────────────────────────────────────┘
```

- Status badge colours: **Complete** green, **Incomplete** amber, **Not touched** grey.
- Filter: All / Complete / Incomplete / Not touched, plus a search box.
- Row click calls `POST /api/open_survey`, then reuses the existing flow: `applySetupData(data)`, hide list, show `#main-layout`, `loadFrame(startPos)`.
- Start frame on open: first frame for a new survey; for resumed ones, the frame after the last edited position (reuse existing resume banner text).

### 7.2 `editor.js` changes (kept tiny)
1. `DOMContentLoaded`: show the list screen and call `loadSurveyList()` instead of showing `#setup-modal`.
2. Add `openSurvey(surveyNo, vid)` which mirrors the success path of `startNewTask()`.
3. Add a **"← Surveys"** button in the sidebar header. It calls `/api/close_survey` (saves JSON + frames), hides the editor, refreshes the list.
4. `state.logPath` stays `null`, so the old `/api/log_frame_saved` calls are skipped automatically.

Everything else in `editor.js` (1700+ lines) is untouched.

---

## 8. End-to-end flows

**A. First open of an untouched survey**
1. List shows `Not touched`.
2. Click → `open_survey` loads original JSON, writes `[OPEN]`.
3. Status becomes `Incomplete` on the next list refresh (opened, no edit in last 20).

**B. Normal editing session**
1. User edits frames 0 → N. Each real change writes `[EDIT]` via the hook.
2. User presses **Save All + Export JSON** (or "← Surveys"). Frames go to `Clean_processed/.../frames`, JSON to `Clean_processed/.../VID.json`.
3. Once an edit lands in positions `N-20..N-1`, the list shows `Complete`.

**C. Resume later**
1. Click an `Incomplete` row → editor loads `Clean_processed/.../VID.json` (saved work) on top of the raw frames.
2. New `[OPEN]` line is appended. Old edits remain in the log, so status remains consistent.

---

## 9. Implementation phases (in order)

| Phase | Work | Done when |
|---|---|---|
| 1 | `.env`, `config.py`, `requirements.txt`, `run.sh` | App starts, prints resolved paths, exits clearly if `ROOT_DIR` is bad |
| 2 | `task_log.py` + tests | Status rule tests pass (see §10) |
| 3 | `survey_index.py` + `GET /api/surveys` | `curl /api/surveys` returns correct rows on a fake ROOT |
| 4 | `POST /api/open_survey`, new save destinations, `close_survey` | Opening a VID loads boxes; Save All writes the 2 expected items under `Clean_processed` |
| 5 | Edit hooks in all routes | Each edit type appends an `[EDIT]` line |
| 6 | Frontend list + bridge + back button | Full click-through works in the browser |
| 7 | Hardening (§11 optional items), docs update in `README.md` | |

---

## 10. Test plan

**Unit tests (pytest)**

| Test | Expectation |
|---|---|
| no log file | `Not touched` |
| log with only `[OPEN]` | `Incomplete` |
| edits only at positions < `N-20` | `Incomplete` |
| edit at exactly `N-20` | `Complete` (boundary) |
| edit at `N-21` | `Incomplete` (boundary) |
| edit at `N-1` | `Complete` |
| `N = 12` (< 20) | any edit → `Complete` |
| garbled/empty lines in log | ignored, no crash |
| survey number parsing | `survey2` → 2, `survey10` → 10, `surveyX` ignored |
| path builders | match the layouts in §2 |
| discovery | ignores folders where json stem ≠ folder name |

**Integration test (fake ROOT, Flask test client)**
1. Build `ROOT/processed/survey2/VID_A/{VID_A.json, frames/}` from `tests/fixtures/sample_struct2.json`.
2. `GET /api/surveys` → `Not touched`.
3. `open_survey` → `Incomplete`.
4. `detection/add` on the last frame → `Complete`.
5. `save_all` → exactly `frames/` and `VID_A.json` exist in `Clean_processed/survey2/VID_A/`, and no `.cache` or `.log` is there.
6. Re-open → boxes from the saved JSON are loaded.

**Regression:** the existing `tests/` (sharding, parser, geometry) must pass unchanged. Manual smoke test: draw, move, resize, class change, delete, undo/redo, road line, bulk delete behave as before.

---

## 11. Risks and decisions

| # | Risk | Plan |
|---|---|---|
| 1 | **Unsaved edits lost.** `parser.load()` wipes the cache on every open, but status comes from the log. Edit then close the browser without saving → status says Complete, JSON lacks the edits. | **Recommended:** debounced autosave. After an `[EDIT]`, wait ~3 s of quiet, then export the JSON only (no images). Also auto-save on "← Surveys". |
| 2 | **Reviewed but nothing to change.** If the last 20 frames are already correct, no edit happens, so the survey stays `Incomplete`. | **Optional:** a "Mark complete" button that writes a `[COMPLETE]` event; `compute_status` treats it as Complete. Not part of your spec, so off by default. |
| 3 | **Undo back to the original** still counts as an edit (events are never removed). | Accepted, because the log is append-only. Matches "worked on the frames". |
| 4 | **Road line counted as edit.** You said "bounding box". | Default: boxes **and** road line count. One-line change in the geometry hook if you want boxes only. |
| 5 | **Encroachment reset on load.** Existing `_normalize_encroachment_on_load` sets `encroachment=false` on every load, including when resuming from the saved JSON. | Left unchanged (existing behaviour). Worth deciding separately. |
| 6 | **One survey open at a time.** The server holds one dataset in memory. Two browser tabs on different surveys would collide. | Fine for one local user. "← Surveys" saves and releases first. |
| 7 | **Raw frames folder name unknown.** | Configurable via `RAW_FRAMES_SUBDIR`. `open_survey` returns a clear error naming the missing path. |

---

## 12. Acceptance checklist ("works at the end")

- [ ] Only `ROOT_DIR` is configured, in `.env`. No path typing anywhere in the UI.
- [ ] First screen lists all surveys found in `processed/survey<n>/VID_X/VID_X.json`.
- [ ] Each row shows `Complete | Incomplete | Not touched`, computed purely from the logs.
- [ ] Complete = an edit in the last 20 frames. Incomplete = opened, no edit in the last 20. Not touched = never opened.
- [ ] Editor behaves exactly as before once a survey is opened.
- [ ] Output lands in `ROOT_DIR/Clean_processed/survey<n>/VID_X/` with only `frames/` and `VID_X.json`.
- [ ] `n` in the output path comes from the loaded JSON's `survey<n>` folder.
- [ ] Re-opening a VID resumes from the saved Clean_processed JSON.
- [ ] Existing tests and new tests pass.
