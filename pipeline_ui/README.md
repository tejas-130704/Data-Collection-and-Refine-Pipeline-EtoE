# pipeline_ui: Flask API + UI (standalone module)

## Run (demo, no pipeline needed)
```
python -m pipeline_ui.tools.make_demo /tmp/pui_demo
python -m pipeline_ui.app --base /tmp/pui_demo/data --root /tmp/pui_demo/root --mock
# open http://127.0.0.1:5055/pipeline/
```
`--mock` launches `tools/fake_run.py` instead of `run.py` (it creates real files on disk and writes `survey.json` / `events.jsonl`).
Real use: `--base <pipeline>/data --root <pipeline>` (without `--mock`). Requires Flask only (psutil optional).

## Mount into another Flask app
```python
from pipeline_ui import create_blueprint
app.register_blueprint(create_blueprint(BASE_DIR, PIPELINE_ROOT, url_prefix="/pipeline", auth_hook=None))
```
`auth_hook()` runs before every request; return a Response to deny. Run without the Flask reloader (the scheduler thread must exist once).

## CLI contract the pipeline side must implement later (what the UI launches)
```
python run.py --survey N --phases 0,1,2 [--only P=a,b ...] [--force] [--param P.key=value ...]
```
- `--only 3=segA,segB` per phase; tokens `rec:<recording>` mean "all segments produced from that recording".
- `--param 2.max_speed=30`, lists are comma-joined, bools `true|false`.
- Process writes `logs/survey<N>/survey.json` + `events.jsonl` (schema 1, see `tools/fake_run.py`) and touches `$PIPELINE_JOB_DIR/heartbeat` every few seconds.

## Behaviour implemented
- Disk-truth scanner (scandir, mtime-cached, thread pool), roll-up chips, overlay from running job and `survey.json`.
- Plan (preview) -> execute with hash check: reprocess, delete (suffix rule, typed confirm, trash), resume from start / where it stopped, create survey, single phase with form.
- Phase range rule (gap fill, backward extension if inputs missing, forced 3-4 when re-cleaning replaces segments, "outdated" warning with Include).
- Insv rescheduling lookup: `insv/` -> `ignored/insv/<S>` -> `done_insv/<S>` (moved back before the run).
- Job queue (one at a time), detached processes (`core/jobwrap.py`), cancel, heartbeat/pid recovery, dedup, per-survey lock.
- Trash with restore + TTL purge. Name validation blocks path traversal.

## Assumptions to confirm against the real code
1. Recording stem == insv stem == mp4 stem == gps/cleaned json stem; segment name starts with its recording stem + `_` (see `core/names.rec_of`).
2. `done_insv/<S>/` and `ignored/insv/<S>/` hold `<stem>.insv`; inbox `insv/` is flat.
3. Detection is "done" when `processed/<S>/<seg>/<seg>.json` exists and frames are present (refine when the Recorder writes markers).
4. Phase param names/defaults in `core/phases.py` are placeholders (None = pipeline default).
5. Not built yet: "outdated" green-with-dot chip logic, pipeline-side Recorder/webp stage, autocompleting `--only` handling in `run.py`.
