# Agent Prompt: Host the Annotation Editor inside the Nagarscan web app (`/editor`)

Copy everything below the line into your coding agent. Put the **main web repo** (`backend/`, `frontend/`) and the **editor project** (Flask app with `app.py`, `parser/`, `templates/`, `static/`) in the working folder first.

---

## ROLE

You are a senior full-stack engineer (FastAPI, Flask, nginx/Docker, React). You will make the existing Flask annotation editor part of the same deployment as the dashboard, reachable at `/editor`, started together with the rest of the app, and protected by the existing **admin login**.

Priorities, in order:
1. **Do not change how the editor or the dashboard behave** apart from what is listed here.
2. **Keep the diff small and localized**; it will be re-applied by hand to the main `Nagarscan-ai` repo.
3. **Log every change and every method that worked** (see "LOGGING AND DOCUMENTATION"). This is as important as the code.

## BACKGROUND (verified by reading the code)

**Dashboard backend** (`backend/server.py`, FastAPI, uvicorn, port 8080 in Docker, 8000 in dev):
- Admin auth: cookie `admin_session_token`, read by `get_current_admin(request)` (needs `request.state.db`, set by `DbSessionMiddleware`). The cookie is set on the **backend's** origin (`COOKIE_SAMESITE=none`, `COOKIE_SECURE=true` in prod).
- `httpx==0.28.1` is already in `requirements.txt`.
- All API routes live under `/api`. Static data under `/api/local-files/...`.
- The frontend (React + nginx) is **cross-origin** to the backend in production (`REACT_APP_BACKEND_URL`); nginx only serves the SPA (`try_files $uri /index.html`) and does not proxy `/api`. In dev, CRA proxies to `http://localhost:8000`.
- Frontend admin pages: `/admin/login`, `/admin` (`AdminPanel.js`), `/admin/annotate/:surveyId`.

**Editor** (Flask, single process, `app.py`):
- Holds the **open survey in global in-memory state** (`parser_state`, `CONFIG`, image cache). This makes it *stateful*: it must run as **one worker process** (threads are fine). Several worker processes or several instances would each have different in-memory state and break a session.
- The page is served from `templates/index.html`, which loads `/static/css/style.css` and `/static/js/editor.js` using **absolute paths**, and `editor.js` calls `/api/...` with absolute paths (about 17 `fetch` calls plus image URLs). Absolute paths cannot work under a `/editor` prefix, so the editor needs a small prefix change.
- The editor has **no login of its own**. Anything that can reach it can edit and write files.
- It reads `processed/` and writes `Clean_processed/` under `ROOT_DIR` (set in the editor's `.env`). In the target setup `ROOT_DIR` must equal the dashboard's `SURVEY_DATA_ROOT`.

> If the editor does not yet have the survey list / `.env ROOT_DIR` / `Clean_processed` features, **stop and report**. This task assumes they exist.

## TARGET ARCHITECTURE (decided; do not redesign)

```
Browser ──► Backend origin (FastAPI)
              ├── /api/...        existing routes (unchanged)
              └── /editor/...     NEW reverse-proxy route
                      │  1. admin check (get_current_admin)
                      │  2. stream request to the editor service
                      ▼
              Editor service (Flask via gunicorn, 1 worker, N threads, private)
                      │
                      ▼
              SURVEY_DATA_ROOT  (processed/ read, Clean_processed/ write)
```

**Why this design (keep in the docs):**
- *Reverse proxy* = a front door that forwards a URL prefix to another service. The backend already knows who the admin is, so the editor gets login protection for free and needs no cookie tricks across domains.
- The editor stays a **separate process**, so heavy editing never slows the dashboard and the dashboard can still scale to many copies.
- The editor is **private** (not exposed on a public port); the only public door is `/editor` on the backend, behind the admin check.
- The frontend only needs a link.

Rejected options (record in the docs, one line each): (a) mounting Flask inside FastAPI with `a2wsgi`: breaks as soon as the backend runs more than one worker or instance; (b) a public editor on its own domain: needs separate login and cross-site cookies; (c) rewriting the editor in FastAPI: out of scope.

## HARD CONSTRAINTS

- Do NOT change the editor's behaviour, routes' names under its own app, parser, or rendering. Only add the prefix support and the production entrypoint.
- Do NOT change existing backend routes or response shapes. Only add the proxy route, env vars and a health field.
- Editor MUST work both standalone (no prefix, as today) and under `/editor`: the prefix comes from an env var with an empty default.
- Never expose the editor without the admin check. If the check cannot run (no DB, no session), the answer is 401/403, never a pass-through.
- Editor runs with **exactly one gunicorn worker**. Put a comment in the Dockerfile and compose file explaining why.
- Cache/workspace files (parser cache, task logs) stay on **local disk**; only outputs (`Clean_processed` JSON + frames + log) go to the shared data root. Make the workspace location configurable.
- No new third-party dependencies in the backend (use `httpx`). Editor may add `gunicorn`.
- Windows and Linux both work in dev.
- **Least privilege for storage:** one dedicated service account per service, roles granted on the **bucket** (never project-wide), no `storage.admin`, no default compute service account. Only the editor writes under `Clean_processed/`; the backend never writes there.
- Never run `gcloud`/cloud commands against a real project unless the user gave you credentials and a project in this session. By default produce **scripts and commands as templates with a dry-run mode** and mark them "not executed" in the logs.

## ENV VARS (document all in `docs/editor_hosting/ENV_AND_CONFIG.md`)

| Where | Var | Default | Meaning |
|---|---|---|---|
| backend | `EDITOR_ENABLED` | `true` | `false` = `/editor` returns 404, no proxy |
| backend | `EDITOR_INTERNAL_URL` | `http://127.0.0.1:5000` | Where the editor service listens (private) |
| backend | `EDITOR_PROXY_TIMEOUT_SECONDS` | `120` | Upstream timeout (save-all can be slow) |
| backend | `EDITOR_LOGIN_REDIRECT` | `${FRONTEND_URL}/admin/login` | Where an unauthenticated browser navigation is sent |
| editor | `EDITOR_URL_PREFIX` | *(empty)* | `/editor` when behind the proxy |
| editor | `ROOT_DIR` | | Must equal backend `SURVEY_DATA_ROOT` |
| editor | `EDITOR_WORKSPACE_DIR` | `<ROOT_DIR>/Clean_processed/.workspace` | Move to local disk (e.g. `/tmp/editor_ws`) on network mounts |
| editor | `STORAGE_PREFLIGHT` | `true` | Run the write self-test at startup (see Phase 5b) |
| editor | `STORAGE_WRITE_CHECK_FILE` | `<ROOT_DIR>/Clean_processed/.editor_write_check` | Scratch file used by the self-test |
| backend | `SURVEY_DATA_ROOT` | repo root | In production = the mounted bucket path (e.g. `/data`); same path the editor uses as `ROOT_DIR` |
| frontend | `REACT_APP_EDITOR_URL` | `${REACT_APP_BACKEND_URL}/editor/` | Target of the navbar/admin link |

## PHASES (do in order; commit after each; run tests after each)

### Phase 0: Baseline
1. If not a git repo: `git init` and commit the untouched code as `baseline: original code` (do this for the main repo and, if separate, the editor project). The final diff against baseline is what will be ported.
2. Create branch `feature/editor-hosting`.
3. Create `docs/editor_hosting/` and start `CHANGE_LOG.md` and `SUCCESS_LOG.md` (see below). Log this phase.
4. Reply with a 10-15 line summary of what you will change per file, then continue.

### Phase 1: Place the editor in the repo
- Put the editor in a top-level `editor/` folder next to `backend/` and `frontend/` (keep its internal layout; do not modify its code in this phase).
- Verify it still runs standalone exactly as before and its existing tests pass. Record the commands that worked in `SUCCESS_LOG.md`.

### Phase 2: URL-prefix support in the editor (small, mechanical)
- Add `EDITOR_URL_PREFIX` (normalised: empty, or starts with `/`, no trailing `/`).
- Flask: pass the prefix to the template (`{{ prefix }}`); build `/static/...` URLs with it in `templates/index.html`; set `static_url_path` so static files are also reachable as `<prefix>/static/...` when needed.
- `editor.js`: introduce one constant `const BASE = window.EDITOR_BASE || ''` (the template sets `window.EDITOR_BASE = "{{ prefix }}"`), and one helper `apiUrl(path)`. Replace **every** absolute `/api/...` fetch **and every image/asset URL built in JS** (e.g. `img.src`, `new Image().src`, `EventSource`, `window.open`, `location`) with `apiUrl(...)`. Find them all with a grep for `'/api`, `"/api`, `` `/api ``, `/static`, `/frame`, `/image`, then list every replaced occurrence (file, line, before, after) in the docs.
- With the prefix empty, behaviour must be byte-for-byte identical to today.
- Do **not** add a catch-all route to Flask; the proxy strips the prefix before forwarding (see Phase 4), so Flask routes stay unchanged. The prefix is only used to generate URLs.
- Tests: Flask test client renders `/` with and without prefix and asserts the generated `<script src>` / `<link href>` / `EDITOR_BASE`.

### Phase 3: Production entrypoint for the editor
- Make sure `app` can be imported without running `main()` (configuration from `.env`, not CLI), so `gunicorn app:app` works. Keep `python app.py` working.
- `editor/requirements.txt`: add `gunicorn`.
- `editor/Dockerfile` (build context = repo root, same style as `backend/Dockerfile`): Python slim; install requirements; copy `editor/`; non-root user if the base allows; command:
  `gunicorn app:app --bind 0.0.0.0:5000 --workers 1 --threads 8 --timeout 300`
  (comment: one worker because the editor keeps the open survey in memory; the long timeout is for Save All, which renders every frame).
- Add `GET /healthz` to the editor (returns `{"status":"ok"}`, no side effects) for container health checks.
- Tests: `/healthz` returns 200.

### Phase 4: Reverse-proxy route in the backend (the core of the task)
New module `backend/editor_proxy.py` (all new logic here; `server.py` only includes it). Route: `/editor` and `/editor/{path:path}`, all HTTP methods.

Behaviour:
1. If `EDITOR_ENABLED` is false: 404.
2. **Admin check first:** `admin = await get_current_admin(request)`. If none:
   - browser navigation (`Accept` contains `text/html`, method GET): `302` to `EDITOR_LOGIN_REDIRECT`;
   - everything else (fetch/XHR): `401` JSON `{"detail":"Admin login required"}`.
   Log every denial at WARNING (path, method, client IP; never the cookie value).
3. **Forward** to `EDITOR_INTERNAL_URL` with the `/editor` prefix removed: same method, query string and body. Use a single shared `httpx.AsyncClient` (created at startup, closed at shutdown through the existing lifespan) with the configured timeout.
4. **Stream** the response (do not buffer images or large JSON): copy status, content-type and safe headers; drop hop-by-hop headers (`connection`, `keep-alive`, `transfer-encoding`, `upgrade`, `proxy-*`, `te`, `trailer`); do not forward the admin cookie or `Authorization` upstream; add `X-Forwarded-For`, `X-Forwarded-Prefix: /editor`, and `X-Admin-Id`.
5. Upstream errors: connection refused or timeout -> `502`/`504` with a short JSON message and an ERROR log including upstream URL and elapsed ms.
6. Path safety: reject any path containing `..` or backslashes (400).
7. Log one INFO line per proxied request for non-static, non-image paths: `editor_proxy method path status ms admin_id`. Keep image and static requests at DEBUG to avoid noise.
8. Include the router in `server.py` with the smallest possible edit, and add `editor: {enabled, internal_url_reachable}` to the `/health` payload (reachability check with a 1 s timeout against `/healthz`, never blocking startup).

Tests (FastAPI `TestClient` + a fake upstream via `httpx.MockTransport` or a tiny local Flask app): no cookie -> 302/401; valid admin cookie -> forwarded and body/headers returned; prefix stripped (`/editor/api/x` becomes `/api/x` upstream); POST body forwarded; admin cookie not leaked upstream; upstream down -> 502; `EDITOR_ENABLED=false` -> 404; `..` path -> 400; a 2 MB response streams correctly.

### Phase 5: Run everything together
- **`docker-compose.yml`** at repo root with services `backend`, `editor`, `frontend`:
  - `editor`: built from `editor/Dockerfile`; **no published port** (only reachable inside the compose network); volume: the data root mounted at the same path as for the backend; env `ROOT_DIR`, `EDITOR_URL_PREFIX=/editor`, `EDITOR_WORKSPACE_DIR=/tmp/editor_ws`; healthcheck on `/healthz`.
  - `backend`: `EDITOR_INTERNAL_URL=http://editor:5000`; `depends_on` editor (healthy); data root mounted (read/write needed so `Clean_processed` is visible).
  - `frontend`: as today.
  - A short comment on each service explaining non-obvious lines.
- **Dev one-command start:** add `scripts/dev.sh` and `scripts/dev.ps1` that start backend (port 8000), editor (port 5000, `EDITOR_URL_PREFIX=/editor`) and frontend with one command, stop all on Ctrl+C, and print the URLs. Keep it simple (background processes plus trap/cleanup).
- **Cloud Run / other hosts (documentation only, do not deploy):** write `docs/editor_hosting/DEPLOY.md` with two supported options and exact `gcloud` commands:
  1. *Separate private editor service* (`--max-instances=1 --no-allow-unauthenticated --ingress=internal`), with the backend calling it with an ID token. Describe the extra code needed for that (add as an optional, off-by-default env flag only if it is a few lines; otherwise document it as future work).
  2. *Sidecar container in the backend service* sharing `localhost`: simplest, but then the backend cannot scale beyond 1 instance because each instance would own a separate editor state. State this clearly.
  Include the GCS-mount warning: keep `EDITOR_WORKSPACE_DIR` on local disk; shared mount only for outputs.

### Phase 5b: Production storage permissions and write configuration (cloud drive)

**Why:** in production the data lives in a Cloud Storage bucket mounted into the containers (Cloud Run + Cloud Storage FUSE, `SURVEY_DATA_ROOT` / `ROOT_DIR` point at the mount). If the service account lacks write permission, the editor would start fine and then fail on the first Save. This phase makes writing work, safe and verifiable.

**Facts to rely on (from the current Google Cloud docs; re-check the live pages and record the versions you used in `SUCCESS_LOG.md`):**
- A Cloud Run volume mount of a bucket uses the service identity. **Read-only access = `roles/storage.objectViewer`; if the service must also write, grant `roles/storage.objectUser` instead.**
- A volume can be mounted read-only (`readonly=true`) and takes mount options (cache TTLs etc.). Cloud Run uses a stat cache with a default TTL of **60 seconds**, so new files written by the editor can take up to about a minute to become visible to the backend.
- Cloud Storage FUSE has **no file locking and no concurrency control: when several writers replace the same file, the last write wins.** It is not fully POSIX. Patching a file re-uploads the whole file.

**Step 0: detect the production environment.** Read `Dockerfile`s, any `cloudbuild*.yaml`, `.github/workflows`, `*.sh`, `README`, and the `K_SERVICE` / `SURVEY_DATA_ROOT` usage in `server.py`. Write what you found (Cloud Run + GCS FUSE, or VM/compose with a disk) into `OPEN_QUESTIONS.md`. Implement for what the repo shows (Cloud Run + bucket is strongly implied) and keep the compose/VM variant working. Do not guess project, region or bucket names: use placeholders `PROJECT_ID`, `REGION`, `BUCKET`.

**A. IAM design (document in `docs/editor_hosting/STORAGE_PERMISSIONS.md` and implement as a script).** Use this matrix, adjusted to what you verify in the code:

| Identity | Bucket role | Why |
|---|---|---|
| `sa-annotation-editor` (editor service) | `roles/storage.objectUser` on the data bucket | reads `processed/`, writes `Clean_processed/` (JSON, frames, logs); needs create/overwrite/delete/list |
| `sa-dashboard-backend` (backend service) | `roles/storage.objectViewer`, **plus** `roles/storage.objectUser` only if it still writes `processed/<campaign>/global_*.json` (the campaign cache does) | check `campaign_cache._write_atomic`; if it writes, objectUser is required, otherwise keep viewer-only |
| backend -> private editor (only for the "separate private service" option) | `roles/run.invoker` on the editor service, granted to `sa-dashboard-backend` | lets the backend call the non-public editor |

Rules: uniform bucket-level access on; grant at **bucket** level; no `allUsers`/`allAuthenticatedUsers`; no keys or JSON key files anywhere (use the attached service account / workload identity). Optional hardening, only if you can verify the syntax in the current IAM Conditions docs: restrict the editor's write role to object names under the `Clean_processed/` prefix and keep the rest read-only. Describe it in the docs as optional and mark it "not executed".

**B. Scripts (templates, dry-run by default):**
- `scripts/gcp/setup_storage_iam.sh`: creates the two service accounts if missing, grants the roles above on the bucket, prints every command first; executes only with `--apply`. Idempotent (safe to re-run).
- `scripts/gcp/deploy_commands.md` (or `.sh`): `gcloud run deploy` for backend and editor using `--service-account`, `--add-volume name=data,type=cloud-storage,bucket=BUCKET` and `--add-volume-mount volume=data,mount-path=/data`, `--max-instances=1` for the editor, memory sized for the editor (see D), and the env vars from the table. Include `readonly=true` on the **backend's** volume only if the backend does not write the cache.
- Mount options: read the current mount-options page; set UID/GID/file-mode/dir-mode options so the **non-root container user can write** the mount, and choose the stat-cache TTL deliberately (document the trade-off: lower TTL = backend sees editor output sooner, more API calls). Record the exact options that worked.

**C. Make the editor's saves robust on a bucket mount (code, in the editor):**
1. **Startup preflight** (`STORAGE_PREFLIGHT=true`): create the folder, write `STORAGE_WRITE_CHECK_FILE`, read it back, delete it. Log one clear line: `storage write check OK` or `storage write check FAILED: <errno/message>. Check the service account has roles/storage.objectUser on the bucket and the mount is not read-only.` Never crash the process on failure; keep serving and report it.
2. Expose the result: `GET /healthz` adds `storage_writable: true|false` (cached, re-checked at most every 60 s), and the survey-list API (`/api/surveys`) adds `storage: {"writable": bool, "message": str}`. The list screen shows a clear red banner when `writable` is false and disables saving. No other UI change.
3. **Write path for the output JSON:** write the file in one pass to its final path, then **re-read and parse it** and log size and frame count; return an error to the UI if verification fails. Do **not** rely on temp-file-then-rename being atomic on the mount unless you tested it on a real FUSE mount and recorded the result; if you keep rename, the verify step stays.
4. **Many small files:** "Save All" renders and writes every frame, which is slow on a bucket mount. Measure it (on a real mount if you have one, otherwise document that it was not measured). If the measured time is unreasonable, render to the local workspace first and copy to the mount with a small thread pool, logging progress (`copied 120/412 frames`). Make this a code path controlled by an env var, default off until measured. Record the measurement in `SUCCESS_LOG.md`.
5. Never write anywhere on the mount except `Clean_processed/survey<n>/VID_X/{frames/, VID_X.json}` and the task log folder; keep the parser cache and temp files in `EDITOR_WORKSPACE_DIR` on local disk.
6. Concurrency: because the mount has no locking, document and enforce **one editor instance and one writer per VID folder**: `--max-instances=1` for the editor, gunicorn `--workers 1`. The backend must never write under `Clean_processed/`.

**D. Memory and local disk on Cloud Run:** the container's writable filesystem and the FUSE caches count against the container memory limit (verify on the current docs). The editor's parser cache and image cache live in `EDITOR_WORKSPACE_DIR`; size the editor's memory for the largest survey JSON and document the number you chose and how you estimated it.

**E. Backend side:** add `storage: {"data_root_exists": bool, "clean_processed_exists": bool, "readable": bool}` to the backend `/health` payload (read check only; never write from the health check). Keep the existing health fields.

**F. Tests (no real cloud needed):**
- Preflight succeeds on a writable temp dir; fails cleanly on a read-only dir (simulate with permissions or a mocked `OSError`) and the app keeps running.
- `/healthz` and `/api/surveys` report `writable: false` with a useful message in that case.
- Saved JSON is verified after write; a simulated short/corrupt write is detected and reported.
- The IAM script in dry-run mode prints the expected commands and runs nothing (assert with a stubbed `gcloud` on `PATH`).
- Document in `TEST_REPORT.md` what could only be verified on the real bucket, and add a **manual verification checklist** for the deployer: (1) deploy with the script, (2) open `/editor/`, (3) the red banner is absent, (4) save a survey, (5) confirm `Clean_processed/survey<n>/VID_X/` exists in the bucket (`gcloud storage ls`), (6) after the stat-cache TTL the dashboard shows the Clean data, (7) revoke the editor's role and confirm the banner appears.

### Phase 6: Frontend link (minimal)
- Add an **"Annotation Editor"** link, visible to admins only, in `AdminPanel.js` (and in `Navbar.js` if an admin-only area exists there). It opens `REACT_APP_EDITOR_URL` (default `${REACT_APP_BACKEND_URL}/editor/`; in dev `/editor/` through the CRA proxy) in a **new tab**.
- Dev proxy: make `/editor` reach the backend in CRA (check how `"proxy"` in `package.json` or `src/setupProxy.js` is configured; add `/editor` if needed; keep it a few lines).
- Add `ARG REACT_APP_EDITOR_URL` to `frontend/Dockerfile` next to the other build args.
- No other frontend changes.

### Phase 7: End-to-end verification
Run the full stack (compose, or the dev script) against a **fake data root** with 2 surveys under `processed/survey<n>/VID_X/` (use the editor's test fixture). Verify and record:
1. `/editor/` without login: redirected to the admin login (browser) / 401 (fetch).
2. Log in as admin; open `/editor/`: survey list loads; static files and every API call go through `/editor/...` (check the browser network log for any request that escapes the prefix; there must be none).
3. Open a survey, draw/edit a box, save: `Clean_processed/survey<n>/VID_X/` appears in the shared data root.
4. The dashboard backend then serves that survey from `Clean_processed` (this relies on the earlier Clean_processed overlay feature; if absent, skip and note it).
5. Kill the editor container: dashboard still works; `/editor` returns 502 with a clear message; `/health` reports editor unreachable.
6. Restart the stack with one command and confirm everything comes back.
7. Storage: run with a read-only data root and confirm the red banner, the `storage_writable:false` health field and the clear log line; then with a writable root and confirm the saved JSON passes the post-write verification.
8. Confirm a second concurrent admin tab does not corrupt state, or document the limitation (single open survey at a time).

## LOGGING AND DOCUMENTATION (mandatory)

Create `docs/editor_hosting/`:

1. **`CHANGE_LOG.md`**: append-only, **one entry per change** (not just per phase), newest last. Each entry:
   - timestamp, phase, commit hash
   - files touched
   - **what changed** and **why**
   - **result** (`SUCCESS` / `FAILED` / `PARTIAL`) with evidence (test name, command output summary)
2. **`SUCCESS_LOG.md`**: the **runbook of methods that worked**. For every step that succeeded, record the **exact command or procedure**, its working directory, the expected output, and the date. Also record, in a short "Tried and failed" section per phase, anything that did **not** work and why, so nobody repeats it. This file must be enough for someone else to reproduce the whole setup from scratch.
3. **`files/<path-with-dashes>.md`**: one per new or changed file, each with: status (new/modified), why, summary bullets, symbols added/modified/removed (signature and approximate line range), the exact `diff` block, callers affected and how verified, env vars, tests, and **port notes for Nagarscan-ai** (likely conflicts, what to re-check).
4. **`ENV_AND_CONFIG.md`**: every env var, default, example `.env` lines for backend, editor, frontend.
5. **`DEPLOY.md`**: as described in Phase 5.
5b. **`STORAGE_PERMISSIONS.md`**: the IAM matrix, why each role, the mount options chosen, the FUSE limitations (no locking, last write wins, stat-cache delay), the manual verification checklist, and how to roll back permissions.
6. **`TEST_REPORT.md`**: list of tests, commands, results, and what could not be tested.
7. **`MIGRATION_CHECKLIST.md`**: numbered steps to apply this to the main repo (copy `editor/`, apply patches in order, set env, build, start, verify with exact `curl` commands, roll back).
8. **`patches/`**: `full.patch` (`git diff baseline..HEAD`) plus one `.patch` per file.
9. **`OPEN_QUESTIONS.md`**: assumptions and anything not verified.

**Runtime logging in the code** (separate from the docs): the proxy logs as specified in Phase 4; the editor logs a startup line with `ROOT_DIR`, `EDITOR_URL_PREFIX`, workspace dir and worker/thread info; both use the existing logging style of their app. Never log cookies, tokens or file contents.

A task is **not done** until: every changed file has a `files/*.md` entry; `CHANGE_LOG.md` has an entry for every commit; `SUCCESS_LOG.md` lets a fresh machine reproduce the setup; and the documented file list equals `git diff --name-only baseline..HEAD` (verify with a script and paste the output into `TEST_REPORT.md`).

## ACCEPTANCE CHECKLIST

- [ ] One command starts backend, editor and frontend (compose) and one command does it for dev.
- [ ] `/editor/` is reachable only after admin login; unauthenticated requests never reach the editor.
- [ ] Editor is not exposed on any public port.
- [ ] No request from the editor page escapes the `/editor` prefix (verified in the browser network log).
- [ ] Editor with an empty prefix behaves exactly like the original standalone app.
- [ ] Editor runs with exactly 1 gunicorn worker; a comment explains why.
- [ ] Saved output appears under `<data root>/Clean_processed/survey<n>/VID_X/`.
- [ ] Editor down: dashboard fine, `/editor` shows a clean 502, `/health` reports it.
- [ ] Editor and backend run under separate service accounts with the minimal bucket roles; no keys, no project-wide roles, no public access.
- [ ] Editor startup write check passes on a writable root and reports a clear, actionable message when permission is missing; the UI shows a banner and blocks saving.
- [ ] Saved JSON is re-read and verified after every write.
- [ ] Only the editor writes under `Clean_processed/`; one editor instance, one worker.
- [ ] IAM and deploy scripts exist, are dry-run by default and are logged as "not executed" unless real credentials were provided.
- [ ] Admin-only "Annotation Editor" link opens `/editor/` in a new tab.
- [ ] All tests pass; docs and logs complete as specified.

## OUTPUT FORMAT

- Work phase by phase; after each phase give 2-3 lines: what was done, test result, and the `CHANGE_LOG.md` entry id.
- Final report: files created/changed, how to start everything, env vars, assumptions, and anything that conflicts with this plan with a proposed fix. If the real code contradicts the plan, stop and say so instead of improvising.
- Do not add features that are not in this plan.
