# Migration Checklist: Porting Annotation Editor Hosting to Nagarscan-ai

Follow this numbered checklist step-by-step to apply the editor hosting changes to the main `Nagarscan-ai` repository.

---

## 1. Pre-Migration Verification
- [ ] Confirm `Clean_processed` overlay is merged or present in target repo (or note that editor outputs will not be overlaid until clean overlay is active).
- [ ] Ensure `python3` (>=3.11) and `pip` are available.
- [ ] Ensure a git branch `feature/editor-hosting` is created from clean `main`.

## 2. Copy Code & Assets
- [ ] Copy the entire `editor/` directory to the repository root:
  ```bash
  cp -r /path/to/editor ./editor
  ```
- [ ] Copy Docker & orchestration files:
  ```bash
  cp /path/to/docker-compose.yml ./docker-compose.yml
  cp -r /path/to/scripts/gcp ./scripts/
  cp /path/to/scripts/dev.* ./scripts/
  ```

## 3. Apply Code Patches in Order
Apply the individual file patches from `docs/editor_hosting/patches/`:
- [ ] `git apply docs/editor_hosting/patches/backend-editor_proxy.py.patch`
- [ ] `git apply docs/editor_hosting/patches/backend-server.py.patch`
- [ ] `git apply docs/editor_hosting/patches/frontend-Dockerfile.patch`
- [ ] `git apply docs/editor_hosting/patches/frontend-src-pages-AdminPanel.js.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-config.py.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-app.py.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-parser-annotation_parser.py.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-requirements.txt.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-static-css-style.css.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-static-js-editor.js.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-static-js-surveys.js.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-templates-index.html.patch`
- [ ] `git apply docs/editor_hosting/patches/editor-tests-test_hosting.py.patch`
- [ ] `git apply docs/editor_hosting/patches/tests-test_editor_proxy.py.patch`

*(Alternatively, apply all at once via `git apply docs/editor_hosting/patches/full.patch`)*

## 4. Install Dependencies & Build
- [ ] In `editor/`:
  ```bash
  python3 -m venv editor/.venv
  editor/.venv/bin/pip install -r editor/requirements.txt
  ```

## 5. Run Verification Tests
- [ ] Run editor unit tests:
  ```bash
  editor/.venv/bin/pytest editor/tests
  ```
  *Expected:* 46 passed.
- [ ] Run backend unit & integration tests:
  ```bash
  pytest tests/test_editor_proxy.py
  ```
  *Expected:* 8 passed.

## 6. Verification with cURL Commands
Start backend and editor, then run:

1. **Unauthenticated browser access (Expect 302 redirect to login):**
   ```bash
   curl -i -H "Accept: text/html" http://localhost:8000/editor
   # Expected: HTTP/1.1 302 Found, Location: /admin/login (or FRONTEND_URL/admin/login)
   ```

2. **Unauthenticated API access (Expect 401 Unauthorized):**
   ```bash
   curl -i http://localhost:8000/editor/api/surveys
   # Expected: HTTP/1.1 401 Unauthorized, {"detail":"Admin login required"}
   ```

3. **Backend health status (Expect editor and storage metadata):**
   ```bash
   curl -s http://localhost:8000/health | jq .editor,.storage
   # Expected: {"enabled":true,"internal_url_reachable":true}
   #           {"data_root_exists":true,"clean_processed_exists":...,"readable":true}
   ```

4. **Authenticated editor access:**
   ```bash
   curl -i -H "Cookie: admin_session_token=VALID_TOKEN" http://localhost:8000/editor/
   # Expected: HTTP/1.1 200 OK, HTML containing window.EDITOR_BASE = "/editor"
   ```

5. **Path traversal safety:**
   ```bash
   curl -i -H "Cookie: admin_session_token=VALID_TOKEN" "http://localhost:8000/editor/foo..bar"
   # Expected: HTTP/1.1 400 Bad Request, {"detail":"Invalid path"}
   ```

## 7. Rollback Steps
If rollback is needed:
1. Revert git commits: `git revert HEAD`
2. Stop running editor service.
3. Remove environment variables `EDITOR_ENABLED` or set to `false`.
