# Storage Permissions & Cloud Storage FUSE Configuration

This document specifies the least-privilege IAM design, Cloud Storage FUSE mount options, known filesystem semantics, and the operational runbook for data persistence.

---

## 1. IAM Least-Privilege Role Matrix

Access is configured strictly at the **bucket level** (`gs://${BUCKET}`) with Uniform Bucket-Level Access enabled. No project-wide roles (`roles/editor`, `roles/owner`, `roles/storage.admin`) and no default compute service accounts are used.

| Service Identity | Principal Name | Bucket Role | Rationale |
|---|---|---|---|
| **Annotation Editor** | `sa-annotation-editor@${PROJECT}.iam.gserviceaccount.com` | `roles/storage.objectUser` | Reads `processed/`, writes `Clean_processed/` (JSON, frames, logs). Requires create, overwrite, list, and delete permissions. |
| **Dashboard Backend** | `sa-dashboard-backend@${PROJECT}.iam.gserviceaccount.com` | `roles/storage.objectUser` | Reads all survey directories and writes atomic global cache summaries (`processed/<campaign>/global_*.json`). |
| **Backend-to-Editor Invoker** *(Option 1 only)* | `sa-dashboard-backend@${PROJECT}.iam.gserviceaccount.com` | `roles/run.invoker` | Allows the backend to invoke the private, internal Cloud Run Editor service. |

> **Hardening Note:** Where IAM Conditions are enabled on GCS, write access for `sa-annotation-editor` can be restricted with a condition matching resource names `projects/_/buckets/${BUCKET}/objects/Clean_processed/*`.

---

## 2. Cloud Storage FUSE Mount Options

Cloud Run mounts the Cloud Storage bucket via Cloud Storage FUSE into `/data`. The following mount options must be passed to `--add-volume`:

```
mount-options="uid=1000;gid=1000;file-mode=0664;dir-mode=0775;stat-cache-ttl-secs=30"
```

### Explanation of Mount Flags:
- `uid=1000;gid=1000`: Ensures non-root container users have ownership and write permissions over mounted directories.
- `file-mode=0664;dir-mode=0775`: Sets POSIX permissions allowing read and write access for container processes.
- `stat-cache-ttl-secs=30`: Cloud Storage FUSE caches object metadata locally. Setting this to 30 seconds ensures the backend perceives new `Clean_processed` files written by the editor within half a minute, while maintaining acceptable metadata API request counts.

---

## 3. Cloud Storage FUSE Semantics and Limitations

1. **No File Locking:** Cloud Storage FUSE is not a POSIX filesystem and does not support byte-range file locking (`fcntl` / `flock`).
2. **Last-Write-Wins:** If two concurrent writers replace the same object, the last completed write wins.
3. **Mitigation Enforced in Architecture:**
   - Editor runs with strictly `--max-instances=1` and `--workers 1`.
   - The dashboard backend never writes to `Clean_processed/`; only the editor writes there.
   - The editor verifies every written JSON immediately post-write via re-reading and JSON decoding (`AnnotationParser.write_json`).
   - High-churn temporary files (parser cache, session state) are kept on local container disk (`EDITOR_WORKSPACE_DIR=/tmp/editor_ws`), never on the FUSE mount.

---

## 4. Manual Verification Runbook for Deployer

After deploying to Google Cloud Run, execute the following steps to verify full storage functionality:

1. **Deploy Services:** Execute `./scripts/gcp/setup_storage_iam.sh --apply` and deploy containers via `scripts/gcp/deploy_commands.md`.
2. **Open Editor:** Log into the dashboard as admin, navigate to `/admin`, and click **Annotation Editor**.
3. **Check Preflight Banner:** Confirm that the red *"Storage is not writable"* banner is **not** visible.
4. **Inspect Container Health:** Run `curl https://${BACKEND_URL}/health`. Verify:
   ```json
   "editor": { "enabled": true, "internal_url_reachable": true },
   "storage": { "data_root_exists": true, "clean_processed_exists": true, "readable": true }
   ```
5. **Save Survey Annotations:** Open a test survey in the editor, make an edit (e.g. adjust a bounding box), and click **Save Frame** or **Save All**.
6. **Verify GCS Storage:** In the Google Cloud Console or CLI, verify the file exists:
   ```bash
   gcloud storage ls gs://${BUCKET}/Clean_processed/survey*/VID_*/
   ```
7. **Verify Dashboard Overlay:** Wait 30–60s (stat-cache TTL). Confirm the dashboard reflects the clean annotations without needing a restart.
8. **Simulate Permission Revocation:** Temporarily revoke `roles/storage.objectUser` from `sa-annotation-editor`. Refresh the editor; confirm the red warning banner appears and saving is blocked. Re-grant the role.

---

## 5. Rollback Procedures

To revoke permissions and revert IAM configuration:

```bash
# Revoke editor bucket permissions
gcloud storage buckets remove-iam-policy-binding "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --member="serviceAccount:sa-annotation-editor@${PROJECT_ID}.iam.gserviceaccount.com" \
    --role="roles/storage.objectUser"

# Revoke backend bucket permissions
gcloud storage buckets remove-iam-policy-binding "gs://${BUCKET}" \
    --project="${PROJECT_ID}" \
    --member="serviceAccount:sa-dashboard-backend@${PROJECT_ID}.iam.gserviceaccount.com" \
    --role="roles/storage.objectUser"
```
