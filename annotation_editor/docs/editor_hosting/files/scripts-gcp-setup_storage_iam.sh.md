# File Documentation: `scripts/gcp/setup_storage_iam.sh`

## Status
**NEW**

## Why This File Changed
Sets up dedicated service accounts and bucket-level IAM roles with dry-run support.

## Summary of Changes
- Creates sa-annotation-editor and sa-dashboard-backend service accounts.
- Grants roles/storage.objectUser on gs://${BUCKET}.
- Defaults to DRY RUN mode; executes only with --apply.

## Symbols Table
Shell script

## Exact Diff
```diff
diff --git a/scripts/gcp/setup_storage_iam.sh b/scripts/gcp/setup_storage_iam.sh
new file mode 100755
index 0000000..f5442ee
--- /dev/null
+++ b/scripts/gcp/setup_storage_iam.sh
@@ -0,0 +1,76 @@
+#!/usr/bin/env bash
+# =============================================================================
+# scripts/gcp/setup_storage_iam.sh
+# Sets up dedicated IAM service accounts and least-privilege bucket roles.
+#
+# Defaults to DRY RUN mode. Pass --apply to execute commands.
+# =============================================================================
+set -euo pipefail
+
+APPLY=false
+if [[ "${1:-}" == "--apply" ]]; then
+    APPLY=true
+fi
+
+PROJECT_ID="${PROJECT_ID:-<YOUR_PROJECT_ID>}"
+BUCKET="${BUCKET:-<YOUR_DATA_BUCKET>}"
+
+SA_EDITOR="sa-annotation-editor@${PROJECT_ID}.iam.gserviceaccount.com"
+SA_BACKEND="sa-dashboard-backend@${PROJECT_ID}.iam.gserviceaccount.com"
+
+echo "================================================================="
+echo " GCP Cloud Storage IAM Setup (Least Privilege)"
+echo " Project : $PROJECT_ID"
+echo " Bucket  : gs://$BUCKET"
+echo " Mode    : $(if [ "$APPLY" = true ]; then echo 'APPLY (live)'; else echo 'DRY RUN (no changes)'; fi)"
+echo "================================================================="
+
+run_cmd() {
+    echo ">> $*"
+    if [ "$APPLY" = true ]; then
+        eval "$@"
+    fi
+}
+
+echo ""
+echo "--- 1. Service Account Creation ---"
+run_cmd "gcloud iam service-accounts create sa-annotation-editor \
+    --project='$PROJECT_ID' \
+    --display-name='Annotation Editor Service Account' || true"
+
+run_cmd "gcloud iam service-accounts create sa-dashboard-backend \
+    --project='$PROJECT_ID' \
+    --display-name='Dashboard Backend Service Account' || true"
+
+echo ""
+echo "--- 2. Bucket-Level Role Grants ---"
+# Editor needs objectUser on the bucket to read processed/ and create/overwrite Clean_processed/
+run_cmd "gcloud storage buckets add-iam-policy-binding 'gs://$BUCKET' \
+    --project='$PROJECT_ID' \
+    --member='serviceAccount:$SA_EDITOR' \
+    --role='roles/storage.objectUser'"
+
+# Backend needs objectUser if it atomic-writes processed/<campaign>/global_*.json cache
+run_cmd "gcloud storage buckets add-iam-policy-binding 'gs://$BUCKET' \
+    --project='$PROJECT_ID' \
+    --member='serviceAccount:$SA_BACKEND' \
+    --role='roles/storage.objectUser'"
+
+echo ""
+echo "--- 3. Optional Service Invoker Role (for separate private editor) ---"
+run_cmd "gcloud run services add-iam-policy-binding annotation-editor \
+    --project='$PROJECT_ID' \
+    --region='asia-south1' \
+    --member='serviceAccount:$SA_BACKEND' \
+    --role='roles/run.invoker' || true"
+
+echo ""
+echo "================================================================="
+if [ "$APPLY" = false ]; then
+    echo " DRY RUN COMPLETE. No changes were made."
+    echo " To execute these commands on GCP, run:"
+    echo "   PROJECT_ID='my-project' BUCKET='my-bucket' ./scripts/gcp/setup_storage_iam.sh --apply"
+else
+    echo " LIVE APPLY COMPLETE."
+fi
+echo "================================================================="

```

## Callers and Dependents Affected
./scripts/gcp/setup_storage_iam.sh [--apply]

## Configuration and Environment
`PROJECT_ID, BUCKET`

## Tests Covering This File
Dry-run execution verified.

## Port Notes for Nagarscan-ai
Idempotent script safe to run multiple times.
