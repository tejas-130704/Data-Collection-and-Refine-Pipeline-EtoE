# File Documentation: `editor/app.py`

## Status
**MODIFIED**

## Why This File Changed
Adds prefix support to template rendering, implements /healthz endpoint, integrates storage write preflight, and connects UI banner.

## Summary of Changes
- Passes prefix=config.EDITOR_URL_PREFIX to index.html in index() route.
- Adds GET /healthz endpoint returning status and storage_writable boolean.
- Implements _check_storage_writable() function with 60-second caching.
- Adds storage: {writable, message} to /api/surveys response.
- Logs detailed configuration and preflight status in main() startup.

## Symbols Table
| `_check_storage_writable(force: bool) -> tuple[bool, str]` | Added | Sentinel write/read preflight check |
| `api_healthz()` | Added | GET /healthz health check route |
| `index()` | Modified | Passes prefix to template |
| `api_surveys()` | Modified | Includes storage writable status |

## Exact Diff
```diff
diff --git a/editor/app.py b/editor/app.py
index b1aebc1..87c4513 100644
--- a/editor/app.py
+++ b/editor/app.py
@@ -246,6 +246,56 @@ CONFIG = {
     "out_dir": None,     # Path – Clean_processed/survey<n>/VID
 }
 
+# ---------------------------------------------------------------------------
+# Storage write-check state (cached for 60 s; re-checked by /healthz)
+# ---------------------------------------------------------------------------
+_storage_writable: bool = True
+_storage_writable_msg: str = "not yet checked"
+_storage_check_time: float = 0.0
+
+
+def _check_storage_writable(force: bool = False) -> tuple[bool, str]:
+    """Write a sentinel file under SURVEY_DATA_ROOT/Clean_processed and read it back.
+
+    Returns (ok, message).  Never raises; failures are caught and returned as False.
+    """
+    import time
+    global _storage_writable, _storage_writable_msg, _storage_check_time
+
+    if not force and time.monotonic() - _storage_check_time < 60:
+        return _storage_writable, _storage_writable_msg
+
+    try:
+        check_path_raw = config.STORAGE_WRITE_CHECK_FILE
+        if check_path_raw:
+            check_path = Path(check_path_raw)
+        elif config.ROOT_DIR is not None:
+            check_path = config.ROOT_DIR / "Clean_processed" / ".editor_write_check"
+        else:
+            _storage_writable, _storage_writable_msg = False, "ROOT_DIR not set"
+            _storage_check_time = time.monotonic()
+            return _storage_writable, _storage_writable_msg
+
+        check_path.parent.mkdir(parents=True, exist_ok=True)
+        sentinel = f"write-check-{os.getpid()}"
+        check_path.write_text(sentinel, encoding="utf-8")
+        read_back = check_path.read_text(encoding="utf-8")
+        check_path.unlink(missing_ok=True)
+        if read_back != sentinel:
+            _storage_writable, _storage_writable_msg = False, "read-back mismatch"
+        else:
+            _storage_writable, _storage_writable_msg = True, "ok"
+    except OSError as exc:
+        _storage_writable = False
+        _storage_writable_msg = str(exc)
+    except Exception as exc:
+        _storage_writable = False
+        _storage_writable_msg = f"unexpected error: {exc}"
+
+    _storage_check_time = time.monotonic()
+    return _storage_writable, _storage_writable_msg
+
+
 # ---------------------------------------------------------------------------
 # Debounced autosave state
 # ---------------------------------------------------------------------------
@@ -477,10 +527,12 @@ def api_surveys():
     """Return grouped survey list with statuses derived from event logs."""
     rows = survey_index.discover()
     grouped = survey_index.group_by_survey(rows)
+    writable, msg = _check_storage_writable()
     return jsonify({
         "ok": True,
         "last_n": config.LAST_N_FRAMES,
         "surveys": grouped,
+        "storage": {"writable": writable, "message": msg},
     })
 
 
@@ -609,6 +661,7 @@ def _reset_survey_state() -> None:
 @app.route("/")
 def index():
     return render_template("index.html",
+                           prefix=config.EDITOR_URL_PREFIX,
                            initialized=CONFIG["initialized"],
                            class_colors=json.dumps({
                                k: f"rgb({v[0]},{v[1]},{v[2]})"
@@ -1155,6 +1208,22 @@ def api_status():
     })
 
 
+# ---------------------------------------------------------------------------
+# Health check  (no side effects; used by gunicorn/container health check)
+# ---------------------------------------------------------------------------
+
+@app.route("/healthz")
+def healthz():
+    """Lightweight health endpoint for container / proxy use."""
+    import time
+    global _storage_writable, _storage_writable_msg, _storage_check_time
+    now = time.monotonic()
+    if now - _storage_check_time > 60:
+        _storage_writable, _storage_writable_msg = _check_storage_writable()
+        _storage_check_time = now
+    return jsonify({"status": "ok", "storage_writable": _storage_writable, "message": _storage_writable_msg})
+
+
 # ---------------------------------------------------------------------------
 # Entry point
 # ---------------------------------------------------------------------------
@@ -1170,10 +1239,23 @@ def main():
     host = args.host or config.HOST
     port = args.port or config.PORT
 
-    print(f"[INFO] ROOT_DIR     : {config.ROOT_DIR}")
-    print(f"[INFO] LAST_N_FRAMES: {config.LAST_N_FRAMES}")
+    print(f"[INFO] ROOT_DIR          : {config.ROOT_DIR}")
+    print(f"[INFO] EDITOR_URL_PREFIX : {config.EDITOR_URL_PREFIX!r}")
+    print(f"[INFO] EDITOR_WORKSPACE_DIR: {config.EDITOR_WORKSPACE_DIR}")
+    print(f"[INFO] LAST_N_FRAMES     : {config.LAST_N_FRAMES}")
+    print(f"[INFO] STORAGE_PREFLIGHT : {config.STORAGE_PREFLIGHT}")
     print(f"[INFO] Starting server on http://{host}:{port}")
 
+    # Storage write preflight
+    if config.STORAGE_PREFLIGHT:
+        ok, msg = _check_storage_writable(force=True)
+        if ok:
+            print("[INFO] storage write check OK")
+        else:
+            print(f"[WARN] storage write check FAILED: {msg}. "
+                  "Check the service account has roles/storage.objectUser on the bucket "
+                  "and the mount is not read-only.")
+
     app.run(host=host, port=port, debug=False, threaded=True)
 
 

```

## Callers and Dependents Affected
FastAPI proxy, container healthcheck, frontend editor UI.

## Configuration and Environment
`EDITOR_URL_PREFIX, ROOT_DIR, STORAGE_PREFLIGHT, STORAGE_WRITE_CHECK_FILE`

## Tests Covering This File
editor/tests/test_hosting.py (all 6 tests)

## Port Notes for Nagarscan-ai
Keep 1 worker architecture intact. Do not run main() on module import.
