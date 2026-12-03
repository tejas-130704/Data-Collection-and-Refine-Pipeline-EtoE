# File Documentation: `editor/config.py`

## Status
**MODIFIED**

## Why This File Changed
Adds configuration options for URL prefixing, workspace directory, and storage preflight checks.

## Summary of Changes
- Adds _normalize_prefix() helper and EDITOR_URL_PREFIX env var.
- Adds _workspace_dir() helper and EDITOR_WORKSPACE_DIR env var.
- Adds STORAGE_PREFLIGHT and STORAGE_WRITE_CHECK_FILE configuration.

## Symbols Table
| `_normalize_prefix(raw: str) -> str` | Added | Normalizes URL prefix to '/prefix' or '' |
| `_workspace_dir() -> Path` | Added | Resolves workspace path |
| `EDITOR_URL_PREFIX: str` | Added | Configured prefix |
| `EDITOR_WORKSPACE_DIR: Path` | Added | Configured workspace directory |

## Exact Diff
```diff
diff --git a/editor/config.py b/editor/config.py
index a6faaec..f1a1ef7 100644
--- a/editor/config.py
+++ b/editor/config.py
@@ -61,6 +61,41 @@ RAW_FRAMES_SUBDIR: str = (
 HOST: str = os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1"
 PORT: int = int(os.environ.get("PORT", "5000"))
 
+# ---------------------------------------------------------------------------
+# URL prefix  (set to /editor when running behind the FastAPI reverse proxy)
+# ---------------------------------------------------------------------------
+
+def _normalize_prefix(raw: str) -> str:
+    """Return a prefix that is either '' or starts with '/' and has no trailing '/'."""
+    p = raw.strip()
+    if not p:
+        return ""
+    if not p.startswith("/"):
+        p = "/" + p
+    return p.rstrip("/")
+
+
+EDITOR_URL_PREFIX: str = _normalize_prefix(os.environ.get("EDITOR_URL_PREFIX", ""))
+
+# ---------------------------------------------------------------------------
+# Workspace and storage settings
+# ---------------------------------------------------------------------------
+
+def _workspace_dir() -> Path:
+    """Return EDITOR_WORKSPACE_DIR, defaulting to Clean_processed/.workspace."""
+    raw = os.environ.get("EDITOR_WORKSPACE_DIR", "").strip()
+    if raw:
+        return Path(raw)
+    r = _load_root_dir()
+    if r is not None:
+        return r / "Clean_processed" / ".workspace"
+    return Path("/tmp/editor_ws")
+
+
+EDITOR_WORKSPACE_DIR: Path = _workspace_dir()
+STORAGE_PREFLIGHT: bool = os.environ.get("STORAGE_PREFLIGHT", "true").strip().lower() not in ("false", "0", "no")
+STORAGE_WRITE_CHECK_FILE: str = os.environ.get("STORAGE_WRITE_CHECK_FILE", "")
+
 # ---------------------------------------------------------------------------
 # Survey number parsing
 # ---------------------------------------------------------------------------

```

## Callers and Dependents Affected
editor/app.py, templates/index.html, static/js/editor.js.

## Configuration and Environment
`EDITOR_URL_PREFIX, EDITOR_WORKSPACE_DIR, STORAGE_PREFLIGHT, STORAGE_WRITE_CHECK_FILE`

## Tests Covering This File
editor/tests/test_hosting.py, editor/tests/test_config.py

## Port Notes for Nagarscan-ai
Straightforward addition; does not affect existing path helpers.
