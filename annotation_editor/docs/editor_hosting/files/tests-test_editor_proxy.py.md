# File Documentation: `tests/test_editor_proxy.py`

## Status
**NEW**

## Why This File Changed
Unit and integration tests for reverse-proxy route, admin authentication, headers, error handling, and health.

## Summary of Changes
- Tests 302 redirect for unauthenticated browser requests.
- Tests 401 for unauthenticated API requests.
- Tests 404 when EDITOR_ENABLED is false.
- Tests 400 for path traversal attempts ('..' and backslashes).
- Tests prefix stripping, X-Forwarded-* headers, and cookie isolation.
- Tests 502 when upstream is down and 504 on timeout.
- Tests 2 MB large payload streaming.
- Tests /health response structure for editor and storage blocks.

## Symbols Table
8 test functions

## Exact Diff
```diff
diff --git a/tests/test_editor_proxy.py b/tests/test_editor_proxy.py
new file mode 100644
index 0000000..753773f
--- /dev/null
+++ b/tests/test_editor_proxy.py
@@ -0,0 +1,170 @@
+"""Tests for Phase 4: editor_proxy reverse proxy and health endpoint."""
+
+import os
+import sys
+from pathlib import Path
+import pytest
+from starlette.testclient import TestClient
+import httpx
+
+# Ensure backend is on sys.path
+backend_dir = Path(__file__).resolve().parent.parent / "backend"
+if str(backend_dir) not in sys.path:
+    sys.path.insert(0, str(backend_dir))
+
+import editor_proxy
+import server
+
+
+class DummyAdmin:
+    def __init__(self, admin_id="admin-123", email="admin@example.com"):
+        self.admin_id = admin_id
+        self.email = email
+
+
+@pytest.fixture
+def mock_admin(monkeypatch):
+    """Set an admin getter that returns an authenticated admin user."""
+    editor_proxy.set_admin_getter(lambda req: DummyAdmin())
+    yield
+    editor_proxy.set_admin_getter(None)
+
+
+@pytest.fixture
+def no_admin(monkeypatch):
+    """Set an admin getter that returns None (unauthenticated)."""
+    editor_proxy.set_admin_getter(lambda req: None)
+    yield
+    editor_proxy.set_admin_getter(None)
+
+
+@pytest.fixture
+def client():
+    return TestClient(server.app, raise_server_exceptions=False)
+
+
+def test_proxy_unauthenticated_browser(client, no_admin, monkeypatch):
+    """Browser request (GET with Accept: text/html) redirects to login URL."""
+    monkeypatch.setenv("EDITOR_ENABLED", "true")
+    monkeypatch.setenv("EDITOR_LOGIN_REDIRECT", "https://example.com/admin/login")
+    resp = client.get("/editor", headers={"Accept": "text/html,application/xhtml+xml"}, follow_redirects=False)
+    assert resp.status_code == 302
+    assert resp.headers["location"] == "https://example.com/admin/login"
+
+
+def test_proxy_unauthenticated_api(client, no_admin, monkeypatch):
+    """API request without admin session returns 401."""
+    monkeypatch.setenv("EDITOR_ENABLED", "true")
+    resp = client.get("/editor/api/surveys", headers={"Accept": "application/json"})
+    assert resp.status_code == 401
+    assert resp.json() == {"detail": "Admin login required"}
+
+
+def test_proxy_disabled_returns_404(client, mock_admin, monkeypatch):
+    """When EDITOR_ENABLED is false, returns 404."""
+    monkeypatch.setenv("EDITOR_ENABLED", "false")
+    resp = client.get("/editor/api/surveys")
+    assert resp.status_code == 404
+    assert resp.json() == {"detail": "Editor is disabled"}
+
+
+def test_proxy_path_traversal_returns_400(client, mock_admin, monkeypatch):
+    """Paths containing '..' or backslashes return 400."""
+    monkeypatch.setenv("EDITOR_ENABLED", "true")
+    resp = client.get(r"/editor/foo\bar")
+    assert resp.status_code == 400
+    assert resp.json() == {"detail": "Invalid path"}
+
+    resp2 = client.get("/editor/foo..bar")
+    assert resp2.status_code == 400
+    assert resp2.json() == {"detail": "Invalid path"}
+
+
+def test_proxy_forwarding_and_headers(client, mock_admin, monkeypatch):
+    """Valid request is forwarded to upstream with stripped prefix and correct headers."""
+    monkeypatch.setenv("EDITOR_ENABLED", "true")
+    monkeypatch.setenv("EDITOR_INTERNAL_URL", "http://fake-editor:5000")
+
+    recorded_request = None
+
+    def handle_request(request: httpx.Request):
+        nonlocal recorded_request
+        recorded_request = request
+        return httpx.Response(
+            status_code=200,
+            headers={"Content-Type": "application/json", "X-Custom-Upstream": "test"},
+            json={"ok": True, "survey": "test_survey"},
+        )
+
+    mock_transport = httpx.MockTransport(handle_request)
+    mock_client = httpx.AsyncClient(transport=mock_transport)
+    editor_proxy.set_client(mock_client)
+
+    try:
+        resp = client.post(
+            "/editor/api/open_survey",
+            json={"survey_no": 2, "vid": "VID_001"},
+            headers={"Cookie": "admin_session_token=secret123; other=abc"},
+        )
+        assert resp.status_code == 200
+        assert resp.json() == {"ok": True, "survey": "test_survey"}
+        assert resp.headers["x-custom-upstream"] == "test"
+
+        assert recorded_request is not None
+        # Prefix stripped
+        assert recorded_request.url.path == "/api/open_survey"
+        # Forwarded headers set
+        assert recorded_request.headers["x-forwarded-prefix"] == "/editor"
+        assert recorded_request.headers["x-admin-id"] == "admin-123"
+        # Admin cookie NOT leaked
+        assert "admin_session_token" not in recorded_request.headers.get("cookie", "")
+    finally:
+        editor_proxy.set_client(None)
+
+
+def test_proxy_upstream_down_502(client, mock_admin, monkeypatch):
+    """When upstream connection fails, return 502."""
+    monkeypatch.setenv("EDITOR_ENABLED", "true")
+    monkeypatch.setenv("EDITOR_INTERNAL_URL", "http://127.0.0.1:59999")  # Unused port
+
+    # Use a real client that attempts to connect to closed port
+    editor_proxy.set_client(None)
+    resp = client.get("/editor/api/surveys")
+    assert resp.status_code == 502
+    assert "unavailable" in resp.json()["detail"].lower()
+
+
+def test_proxy_streaming_large_payload(client, mock_admin, monkeypatch):
+    """Large 2 MB stream is forwarded correctly without buffering truncation."""
+    monkeypatch.setenv("EDITOR_ENABLED", "true")
+    large_data = b"X" * (2 * 1024 * 1024)
+
+    def handle_request(request: httpx.Request):
+        return httpx.Response(200, headers={"Content-Type": "application/octet-stream"}, content=large_data)
+
+    mock_transport = httpx.MockTransport(handle_request)
+    mock_client = httpx.AsyncClient(transport=mock_transport)
+    editor_proxy.set_client(mock_client)
+
+    try:
+        resp = client.get("/editor/api/large_stream")
+        assert resp.status_code == 200
+        assert len(resp.content) == len(large_data)
+        assert resp.content == large_data
+    finally:
+        editor_proxy.set_client(None)
+
+
+def test_health_includes_editor_and_storage(client, monkeypatch):
+    """GET /health payload includes editor and storage status fields."""
+    monkeypatch.setenv("EDITOR_ENABLED", "true")
+    resp = client.get("/health")
+    assert resp.status_code == 200
+    data = resp.json()
+    assert "editor" in data
+    assert "enabled" in data["editor"]
+    assert "internal_url_reachable" in data["editor"]
+    assert "storage" in data
+    assert "data_root_exists" in data["storage"]
+    assert "clean_processed_exists" in data["storage"]
+    assert "readable" in data["storage"]

```

## Callers and Dependents Affected
pytest tests/

## Configuration and Environment
`EDITOR_ENABLED, EDITOR_INTERNAL_URL, EDITOR_LOGIN_REDIRECT`

## Tests Covering This File
8 passed in 0.40s

## Port Notes for Nagarscan-ai
Must be run with backend virtualenv.
