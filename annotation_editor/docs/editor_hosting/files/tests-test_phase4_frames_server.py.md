# File Documentation: `tests/test_phase4_frames_server.py`

## Status
**MODIFIED**

## Why This File Changed
Ensures clean_processed test route replacement does not conflict with route order in shared test runs.

## Summary of Changes
- Filters prior /api/local-files/clean_processed routes in server.app.router.routes before mounting.

## Symbols Table
Test fixture helper

## Exact Diff
```diff
diff --git a/tests/test_phase4_frames_server.py b/tests/test_phase4_frames_server.py
index 26c6207..96ffb5b 100644
--- a/tests/test_phase4_frames_server.py
+++ b/tests/test_phase4_frames_server.py
@@ -115,7 +115,9 @@ def test_server_static_clean_and_point_payload(tmp_path, monkeypatch):
     # Mount clean_processed static files on app if not mounted
     from fastapi.staticfiles import StaticFiles
     clean_root = root / "Clean_processed"
+    server.app.router.routes = [r for r in server.app.router.routes if getattr(r, "path", "") != "/api/local-files/clean_processed"]
     server.app.mount("/api/local-files/clean_processed", StaticFiles(directory=str(clean_root)), name="test_clean")
+    server.app.middleware_stack = server.app.build_middleware_stack()
 
     client = TestClient(server.app)
 

```

## Callers and Dependents Affected
pytest tests/

## Configuration and Environment
`None`

## Tests Covering This File
Passes individually and when run in full suite.

## Port Notes for Nagarscan-ai
Maintains test suite isolation.
