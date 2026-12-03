# File Documentation: `editor/tests/test_hosting.py`

## Status
**NEW**

## Why This File Changed
Comprehensive unit test suite for editor prefixing, health check, storage preflight, and write verification.

## Summary of Changes
- Tests index rendering with and without EDITOR_URL_PREFIX.
- Tests /healthz endpoint response format.
- Tests storage preflight on writable vs unwritable directories.
- Tests post-write verification and corrupted JSON detection.

## Symbols Table
6 test functions

## Exact Diff
```diff
diff --git a/editor/tests/test_hosting.py b/editor/tests/test_hosting.py
new file mode 100644
index 0000000..a19ab1e
--- /dev/null
+++ b/editor/tests/test_hosting.py
@@ -0,0 +1,85 @@
+"""Tests for editor hosting, URL prefixing, health check, and storage verification."""
+import os
+import json
+from pathlib import Path
+import pytest
+import config
+from app import app, _check_storage_writable
+
+
+@pytest.fixture
+def client():
+    app.config["TESTING"] = True
+    with app.test_client() as c:
+        yield c
+
+
+def test_index_without_prefix(client, monkeypatch):
+    """When EDITOR_URL_PREFIX is empty, links and scripts use default paths."""
+    monkeypatch.setattr(config, "EDITOR_URL_PREFIX", "")
+    resp = client.get("/")
+    assert resp.status_code == 200
+    html = resp.get_data(as_text=True)
+    assert '<link rel="stylesheet" href="/static/css/style.css">' in html
+    assert '<script>window.EDITOR_BASE = "";</script>' in html
+    assert '<script src="/static/js/surveys.js"></script>' in html
+    assert '<script src="/static/js/editor.js"></script>' in html
+
+
+def test_index_with_prefix(client, monkeypatch):
+    """When EDITOR_URL_PREFIX is /editor, links and scripts are prefixed."""
+    monkeypatch.setattr(config, "EDITOR_URL_PREFIX", "/editor")
+    resp = client.get("/")
+    assert resp.status_code == 200
+    html = resp.get_data(as_text=True)
+    assert '<link rel="stylesheet" href="/editor/static/css/style.css">' in html
+    assert '<script>window.EDITOR_BASE = "/editor";</script>' in html
+    assert '<script src="/editor/static/js/surveys.js"></script>' in html
+    assert '<script src="/editor/static/js/editor.js"></script>' in html
+
+
+def test_healthz_endpoint(client):
+    """GET /healthz returns 200 and valid JSON."""
+    resp = client.get("/healthz")
+    assert resp.status_code == 200
+    data = resp.get_json()
+    assert data["status"] == "ok"
+    assert "storage_writable" in data
+
+
+def test_storage_preflight_writable(tmp_path, monkeypatch):
+    """Preflight succeeds on a writable directory."""
+    check_file = tmp_path / "check.txt"
+    monkeypatch.setattr(config, "STORAGE_WRITE_CHECK_FILE", str(check_file))
+    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
+    ok, msg = _check_storage_writable(force=True)
+    assert ok is True
+    assert msg == "ok"
+    assert not check_file.exists()  # Cleaned up
+
+
+def test_storage_preflight_unwritable(tmp_path, monkeypatch):
+    """Preflight fails cleanly without crashing when target is not writable."""
+    ro_dir = tmp_path / "ro"
+    ro_dir.mkdir(mode=0o555)
+    check_file = ro_dir / "check.txt"
+    monkeypatch.setattr(config, "STORAGE_WRITE_CHECK_FILE", str(check_file))
+    monkeypatch.setattr(config, "ROOT_DIR", tmp_path)
+    ok, msg = _check_storage_writable(force=True)
+    assert ok is False
+    assert "Permission denied" in msg or "error" in msg.lower()
+
+
+def test_post_write_verification(tmp_path, monkeypatch):
+    """write_json verifies written content; corrupted file raises IOError."""
+    from parser.annotation_parser import AnnotationParser
+    parser = AnnotationParser()
+    out_file = tmp_path / "valid.json"
+    parser.write_json(str(out_file))
+    assert out_file.exists()
+
+    # Corrupted write test (monkeypatch json.dump to write invalid JSON)
+    corrupt_file = tmp_path / "corrupt.json"
+    monkeypatch.setattr(json, "dump", lambda obj, fh, **kw: fh.write("{invalid_json"))
+    with pytest.raises(IOError, match="Post-write verification failed"):
+        parser.write_json(str(corrupt_file))

```

## Callers and Dependents Affected
pytest editor/tests

## Configuration and Environment
`EDITOR_URL_PREFIX, STORAGE_WRITE_CHECK_FILE, ROOT_DIR`

## Tests Covering This File
6 passed in 0.13s

## Port Notes for Nagarscan-ai
Add to test suite in target repository.
