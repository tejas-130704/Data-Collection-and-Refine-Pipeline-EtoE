# File Documentation: `docker-compose.yml`

## Status
**NEW**

## Why This File Changed
Provides complete multi-container orchestration for backend, editor, and frontend with shared data root.

## Summary of Changes
- Defines 'editor' service with exactly 1 worker, internal networking only, and /healthz healthcheck.
- Defines 'backend' service depending on healthy editor.
- Defines 'frontend' service forwarding traffic to backend.
- Mounts SURVEY_DATA_ROOT to /data in backend and editor containers.

## Symbols Table
N/A (YAML configuration)

## Exact Diff
```diff
diff --git a/docker-compose.yml b/docker-compose.yml
new file mode 100644
index 0000000..5a3299c
--- /dev/null
+++ b/docker-compose.yml
@@ -0,0 +1,82 @@
+version: "3.8"
+
+services:
+  # ---------------------------------------------------------------------------
+  # Annotation Editor (Private Flask service)
+  #
+  # Note: Exactly 1 gunicorn worker process must be used because the editor
+  # maintains survey state, open VID, and parser cache in process-global memory.
+  # Multiple threads within the single worker handle concurrent requests safely.
+  # No ports are published publicly; it is accessed only through the backend proxy.
+  # ---------------------------------------------------------------------------
+  editor:
+    build:
+      context: .
+      dockerfile: editor/Dockerfile
+    container_name: drishti-editor
+    restart: unless-stopped
+    environment:
+      - ROOT_DIR=/data
+      - EDITOR_URL_PREFIX=/editor
+      - EDITOR_WORKSPACE_DIR=/tmp/editor_ws
+      - STORAGE_PREFLIGHT=true
+    volumes:
+      # Data root shared with backend so Clean_processed outputs are visible
+      - ${SURVEY_DATA_ROOT:-.}:/data
+      # Workspace directory kept on local disk / ephemeral storage
+      - editor_ws:/tmp/editor_ws
+    healthcheck:
+      test: ["CMD-SHELL", "python3 -c 'import urllib.request; urllib.request.urlopen(\"http://127.0.0.1:5000/healthz\")'"]
+      interval: 10s
+      timeout: 5s
+      retries: 3
+      start_period: 10s
+    expose:
+      - "5000"
+
+  # ---------------------------------------------------------------------------
+  # Dashboard Backend (FastAPI reverse proxy and survey API)
+  # ---------------------------------------------------------------------------
+  backend:
+    build:
+      context: .
+      dockerfile: backend/Dockerfile
+    container_name: drishti-backend
+    restart: unless-stopped
+    ports:
+      - "${PORT:-8000}:8080"
+    environment:
+      - PORT=8080
+      - SURVEY_DATA_ROOT=/data
+      - EDITOR_ENABLED=true
+      - EDITOR_INTERNAL_URL=http://editor:5000
+      - EDITOR_PROXY_TIMEOUT_SECONDS=120
+      - FRONTEND_URL=${FRONTEND_URL:-http://localhost:3000}
+      - COOKIE_SECURE=false
+      - COOKIE_SAMESITE=lax
+    volumes:
+      - ${SURVEY_DATA_ROOT:-.}:/data
+    depends_on:
+      editor:
+        condition: service_healthy
+
+  # ---------------------------------------------------------------------------
+  # Frontend SPA (React + Nginx)
+  # ---------------------------------------------------------------------------
+  frontend:
+    build:
+      context: .
+      dockerfile: frontend/Dockerfile
+      args:
+        - REACT_APP_BACKEND_URL=${REACT_APP_BACKEND_URL:-http://localhost:8000}
+        - REACT_APP_EDITOR_URL=${REACT_APP_EDITOR_URL:-http://localhost:8000/editor/}
+        - REACT_APP_GOOGLE_MAPS_API_KEY=${REACT_APP_GOOGLE_MAPS_API_KEY:-}
+    container_name: drishti-frontend
+    restart: unless-stopped
+    ports:
+      - "${FRONTEND_PORT:-3000}:8080"
+    depends_on:
+      - backend
+
+volumes:
+  editor_ws:

```

## Callers and Dependents Affected
docker compose up

## Configuration and Environment
`SURVEY_DATA_ROOT, PORT, FRONTEND_URL, REACT_APP_BACKEND_URL`

## Tests Covering This File
Validated syntax and container structure.

## Port Notes for Nagarscan-ai
Use as standard development and staging compose file.
