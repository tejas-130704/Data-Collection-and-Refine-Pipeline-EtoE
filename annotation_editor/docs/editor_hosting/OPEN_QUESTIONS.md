# Open Questions, Assumptions, and Operational Notes

This document records architectural assumptions, detected environment details, and items deferred for cloud verification.

---

## 1. Detected Production Environment
- **Platform:** Google Cloud Run with Cloud Storage FUSE mount is strongly indicated by `server.py` (`_IS_CLOUD_RUN = bool(os.environ.get("K_SERVICE"))`, `SURVEY_DATA_ROOT` comments mentioning Cloud Run volume mounts, port 8080 in Dockerfiles).
- **Filesystem Semantics:** Cloud Storage FUSE does not provide POSIX advisory file locking. Multiple container instances writing to the same object result in last-write-wins semantics.
- **Decision:** The Editor must run as a single instance (`--max-instances=1`) with exactly 1 worker process. The Dashboard Backend can scale out (`--max-instances=10`) because it only reverse-proxies editor traffic and reads survey data.

---

## 2. Assumptions Made
1. **Single Open Survey in Memory:**
   The Flask annotation editor uses process-level in-memory state (`parser_state`, `CONFIG`). It is assumed that concurrent editing sessions by different admins on different surveys are not supported simultaneously on a single editor worker without switching the active survey.
2. **Workspace Location:**
   On cloud container mounts, setting `EDITOR_WORKSPACE_DIR` to local disk (e.g. `/tmp/editor_ws`) is assumed to be required to prevent high IOPS on temporary sharding files from degrading FUSE performance.
3. **Admin Cookie Domain:**
   Because the reverse proxy serves `/editor/*` on the same backend origin, browser cookies (`admin_session_token`) are automatically passed to `/editor/*` without needing cross-origin credentials or separate auth flows.

---

## 3. Items Not Executed / Awaiting Live Cloud Verification
1. **Live GCP Commands:**
   `scripts/gcp/setup_storage_iam.sh` was validated in dry-run mode. Live cloud execution was not performed because live cloud credentials and real project IDs were not provided in this pair programming session.
2. **FUSE Stat Cache Latency in Real Deployment:**
   FUSE stat-cache latency was simulated with a 30-second TTL recommendation. In live production, observe whether 30s or 60s is optimal for your team's survey review workflow.
