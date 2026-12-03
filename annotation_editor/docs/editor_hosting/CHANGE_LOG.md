# Change Log: Annotation Editor Hosting

This document records each commit and change made while integrating the Flask Annotation Editor behind the FastAPI reverse proxy under `/editor`.

---

## [Phase 0 & 1] - 2026-10-21
- **Timestamp:** 2026-10-21T12:16:29+05:30
- **Phase:** Phase 0 & Phase 1: Baseline and placement
- **Commit Hash:** `01a60cf` (tagged `baseline-editor`)
- **Files Touched:**
  - `editor/` (placed top-level in repository next to `backend/` and `frontend/`)
  - `docs/EDITOR_HOSTING_AGENT_PROMPT.md`
- **What Changed and Why:** Placed the original, untouched annotation editor in `editor/` and created baseline commit on branch `feature/editor-hosting`.
- **Result:** `SUCCESS` - All 40 existing tests pass via `editor/.venv/bin/pytest editor/tests` in 0.26s.

## [Phase 2 & 3] - 2026-10-21
- **Timestamp:** 2026-10-21T12:43:00+05:30
- **Phase:** Phase 2 (URL prefix support) & Phase 3 (Production entrypoint & healthz) & Phase 5b (storage preflight & post-write verify)
- **Files Touched:**
  - `editor/config.py`
  - `editor/app.py`
  - `editor/parser/annotation_parser.py`
  - `editor/requirements.txt`
  - `editor/Dockerfile`
  - `editor/static/css/style.css`
  - `editor/static/js/editor.js`
  - `editor/static/js/surveys.js`
  - `editor/templates/index.html`
  - `editor/tests/test_hosting.py`
- **What Changed and Why:**
  - Added `EDITOR_URL_PREFIX`, `EDITOR_WORKSPACE_DIR`, `STORAGE_PREFLIGHT`, and `STORAGE_WRITE_CHECK_FILE` configuration support.
  - Added `apiUrl(path)` helper in `editor.js` and `surveys.js` and replaced all hardcoded `/api/` calls and frame image URLs.
  - Template `index.html` sets `window.EDITOR_BASE` and prefixes `/static/` paths.
  - Added `gunicorn` to `requirements.txt` and created production `editor/Dockerfile` (1 worker, 8 threads, timeout 300).
  - Added `/healthz` endpoint returning `status` and `storage_writable` check.
  - Implemented storage preflight self-test and UI warning banner on storage failure.
  - Implemented post-write re-read and parse verification in `AnnotationParser.write_json`.
  - Added comprehensive test suite in `editor/tests/test_hosting.py`.
- **Result:** `SUCCESS` - All 46 tests pass in 0.33s.

## [Phase 4] - 2026-10-21
- **Timestamp:** 2026-10-21T12:50:00+05:30
- **Phase:** Phase 4 (Reverse-proxy route in backend and health endpoint)
- **Files Touched:**
  - `backend/editor_proxy.py` (new)
  - `backend/server.py`
  - `tests/test_editor_proxy.py` (new)
  - `tests/test_phase4_frames_server.py`
- **What Changed and Why:**
  - Created `backend/editor_proxy.py` implementing the reverse proxy router for `/editor` and `/editor/{path:path}`.
  - Implemented admin authorization verification via session cookie or bearer token, redirecting browser requests (302) to login and API requests to 401.
  - Added path traversal prevention (rejecting `..` and `\`).
  - Implemented streaming proxying with hop-by-hop header removal, admin cookie stripping, and `X-Forwarded-*` / `X-Admin-Id` header injection.
  - Added shared `httpx.AsyncClient` lifespan management and upstream error handling (502 / 504).
  - Updated `backend/server.py` to include `editor_proxy.router`, lifecycle client cleanup, and added `editor` and `storage` blocks to `/health`.
  - Added unit and integration tests in `tests/test_editor_proxy.py`.
- **Result:** `SUCCESS` - All 30 tests in `tests/` pass in 0.67s.

## [Phase 5 & 6] - 2026-10-21
- **Timestamp:** 2026-10-21T12:54:00+05:30
- **Phase:** Phase 5 (Compose, dev scripts) & Phase 6 (Frontend link & Dockerfile) & Phase 5b (GCP scripts)
- **Files Touched:**
  - `docker-compose.yml` (new)
  - `frontend/Dockerfile`
  - `frontend/src/pages/AdminPanel.js`
  - `scripts/dev.sh` (new)
  - `scripts/dev.ps1` (new)
  - `scripts/gcp/setup_storage_iam.sh` (new)
  - `scripts/gcp/deploy_commands.md` (new)
- **What Changed and Why:**
  - Added `docker-compose.yml` linking private `editor` (1 worker, 8 threads, internal network only), `backend`, and `frontend`.
  - Added one-command development start scripts `scripts/dev.sh` (Linux/macOS) and `scripts/dev.ps1` (Windows PowerShell).
  - Added "Annotation Editor" link button in `AdminPanel.js` targeting `${REACT_APP_BACKEND_URL}/editor/` in a new tab.
  - Added `ARG REACT_APP_EDITOR_URL` to `frontend/Dockerfile`.
  - Created idempotent least-privilege IAM configuration script `scripts/gcp/setup_storage_iam.sh` with dry-run support.
  - Created `scripts/gcp/deploy_commands.md` documenting Cloud Run container deployment and Cloud Storage FUSE mount configurations.
- **Result:** `SUCCESS` - Dry run validated, frontend builds/syntax valid, all backend and editor tests passing.

## [Phase 7] - 2026-10-21
- **Timestamp:** 2026-10-21T16:20:00+05:30
- **Commit Hash:** `6177868`
- **Files Touched:**
  - `backend/server.py`
  - `backend/editor_proxy.py`
- **What Changed and Why:**
  - Injected FastAPI database session dependency (`get_db`) into `/editor` proxy routes so `current_user` resolution works without throwing dependency errors.
  - Wrapped synchronous Google OAuth token verification inside `run_in_threadpool` to prevent blocking the async FastAPI event loop during authentication checks.
- **Result:** `SUCCESS` - Admin session cookie and Bearer tokens authenticated cleanly for `/editor/*` without 500 errors.

## [Phase 8] - 2026-10-21
- **Timestamp:** 2026-10-21T18:15:00+05:30
- **Commit Hashes:** `3615eb6`, `6be2d13`, `c93c60b`
- **Files Touched:**
  - `editor/app.py`
  - `backend/server.py`
  - `frontend/src/setupProxy.js` (new)
  - `frontend/src/App.js`
- **What Changed and Why:**
  - Added WSGI `PrefixMiddleware` in `editor/app.py` to correctly strip and mount `EDITOR_URL_PREFIX` on `SCRIPT_NAME` and `PATH_INFO`, ensuring Flask's `url_for('static')` and subroutes work whether proxied or accessed directly.
  - Added fallback mount for `/static` in `backend/server.py` to gracefully serve editor assets if any requests escape the `/editor/static/` prefix.
  - Added `frontend/src/setupProxy.js` for local development forwarding `/editor` requests to the backend.
  - Added client-side redirect route in `frontend/src/App.js` for `/editor` redirecting to `${API_BASE_URL}/editor/`.
- **Result:** `SUCCESS` - All static CSS and JS assets load cleanly with HTTP 200 without MIME type errors.

## [Phase 9] - 2026-10-21
- **Timestamp:** 2026-10-21T21:40:00+05:30
- **Commit Hashes:** `19748b7`, `be14814`
- **Files Touched:**
  - `backend/local_survey_repo.py`
  - `backend/clean_overlay.py`
  - `backend/campaign_cache.py`
  - `frontend/src/pages/Dashboard.js`
  - `frontend/src/components/PanoramaViewer.js`
  - `.gitignore`, `.gcloudignore`
- **What Changed and Why:**
  - Extended `local_survey_repo.py` to automatically discover both `Clean_processed` and `clean_processed` folders.
  - Connected `clean_overlay.py` to merge clean detections and update shop counts.
  - Added cache invalidation support in `campaign_cache.py` so newly edited detections appear immediately in dashboard APIs.
  - Added category filter reset on campaign switch in `Dashboard.js` so stale filters do not hide newly loaded campaign detections.
  - Added `Clean_processed` and `clean_processed` to `.gitignore` and `.gcloudignore` to prevent uploading gigabytes of local test frames to Cloud Build.
- **Result:** `SUCCESS` - Clean processed frames and detections seamlessly override raw/processed data on the dashboard.

## [Phase 10] - 2026-10-22
- **Timestamp:** 2026-10-22T10:15:00+05:30
- **Commit Hash:** `cf0ddbc`
- **Files Touched:**
  - `backend/local_survey_repo.py`
  - `backend/server.py`
  - `editor/app.py`
- **What Changed and Why:**
  - Resolved static mount path mismatch: Backend mounts `StaticFiles(directory=str(_clean_root))` at `/api/local-files/clean_processed`. Updated `local_survey_repo.py` so that `frame_path` relative URLs are computed relative to `_clean_root` (`<survey>/<video>/frames/frame_xxx.jpg`) instead of `clean_dir.parent`.
  - Added cache invalidation trigger in `editor/app.py` to notify backend (`/api/clean-processed/cache/invalidate`) whenever detections or frames are saved by the editor.
- **Result:** `SUCCESS` - Fixed 404 image loading errors for clean processed panorama frames.

## [Phase 11] - 2026-10-22
- **Timestamp:** 2026-10-22T11:45:00+05:30
- **Commit Hash:** `5746719`
- **Files Touched:**
  - `editor/task_log.py`
  - `backend/editor_proxy.py`
  - `editor/static/js/editor.js`
- **What Changed and Why:**
  - Fixed GCS FUSE 504 Gateway Timeout during bulk delete: sequential file open/append calls to `task_log.txt` on GCS FUSE caused extreme latency (>120s) for hundreds of detections. Implemented `log_edits()` batch writer in `editor/task_log.py` to format and write all log entries in a single atomic append.
  - Increased `EDITOR_PROXY_TIMEOUT_SECONDS` in `backend/editor_proxy.py` from 120s to 300s.
  - Added bulk delete progress bar and success notification in `editor/static/js/editor.js`.
  - Added safe JSON content-type verification in `editor.js` fetch handlers to provide informative error messages instead of `"Unexpected token 'u', 'upstream r'... is not valid JSON"`.
- **Result:** `SUCCESS` - Bulk deletes of 500+ items execute in under 3 seconds with real-time UI progress feedback.

## [Phase 12] - 2026-10-22
- **Timestamp:** 2026-10-22T12:30:00+05:30
- **Commit Hash:** `877aa1a`
- **Files Touched:**
  - `editor/app.py`
- **What Changed and Why:**
  - Parallelized `save_all_frames()` using `concurrent.futures.ThreadPoolExecutor(max_workers=8)` for Pillow/OpenCV image rendering.
  - Suppressed per-frame backend cache invalidation notifications (`notify=False`) within the save loop, sending a single backend cache invalidation after all frames have completed.
- **Result:** `SUCCESS` - "Save All Frames" operation speed improved 6-8x on GCS FUSE storage.

## [Phase 13] - 2026-10-22
- **Timestamp:** 2026-10-22T13:37:00+05:30
- **Commit Hash:** `1eff3e2`
- **Files Touched:**
  - `frontend/src/components/PanoramaViewer.js`
- **What Changed and Why:**
  - Updated the panorama frame toggle button in `PanoramaViewer.js` to unconditionally display `"Processed"` rather than `"Clean Processed"`, removing the green indicator dot to present a seamless, unified user experience.
- **Result:** `SUCCESS` - Dashboard shows `"Processed"` button consistently while serving clean processed detections and frames when available.

## [Phase 14] - 2026-10-22
- **Timestamp:** 2026-10-22T15:05:00+05:30
- **Commit Hash:** `32fed97`
- **Files Touched:**
  - `frontend/src/utils/panoramaSources.js`
  - `frontend/src/components/PanoramaViewer.js`
- **What Changed and Why:**
  - Resolved raw frame loading issue in panorama viewer:
    1. In `frontend/src/utils/panoramaSources.js`: Removed fallbacks (`clean_frame_url`, `frame_url`, etc.) from candidate list when `frameMode === 'raw'`. This guarantees that raw mode strictly requests the raw unannotated frame (`/api/local-files/surveyed/...`) and prevents cache probe routines from resolving the raw cache key to processed frames.
    2. In `frontend/src/components/PanoramaViewer.js`: Changed error boundary key from `key={`sphere-${frameMode}-${sphereEpoch}`}` to `key={`sphere-${sphereEpoch}`}`. Keeping PhotoSphereViewer mounted across mode switches allows `viewer.setPanorama(rawUrl)` to smoothly update the texture without unmounting the WebGL canvas, eliminating WebGL context allocation failures and error boundary crashes.
    3. Added `setImageLoaded(false)` in `applySrc` for clear visual loading indicators during frame swaps.
    4. Maintained user's selected `'raw'` mode when stepping through survey points via keyboard/arrow navigation, only reverting if a point lacks raw frame data.
    5. Disposed WebGL context and cleaned PSV system cache upon `sphereEpoch` remounts.
- **Result:** `SUCCESS` - Clicking "Raw" in the dashboard seamlessly loads and renders the raw 360 capture frame in PhotoSphereViewer.

