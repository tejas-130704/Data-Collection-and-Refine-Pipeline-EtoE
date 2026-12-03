# File Documentation: `scripts/gcp/deploy_commands.md`

## Status
**NEW**

## Why This File Changed
Documents gcloud run deploy commands, FUSE mount options, and sizing for Cloud Run.

## Summary of Changes
- Documents separate private editor service deployment.
- Documents sidecar container alternative.
- Specifies memory sizing (4Gi for editor) and concurrency settings.

## Symbols Table
Markdown documentation / commands

## Exact Diff
```diff
diff --git a/scripts/gcp/deploy_commands.md b/scripts/gcp/deploy_commands.md
new file mode 100644
index 0000000..49adcc9
--- /dev/null
+++ b/scripts/gcp/deploy_commands.md
@@ -0,0 +1,63 @@
+# Cloud Run Deployment Commands (Template)
+
+This document contains copy-pasteable `gcloud run deploy` templates for running the Nagarscan Dashboard Backend and Annotation Editor on Google Cloud Run with Cloud Storage FUSE mounts.
+
+> **Status:** Template / Not Executed in this session.
+
+---
+
+## Architecture Options
+
+### Option 1: Separate Private Editor Service (Recommended)
+The editor runs as an internal Cloud Run service (`--ingress=internal`, `--no-allow-unauthenticated`), scaled strictly to `--max-instances=1`. The backend calls it over the private VPC or service mesh.
+
+#### 1. Deploy Editor Service
+```bash
+gcloud run deploy annotation-editor \
+    --image="gcr.io/${PROJECT_ID}/annotation-editor:latest" \
+    --region="${REGION:-asia-south1}" \
+    --project="${PROJECT_ID}" \
+    --service-account="sa-annotation-editor@${PROJECT_ID}.iam.gserviceaccount.com" \
+    --ingress=internal \
+    --no-allow-unauthenticated \
+    --max-instances=1 \
+    --concurrency=8 \
+    --cpu=2 \
+    --memory=4Gi \
+    --timeout=300s \
+    --add-volume="name=data,type=cloud-storage,bucket=${BUCKET},mount-options=uid=1000;gid=1000;file-mode=0664;dir-mode=0775;stat-cache-ttl-secs=30" \
+    --add-volume-mount="volume=data,mount-path=/data" \
+    --set-env-vars="ROOT_DIR=/data,EDITOR_URL_PREFIX=/editor,EDITOR_WORKSPACE_DIR=/tmp/editor_ws,STORAGE_PREFLIGHT=true"
+```
+
+*Notes on Editor deployment flags:*
+- `--max-instances=1`: **Mandatory.** The editor maintains in-memory survey state and the FUSE mount has no concurrency control.
+- `stat-cache-ttl-secs=30`: Balances write visibility with metadata API call volume.
+- `memory=4Gi`: Sized for largest survey JSON and Pillow / OpenCV frame caches in memory.
+
+#### 2. Deploy Dashboard Backend Service
+```bash
+gcloud run deploy drishti-backend \
+    --image="gcr.io/${PROJECT_ID}/drishti-backend:latest" \
+    --region="${REGION:-asia-south1}" \
+    --project="${PROJECT_ID}" \
+    --service-account="sa-dashboard-backend@${PROJECT_ID}.iam.gserviceaccount.com" \
+    --ingress=all \
+    --allow-unauthenticated \
+    --min-instances=1 \
+    --max-instances=10 \
+    --cpu=2 \
+    --memory=2Gi \
+    --add-volume="name=data,type=cloud-storage,bucket=${BUCKET},mount-options=uid=1000;gid=1000;file-mode=0664;dir-mode=0775;stat-cache-ttl-secs=60" \
+    --add-volume-mount="volume=data,mount-path=/data" \
+    --set-env-vars="SURVEY_DATA_ROOT=/data,EDITOR_ENABLED=true,EDITOR_INTERNAL_URL=https://annotation-editor-...run.app,EDITOR_PROXY_TIMEOUT_SECONDS=120,FRONTEND_URL=https://app.drishti.ai"
+```
+
+---
+
+### Option 2: Sidecar Container on Single Cloud Run Service
+Backend and Editor run within the same Cloud Run service sharing `localhost`.
+- Editor listens on `http://127.0.0.1:5000`
+- Backend listens on `0.0.0.0:8080`
+- Both share volume `/data`
+- **Important limitation:** The backend service must be pinned to `--max-instances=1` because editor sessions cannot be split across multiple backend instances.

```

## Callers and Dependents Affected
Cloud Run deployment operator

## Configuration and Environment
`Cloud Run deployment flags`

## Tests Covering This File
Syntax verified.

## Port Notes for Nagarscan-ai
Reference for DevOps team.
