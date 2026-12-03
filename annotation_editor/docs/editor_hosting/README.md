# Annotation Editor Hosting Documentation (`/editor`)

This directory contains complete documentation, runbooks, file analyses, migration checklists, and patches for hosting the Flask Annotation Editor behind the FastAPI reverse proxy under `/editor`.

---

## 1. Purpose & Architecture Summary

The Flask Annotation Editor has been integrated into the unified Nagarscan web application deployment:
- **Unified Origin & Port:** The editor is reachable under `/editor/` on the main FastAPI backend origin (`http://backend:8080/editor/`).
- **Zero Public Exposure:** The editor runs privately on an internal network (`http://editor:5000` or private Cloud Run service) without any publicly accessible ports.
- **Admin Authentication:** The reverse proxy verifies the admin session cookie (`admin_session_token`) or Bearer token before forwarding. Unauthenticated browser requests are redirected (302) to `${FRONTEND_URL}/admin/login`, while API requests receive 401 Unauthorized.
- **Stateful Isolation:** The editor is pinned to **1 worker** (`--workers 1` with multiple threads) because it maintains the active survey in process memory.
- **FUSE Mount Safety:** Outputs write directly to `<ROOT_DIR>/Clean_processed/survey<n>/VID_X/`. Every output JSON is verified immediately post-write via re-reading and parsing. Storage preflight checks provide early warning banners in the UI if the bucket mount is unwritable.

---

## 2. Directory Contents

- **`FULL_MIGRATION_GUIDE.md`**: **Master Migration Guide** — Complete end-to-end instructions for porting to the main `Nagarscan-AI` repository.
- **`README.md`**: Architectural overview and file inventory.
- **`CHANGE_LOG.md`**: Commit-by-commit changelog across all phases (Phases 0 through 13).
- **`SUCCESS_LOG.md`**: Runbook of verified procedures and exact commands.
- **`ENV_AND_CONFIG.md`**: Reference of all environment variables and configuration examples.
- **`DEPLOY.md`**: Deployment guide for Google Cloud Run (separate private service vs sidecar).
- **`STORAGE_PERMISSIONS.md`**: IAM permissions, Cloud Storage FUSE mount options, and runbook.
- **`MIGRATION_CHECKLIST.md`**: Numbered step-by-step migration guide for the main repo.
- **`TEST_REPORT.md`**: Complete test report, verification script output, and coverage details.
- **`OPEN_QUESTIONS.md`**: Environment assumptions and cloud considerations.
- **`patches/`**: Complete `full_code.patch`, `full.patch`, and per-file `.patch` files.
- **`files/`**: Per-file markdown analysis for modified and added files.

---

## 3. Changed Files Inventory

The following 21 files have been added or modified since `baseline-editor`:

1. `backend/editor_proxy.py` ([docs](files/backend-editor_proxy.py.md))
2. `backend/server.py` ([docs](files/backend-server.py.md))
3. `docker-compose.yml` ([docs](files/docker-compose.yml.md))
4. `editor/Dockerfile` ([docs](files/editor-Dockerfile.md))
5. `editor/app.py` ([docs](files/editor-app.py.md))
6. `editor/config.py` ([docs](files/editor-config.py.md))
7. `editor/parser/annotation_parser.py` ([docs](files/editor-parser-annotation_parser.py.md))
8. `editor/requirements.txt` ([docs](files/editor-requirements.txt.md))
9. `editor/static/css/style.css` ([docs](files/editor-static-css-style.css.md))
10. `editor/static/js/editor.js` ([docs](files/editor-static-js-editor.js.md))
11. `editor/static/js/surveys.js` ([docs](files/editor-static-js-surveys.js.md))
12. `editor/templates/index.html` ([docs](files/editor-templates-index.html.md))
13. `editor/tests/test_hosting.py` ([docs](files/editor-tests-test_hosting.py.md))
14. `frontend/Dockerfile` ([docs](files/frontend-Dockerfile.md))
15. `frontend/src/pages/AdminPanel.js` ([docs](files/frontend-src-pages-AdminPanel.js.md))
16. `scripts/dev.ps1` ([docs](files/scripts-dev.ps1.md))
17. `scripts/dev.sh` ([docs](files/scripts-dev.sh.md))
18. `scripts/gcp/deploy_commands.md` ([docs](files/scripts-gcp-deploy_commands.md.md))
19. `scripts/gcp/setup_storage_iam.sh` ([docs](files/scripts-gcp-setup_storage_iam.sh.md))
20. `tests/test_editor_proxy.py` ([docs](files/tests-test_editor_proxy.py.md))
21. `tests/test_phase4_frames_server.py` ([docs](files/tests-test_phase4_frames_server.py.md))

---

## 4. How to Apply & How to Roll Back
- **To apply:** Follow `MIGRATION_CHECKLIST.md` or apply `patches/full.patch`.
- **To roll back:** Revert the commits or set `EDITOR_ENABLED=false` in the backend environment.
