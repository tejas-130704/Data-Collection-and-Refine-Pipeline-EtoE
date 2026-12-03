# File Documentation: `scripts/dev.sh`

## Status
**NEW**

## Why This File Changed
Provides a one-command bash script to launch backend, editor, and frontend simultaneously for local development.

## Summary of Changes
- Exports required dev environment variables.
- Starts editor (port 5000), backend (port 8000), and frontend (port 3000) as background processes.
- Traps EXIT, INT, and TERM signals to stop all child processes cleanly on Ctrl+C.
- Prints clickable service URLs.

## Symbols Table
Shell script

## Exact Diff
```diff
diff --git a/scripts/dev.sh b/scripts/dev.sh
new file mode 100755
index 0000000..e623273
--- /dev/null
+++ b/scripts/dev.sh
@@ -0,0 +1,90 @@
+#!/usr/bin/env bash
+# =============================================================================
+# scripts/dev.sh – Start backend, annotation editor, and frontend for local dev
+# =============================================================================
+set -euo pipefail
+
+ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
+
+export SURVEY_DATA_ROOT="${SURVEY_DATA_ROOT:-$ROOT_DIR}"
+export ROOT_DIR="$SURVEY_DATA_ROOT"
+export EDITOR_ENABLED="true"
+export EDITOR_INTERNAL_URL="http://127.0.0.1:5000"
+export EDITOR_URL_PREFIX="/editor"
+export EDITOR_WORKSPACE_DIR="/tmp/editor_ws"
+export STORAGE_PREFLIGHT="true"
+export REACT_APP_BACKEND_URL="http://localhost:8000"
+export REACT_APP_EDITOR_URL="http://localhost:8000/editor/"
+
+# Ensure workspace exists
+mkdir -p "$EDITOR_WORKSPACE_DIR"
+
+echo "================================================================="
+echo " Starting Nagarscan AI Development Stack"
+echo " Data root: $SURVEY_DATA_ROOT"
+echo "================================================================="
+
+PIDS=()
+
+cleanup() {
+    echo ""
+    echo "Stopping all services..."
+    for pid in "${PIDS[@]}"; do
+        if kill -0 "$pid" 2>/dev/null; then
+            kill "$pid" 2>/dev/null || true
+        fi
+    done
+    wait 2>/dev/null || true
+    echo "All services stopped."
+}
+
+trap cleanup EXIT INT TERM
+
+# 1. Start Annotation Editor (Flask, port 5000)
+echo "[1/3] Starting Annotation Editor on http://127.0.0.1:5000..."
+(
+    cd "$ROOT_DIR/editor"
+    if [ -f ".venv/bin/python" ]; then
+        PYTHON=".venv/bin/python"
+    elif [ -f "../.venv/bin/python" ]; then
+        PYTHON="../.venv/bin/python"
+    else
+        PYTHON="python3"
+    fi
+    exec "$PYTHON" app.py --host 127.0.0.1 --port 5000
+) &
+PIDS+=($!)
+
+# 2. Start Dashboard Backend (FastAPI, port 8000)
+echo "[2/3] Starting Dashboard Backend on http://127.0.0.1:8000..."
+(
+    cd "$ROOT_DIR/backend"
+    if [ -f ".venv/bin/uvicorn" ]; then
+        UVICORN=".venv/bin/uvicorn"
+    elif [ -f "../.venv/bin/uvicorn" ]; then
+        UVICORN="../.venv/bin/uvicorn"
+    else
+        UVICORN="uvicorn"
+    fi
+    exec "$UVICORN" server:app --host 127.0.0.1 --port 8000
+) &
+PIDS+=($!)
+
+# 3. Start Frontend (React CRA, port 3000)
+echo "[3/3] Starting React Frontend on http://localhost:3000..."
+(
+    cd "$ROOT_DIR/frontend"
+    exec npm start
+) &
+PIDS+=($!)
+
+echo ""
+echo "================================================================="
+echo " All services running!"
+echo "   - Web Dashboard      : http://localhost:3000"
+echo "   - Backend API Docs   : http://localhost:8000/docs"
+echo "   - Annotation Editor  : http://localhost:8000/editor/"
+echo " Press Ctrl+C to terminate all services."
+echo "================================================================="
+
+wait

```

## Callers and Dependents Affected
./scripts/dev.sh

## Configuration and Environment
`SURVEY_DATA_ROOT`

## Tests Covering This File
Executed and verified process trapping.

## Port Notes for Nagarscan-ai
Standard dev script for Linux/macOS.
