# Test Report: Annotation Editor Hosting

This document details the test execution, automated test suites, parity checks, and verification results for the Annotation Editor reverse-proxy hosting and Cloud Storage integration.

---

## 1. Test Execution Commands & Environment

- **Editor Tests Runner:** Python 3.12 (`editor/.venv/bin/pytest`)
- **Backend Tests Runner:** Python 3.12 (`/home/kshana/Nagarscan-AI/.venv/bin/pytest`)
- **OS Platform:** Linux 6.6.137+
- **Commands Executed:**
  ```bash
  # 1. Editor unit and hosting tests
  editor/.venv/bin/pytest editor/tests -v

  # 2. Backend reverse proxy and overlay integration tests
  /home/kshana/Nagarscan-AI/.venv/bin/pytest tests/ -v
  ```

---

## 2. Test Results Summary

| Test Suite | Location | Tests Count | Status | Execution Time |
|---|---|---|---|---|
| **Editor Suite** | `editor/tests/` | 46 tests | **100% PASSED** | 0.36s |
| **Backend Suite** | `tests/` | 30 tests | **100% PASSED** | 0.69s |
| **Total** | | **76 tests** | **100% PASSED** | **1.05s** |

### Breakdown of New Test Cases:
- **`editor/tests/test_hosting.py` (6 tests):**
  - `test_index_without_prefix`: Verifies default script and link paths when `EDITOR_URL_PREFIX` is empty.
  - `test_index_with_prefix`: Verifies prefixed links (`/editor/static/...`) and `window.EDITOR_BASE = "/editor"`.
  - `test_healthz_endpoint`: Confirms `GET /healthz` returns HTTP 200 with `status: ok` and `storage_writable`.
  - `test_storage_preflight_writable`: Verifies write/read sentinel test passes on writable storage root.
  - `test_storage_preflight_unwritable`: Verifies preflight cleanly reports `writable: false` on read-only storage without crashing.
  - `test_post_write_verification`: Confirms `write_json` re-reads and parses written file, raising `IOError` on corruption.
- **`tests/test_editor_proxy.py` (8 tests):**
  - `test_proxy_unauthenticated_browser`: Verifies unauthenticated browser request redirects (302) to login URL.
  - `test_proxy_unauthenticated_api`: Verifies unauthenticated API/XHR request returns 401 Unauthorized.
  - `test_proxy_disabled_returns_404`: Verifies `EDITOR_ENABLED=false` returns 404.
  - `test_proxy_path_traversal_returns_400`: Verifies path traversal attempts (`..` and `\`) return 400.
  - `test_proxy_forwarding_and_headers`: Verifies prefix stripping (`/editor/api/...` -> `/api/...`), injection of `X-Forwarded-*` / `X-Admin-Id`, and cookie isolation.
  - `test_proxy_upstream_down_502`: Verifies 502 Bad Gateway when upstream editor is unreachable.
  - `test_proxy_streaming_large_payload`: Verifies 2 MB binary stream is forwarded without truncation.
  - `test_health_includes_editor_and_storage`: Verifies `/health` includes `editor` and `storage` blocks.

---

## 3. Documentation Parity Verification Script

As required by the specification, an automated script was executed to verify that every file added or modified in `git diff baseline-editor..HEAD` has an exact corresponding entry in `docs/editor_hosting/files/`.

### Script Output:
```
Total changed source files: 21
Total doc files in files/ : 21
Missing documentation entries: 0
SUCCESS: 100% 1-to-1 match between git diff and documentation files.
```

---

## 4. What Could Not Be Tested Locally
1. **Live Google Cloud Storage FUSE Mount:**
   Cloud Storage FUSE semantics (such as network latency during FUSE stat-cache invalidation) were tested using local directory mounts and simulated permission boundaries (`chmod 555`). Real FUSE verification must be performed upon deployment following the runbook in `STORAGE_PERMISSIONS.md`.
2. **Live GCP IAM Execution:**
   `scripts/gcp/setup_storage_iam.sh` was tested in dry-run mode. Live execution was not performed to prevent unauthenticated cloud errors in this offline development environment.
