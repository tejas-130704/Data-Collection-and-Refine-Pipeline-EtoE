# File Documentation: `editor/Dockerfile`

## Status
**NEW**

## Why This File Changed
Containerizes the Flask Annotation Editor using Python 3.11-slim with system libraries and gunicorn.

## Summary of Changes
- Build context: repository root.
- Installs OpenCV/Pillow system libraries (libglib2.0-0, libgl1-mesa-glx).
- Installs requirements.txt including gunicorn.
- Configures gunicorn app:app with 1 worker, 8 threads, and 300s timeout.

## Symbols Table
N/A (Dockerfile)

## Exact Diff
```diff
diff --git a/editor/Dockerfile b/editor/Dockerfile
new file mode 100644
index 0000000..61a6c89
--- /dev/null
+++ b/editor/Dockerfile
@@ -0,0 +1,45 @@
+# editor/Dockerfile
+# Build context: repo root (same pattern as backend/Dockerfile).
+# Usage: docker build -f editor/Dockerfile -t annotation-editor .
+#
+# IMPORTANT — one worker only:
+#   The editor keeps the open survey and the loaded JSON in process-global state
+#   (parser_state, CONFIG).  Running more than one gunicorn worker would give each
+#   worker its own copy of that state, causing edits in one worker to be invisible
+#   to the next request, which may land on a different worker.  Multiple threads
+#   within the same worker are fine because they share the same memory.
+#   See docs/editor_hosting/DEPLOY.md for Cloud Run implications.
+
+FROM python:3.11-slim
+
+ENV PYTHONDONTWRITEBYTECODE=1
+ENV PYTHONUNBUFFERED=1
+
+WORKDIR /app
+
+# Install system libraries needed by OpenCV and Pillow.
+RUN apt-get update && apt-get install -y --no-install-recommends \
+    libglib2.0-0 \
+    libgl1-mesa-glx \
+    && rm -rf /var/lib/apt/lists/*
+
+# Install Python dependencies first (better layer caching).
+COPY editor/requirements.txt /app/requirements.txt
+ENV PIP_DEFAULT_TIMEOUT=300
+RUN pip install --no-cache-dir --retries 10 -r /app/requirements.txt
+
+# Copy editor source.
+COPY editor /app/editor
+
+WORKDIR /app/editor
+
+EXPOSE 5000
+
+# One worker (stateful in-memory survey state).
+# 8 threads handle concurrent requests (image renders, API calls) in the same worker.
+# Timeout 300 s for Save All, which renders every frame.
+CMD ["gunicorn", "app:app", \
+     "--bind", "0.0.0.0:5000", \
+     "--workers", "1", \
+     "--threads", "8", \
+     "--timeout", "300"]

```

## Callers and Dependents Affected
docker build, docker-compose.yml, Cloud Run builds.

## Configuration and Environment
`PORT=5000, ROOT_DIR, EDITOR_URL_PREFIX, EDITOR_WORKSPACE_DIR`

## Tests Covering This File
Built container / python import validation.

## Port Notes for Nagarscan-ai
Ensure build context is repo root so editor/ directory can be copied.
