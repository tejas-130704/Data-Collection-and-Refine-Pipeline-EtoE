# Success Log: Annotation Editor Hosting Runbook

This document is the runbook of methods that worked. For every phase and successful step, exact commands, procedures, working directory, and expected outputs are recorded.

---

## Phase 0 & Phase 1: Placement and Baseline Testing

### Successful Procedures
1. **Repository branch creation:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `git checkout -b feature/editor-hosting`
   - Date: 2026-10-21
   - Output: `Switched to a new branch 'feature/editor-hosting'`

2. **Editor placement:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `mv annotation_editor editor`
   - Date: 2026-10-21
   - Outcome: Placed editor top-level next to `backend/` and `frontend/`.

3. **Baseline test execution:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `editor/.venv/bin/pytest editor/tests`
   - Date: 2026-10-21
   - Output: `40 passed in 0.26s`

4. **Baseline git commit and tag:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `git add editor docs/EDITOR_HOSTING_AGENT_PROMPT.md && git commit -m "baseline(editor): original editor code" && git tag baseline-editor HEAD`
   - Date: 2026-10-21
   - Output: Commit `01a60cf`, tag `baseline-editor`.

### Tried and Failed
*(None in this phase)*

---

## Phase 2 & Phase 3: URL Prefix Support & Production Entrypoint

### Successful Procedures
1. **Editor unit tests:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `editor/.venv/bin/pytest editor/tests`
   - Date: 2026-10-21
   - Output: `46 passed in 0.33s`

2. **Gunicorn import verification:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `python3 -c "import sys; sys.path.insert(0, 'editor'); from app import app; print('App imported successfully:', app)"`
   - Date: 2026-10-21
   - Output: `App imported successfully: <Flask 'app'>`

### Tried and Failed
- **Batch regex replacement of `fetch("/api/...")`:** An initial regex pattern consumed closing quotes but failed to preserve the outer closing parentheses when options objects were passed (`fetch("/api/...", {method: "POST"})`). Fixed with python script that cleanly handles single and multi-argument fetch calls.

---

## Phase 4: Reverse Proxy & Health Metadata

### Successful Procedures
1. **Proxy unit & integration tests:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `/home/kshana/Nagarscan-AI/.venv/bin/pytest tests/test_editor_proxy.py`
   - Date: 2026-10-21
   - Output: `8 passed in 0.40s`

2. **Full backend test suite:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `/home/kshana/Nagarscan-AI/.venv/bin/pytest tests/`
   - Date: 2026-10-21
   - Output: `30 passed in 0.67s`

### Tried and Failed
- **System python missing FastAPI:** Running `python3 -m pytest tests/` used global Python 3.12 without virtualenv packages installed. Succeeded using `/home/kshana/Nagarscan-AI/.venv/bin/pytest`.
- **Sync lambda in mock admin getter:** A synchronous lambda `lambda r: None` caused `TypeError: object NoneType can't be used in 'await' expression`. Solved by checking `inspect.isawaitable` in `resolve_admin`.
- **Dynamic route mounting order in test runner:** `test_server_static_clean_and_point_payload` failed when run after `test_editor_proxy` due to duplicate static route mount precedence in Starlette. Solved by replacing `router.routes` cleanly in the test fixture.

---

## Phase 5 & Phase 6: Orchestration, Scripts, & Frontend

### Successful Procedures
1. **GCP IAM dry-run test:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `./scripts/gcp/setup_storage_iam.sh`
   - Date: 2026-10-21
   - Output: Prints IAM policy binding commands without executing against GCP.

2. **Full test suite execution:**
   - Working Directory: `/home/kshana/Nagarscan-AI-goa`
   - Command: `/home/kshana/Nagarscan-AI/.venv/bin/pytest tests/ && editor/.venv/bin/pytest editor/tests`
   - Date: 2026-10-21
   - Output: 30 passed in `tests/`, 46 passed in `editor/tests/`.
