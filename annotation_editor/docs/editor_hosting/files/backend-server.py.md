# File Documentation: `backend/server.py`

## Status
**MODIFIED**

## Why This File Changed
Integrates the editor_proxy router, handles client lifespan cleanup, and exposes editor/storage health status.

## Summary of Changes
- Imports editor_proxy module.
- Calls await editor_proxy.close_client() during lifespan shutdown.
- Includes editor_proxy.router in app.
- Enriches /health endpoint with editor {enabled, internal_url_reachable} and storage {data_root_exists, clean_processed_exists, readable}.

## Symbols Table
| `liveness() -> Dict[str, Any]` | Modified | Adds editor and storage status fields |

## Exact Diff
```diff
diff --git a/backend/server.py b/backend/server.py
index 4f5b198..ac58b9a 100644
--- a/backend/server.py
+++ b/backend/server.py
@@ -19,6 +19,7 @@ from urllib.parse import urlencode
 from dotenv import load_dotenv
 
 import clean_overlay
+import editor_proxy
 
 ROOT_DIR = Path(__file__).resolve().parent
 # Never let a local .env override platform env (Cloud Run, K8s): those must win.
@@ -589,6 +590,7 @@ async def lifespan(app: FastAPI):
             await warm_task
         except asyncio.CancelledError:
             pass
+    await editor_proxy.close_client()
     await engine.dispose()
 
 
@@ -2929,12 +2931,25 @@ async def test_login(response: Response, request: Request):
 
 # Include the router
 app.include_router(api_router)
+app.include_router(editor_proxy.router)
 
 
 @app.get("/health", tags=["health"])
 async def liveness():
     """Process is up (no database). Use for uptime checks and Cloud Run/browser probes."""
     clean_dir = clean_overlay.clean_root(SURVEY_DATA_ROOT)
+    editor_health = await editor_proxy.check_editor_health()
+
+    data_root_exists = SURVEY_DATA_ROOT.is_dir()
+    clean_exists = clean_dir.is_dir()
+    readable = False
+    if data_root_exists:
+        try:
+            os.listdir(SURVEY_DATA_ROOT)
+            readable = True
+        except Exception:
+            readable = False
+
     payload: Dict[str, Any] = {
         "status": "ok",
         "service": "drishti-api",
@@ -2942,6 +2957,12 @@ async def liveness():
         "clean_processed": clean_dir.is_dir(),
         "clean_processed_enabled": clean_overlay.enabled(),
         "use_clean_frames": clean_overlay.use_clean_frames(),
+        "editor": editor_health,
+        "storage": {
+            "data_root_exists": data_root_exists,
+            "clean_processed_exists": clean_exists,
+            "readable": readable,
+        },
     }
     if (os.environ.get("SURVEY_DATA_ROOT") or "").strip():
         root = SURVEY_DATA_ROOT

```

## Callers and Dependents Affected
Public HTTP clients, Cloud Run uptime checks, Kubernetes probes.

## Configuration and Environment
`SURVEY_DATA_ROOT, EDITOR_ENABLED, EDITOR_INTERNAL_URL`

## Tests Covering This File
tests/test_editor_proxy.py::test_health_includes_editor_and_storage, tests/test_phase4_frames_server.py

## Port Notes for Nagarscan-ai
Check for merge conflicts around /health and router inclusion if server.py has diverged in main repo.
