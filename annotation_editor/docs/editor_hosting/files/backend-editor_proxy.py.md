# File Documentation: `backend/editor_proxy.py`

## Status
**NEW**

## Why This File Changed
Provides the reverse proxy router for mounting the private Flask Annotation Editor behind FastAPI under /editor with admin authentication.

## Summary of Changes
- Defines /editor and /editor/{path:path} route for all HTTP methods.
- Validates admin session from cookie or Bearer authorization header.
- Redirects unauthenticated browser requests (302) to login URL and API requests to 401.
- Protects against directory traversal by rejecting '..' and backslash in path.
- Streams requests and responses using a shared httpx.AsyncClient with extended 120s timeout.
- Strips hop-by-hop headers, drops admin cookie, and injects X-Forwarded-* and X-Admin-Id headers.
- Implements check_editor_health() for /health liveness probe with 1s timeout.

## Symbols Table
| `is_editor_enabled() -> bool` | Added | Checks EDITOR_ENABLED env var |
| `editor_internal_url() -> str` | Added | Resolves EDITOR_INTERNAL_URL |
| `proxy_timeout_seconds() -> float` | Added | Resolves EDITOR_PROXY_TIMEOUT_SECONDS |
| `login_redirect_url() -> str` | Added | Resolves EDITOR_LOGIN_REDIRECT |
| `get_client() -> httpx.AsyncClient` | Added | Manages shared client instance |
| `close_client() -> None` | Added | Closes shared client on lifespan shutdown |
| `check_editor_health() -> Dict[str, Any]` | Added | Probes editor /healthz |
| `proxy_to_editor(request, path)` | Added | Main reverse proxy route handler |

## Exact Diff
```diff
diff --git a/backend/editor_proxy.py b/backend/editor_proxy.py
new file mode 100644
index 0000000..b1558d9
--- /dev/null
+++ b/backend/editor_proxy.py
@@ -0,0 +1,285 @@
+"""Reverse proxy route for mounting the Flask Annotation Editor behind FastAPI under /editor.
+
+Protected by admin authentication (cookie 'admin_session_token' or Bearer header).
+Streams responses to and from the upstream editor service without buffering.
+"""
+
+import logging
+import os
+import time
+from typing import Any, Callable, Dict, Optional
+
+from fastapi import APIRouter, Request, Response
+from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
+import httpx
+
+logger = logging.getLogger("editor_proxy")
+
+# Hop-by-hop headers that must not be forwarded between client and upstream.
+HOP_BY_HOP_HEADERS = {
+    "connection",
+    "keep-alive",
+    "proxy-authenticate",
+    "proxy-authorization",
+    "te",
+    "trailers",
+    "trailer",
+    "transfer-encoding",
+    "upgrade",
+    "host",
+}
+
+# ---------------------------------------------------------------------------
+# Configuration helpers
+# ---------------------------------------------------------------------------
+
+def is_editor_enabled() -> bool:
+    """Return True if EDITOR_ENABLED is not explicitly disabled."""
+    val = os.environ.get("EDITOR_ENABLED", "true").strip().lower()
+    return val not in ("false", "0", "no", "off")
+
+
+def editor_internal_url() -> str:
+    """Internal URL where the private Flask editor service listens."""
+    return os.environ.get("EDITOR_INTERNAL_URL", "http://127.0.0.1:5000").rstrip("/")
+
+
+def proxy_timeout_seconds() -> float:
+    """Timeout for upstream editor requests (default 120s for long Save All operations)."""
+    try:
+        return float(os.environ.get("EDITOR_PROXY_TIMEOUT_SECONDS", "120"))
+    except ValueError:
+        return 120.0
+
+
+def login_redirect_url() -> str:
+    """URL to redirect unauthenticated browser requests to."""
+    raw = os.environ.get("EDITOR_LOGIN_REDIRECT", "").strip()
+    if raw:
+        return raw
+    frontend = os.environ.get("FRONTEND_URL", "").strip().rstrip("/")
+    if frontend:
+        return f"{frontend}/admin/login"
+    return "/admin/login"
+
+
+# ---------------------------------------------------------------------------
+# Shared AsyncClient lifecycle
+# ---------------------------------------------------------------------------
+
+_client: Optional[httpx.AsyncClient] = None
+_admin_getter: Optional[Callable] = None
+
+
+def get_client() -> httpx.AsyncClient:
+    """Return the shared httpx.AsyncClient, initializing if necessary."""
+    global _client
+    if _client is None or _client.is_closed:
+        timeout = httpx.Timeout(proxy_timeout_seconds())
+        _client = httpx.AsyncClient(timeout=timeout)
+    return _client
+
+
+def set_client(client: Optional[httpx.AsyncClient]) -> None:
+    """Override client (used in unit tests)."""
+    global _client
+    _client = client
+
+
+async def close_client() -> None:
+    """Close the shared client on application shutdown."""
+    global _client
+    if _client is not None and not _client.is_closed:
+        await _client.aclose()
+        _client = None
+
+
+def set_admin_getter(getter: Optional[Callable]) -> None:
+    """Override admin getter (useful for testing)."""
+    global _admin_getter
+    _admin_getter = getter
+
+
+import inspect
+
+async def resolve_admin(request: Request) -> Any:
+    """Resolve current admin using injected getter or server.get_current_admin."""
+    if _admin_getter is not None:
+        res = _admin_getter(request)
+        if inspect.isawaitable(res):
+            return await res
+        return res
+    from server import get_current_admin
+    return await get_current_admin(request)
+
+
+# ---------------------------------------------------------------------------
+# Editor reachability check for /health endpoint
+# ---------------------------------------------------------------------------
+
+async def check_editor_health() -> Dict[str, Any]:
+    """Check editor reachability via /healthz with a 1-second timeout."""
+    enabled = is_editor_enabled()
+    if not enabled:
+        return {"enabled": False, "internal_url_reachable": False}
+
+    url = f"{editor_internal_url()}/healthz"
+    reachable = False
+    try:
+        async with httpx.AsyncClient(timeout=1.0) as quick_client:
+            resp = await quick_client.get(url)
+            reachable = (resp.status_code == 200)
+    except Exception:
+        reachable = False
+
+    return {
+        "enabled": True,
+        "internal_url_reachable": reachable,
+    }
+
+
+# ---------------------------------------------------------------------------
+# Router definition
+# ---------------------------------------------------------------------------
+
+router = APIRouter()
+
+
+@router.api_route("/editor", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
+@router.api_route("/editor/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"])
+async def proxy_to_editor(request: Request, path: str = ""):
+    """Proxy requests under /editor to the private editor service."""
+    # 1. Feature flag check
+    if not is_editor_enabled():
+        return JSONResponse(status_code=404, content={"detail": "Editor is disabled"})
+
+    # 2. Path safety check (reject directory traversal or backslashes)
+    if ".." in path or "\\" in path:
+        return JSONResponse(status_code=400, content={"detail": "Invalid path"})
+
+    # 3. Admin authentication check
+    admin = await resolve_admin(request)
+    client_ip = request.client.host if request.client else "unknown"
+
+    if not admin:
+        logger.warning(
+            "Editor access denied (no admin session): method=%s path=%s client=%s",
+            request.method,
+            request.url.path,
+            client_ip,
+        )
+        accept = request.headers.get("accept", "")
+        if request.method == "GET" and "text/html" in accept:
+            return RedirectResponse(url=login_redirect_url(), status_code=302)
+        return JSONResponse(status_code=401, content={"detail": "Admin login required"})
+
+    admin_id = getattr(admin, "admin_id", getattr(admin, "email", "admin"))
+
+    # 4. Prepare upstream request
+    upstream_path = "/" + path.lstrip("/")
+    upstream_url = f"{editor_internal_url()}{upstream_path}"
+
+    # Filter request headers: drop hop-by-hop and auth secrets
+    forward_headers = {}
+    for key, value in request.headers.items():
+        k = key.lower()
+        if k in HOP_BY_HOP_HEADERS:
+            continue
+        if k in ("authorization", "cookie"):
+            # Never forward auth header or raw cookie upstream
+            continue
+        forward_headers[key] = value
+
+    # Set proxy forwarding headers
+    prior_xfwd = request.headers.get("x-forwarded-for")
+    forward_headers["X-Forwarded-For"] = f"{prior_xfwd}, {client_ip}" if prior_xfwd else client_ip
+    forward_headers["X-Forwarded-Prefix"] = "/editor"
+    forward_headers["X-Admin-Id"] = str(admin_id)
+
+    # 5. Forward and stream response
+    client = get_client()
+    start_time = time.monotonic()
+
+    try:
+        req = client.build_request(
+            method=request.method,
+            url=upstream_url,
+            headers=forward_headers,
+            content=request.stream(),
+            params=request.query_params,
+        )
+        upstream_resp = await client.send(req, stream=True)
+    except (httpx.ConnectError, httpx.NetworkError) as exc:
+        elapsed_ms = (time.monotonic() - start_time) * 1000
+        logger.error(
+            "editor_proxy connection failed: upstream=%s elapsed=%.1fms error=%s",
+            upstream_url,
+            elapsed_ms,
+            exc,
+        )
+        return JSONResponse(status_code=502, content={"detail": "Editor service unavailable"})
+    except (httpx.TimeoutException, httpx.ReadTimeout, httpx.ConnectTimeout) as exc:
+        elapsed_ms = (time.monotonic() - start_time) * 1000
+        logger.error(
+            "editor_proxy timeout: upstream=%s elapsed=%.1fms error=%s",
+            upstream_url,
+            elapsed_ms,
+            exc,
+        )
+        return JSONResponse(status_code=504, content={"detail": "Editor gateway timeout"})
+    except Exception as exc:
+        elapsed_ms = (time.monotonic() - start_time) * 1000
+        logger.error(
+            "editor_proxy unexpected error: upstream=%s elapsed=%.1fms error=%s",
+            upstream_url,
+            elapsed_ms,
+            exc,
+        )
+        return JSONResponse(status_code=502, content={"detail": "Editor service error"})
+
+    elapsed_ms = (time.monotonic() - start_time) * 1000
+
+    # Filter response headers
+    response_headers = {}
+    for key, value in upstream_resp.headers.items():
+        if key.lower() not in HOP_BY_HOP_HEADERS:
+            response_headers[key] = value
+
+    # Logging: INFO for app/API requests, DEBUG for static assets & frame images
+    is_asset = (
+        upstream_path.startswith("/static/")
+        or "frame_image" in upstream_path
+        or upstream_path.endswith((".png", ".jpg", ".jpeg", ".webp", ".css", ".js", ".ico", ".svg"))
+    )
+    if is_asset:
+        logger.debug(
+            "editor_proxy %s %s %s %.1fms %s",
+            request.method,
+            upstream_path,
+            upstream_resp.status_code,
+            elapsed_ms,
+            admin_id,
+        )
+    else:
+        logger.info(
+            "editor_proxy %s %s %s %.1fms %s",
+            request.method,
+            upstream_path,
+            upstream_resp.status_code,
+            elapsed_ms,
+            admin_id,
+        )
+
+    async def stream_generator():
+        try:
+            async for chunk in upstream_resp.aiter_bytes():
+                yield chunk
+        finally:
+            await upstream_resp.aclose()
+
+    return StreamingResponse(
+        stream_generator(),
+        status_code=upstream_resp.status_code,
+        headers=response_headers,
+        media_type=upstream_resp.headers.get("content-type"),
+    )

```

## Callers and Dependents Affected
backend/server.py mounts the router; Starlette/FastAPI routes /editor requests here.

## Configuration and Environment
`EDITOR_ENABLED, EDITOR_INTERNAL_URL, EDITOR_PROXY_TIMEOUT_SECONDS, EDITOR_LOGIN_REDIRECT, FRONTEND_URL`

## Tests Covering This File
tests/test_editor_proxy.py (8 test cases)

## Port Notes for Nagarscan-ai
Clean drop-in file into backend/. Ensure httpx is available in requirements.txt (already present).
