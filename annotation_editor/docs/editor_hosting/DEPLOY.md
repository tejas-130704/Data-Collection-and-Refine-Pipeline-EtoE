# Cloud Deployment Guide: Annotation Editor on Google Cloud Run

This guide explains how to deploy the Nagarscan Web App and the Annotation Editor to Google Cloud Run with shared access to survey data via Cloud Storage FUSE.

---

## Deployment Architecture Options

### Option 1: Separate Private Editor Service (Recommended for Multi-Instance Backend)

In this architecture, the Editor runs as an internal, private Cloud Run service, while the Dashboard Backend runs as a public-facing Cloud Run service that reverse-proxies requests matching `/editor/*`.

```
Browser ──► Drishti Backend (FastAPI, Public)
                │  (Verifies admin auth session cookie)
                │  (Reverse-proxies /editor/* to upstream)
                ▼
        Annotation Editor (Private Cloud Run, Ingress: Internal)
                │  --max-instances=1
                │  1 Gunicorn worker, 8 threads
                ▼
        Cloud Storage Bucket (gs://$BUCKET mounted at /data)
```

#### Advantages
- The Dashboard Backend can scale out to multiple instances (`--max-instances=10`) without corrupting editor state.
- Editor process resources (CPU/memory used for Pillow/OpenCV rendering and Save All operations) are isolated from general dashboard API traffic.
- The editor service has no public IP or public URL and rejects unauthenticated requests.

#### Deployment Commands

##### 1. Create Dedicated Service Accounts & IAM Roles
Run the idempotent IAM script in apply mode:
```bash
PROJECT_ID="your-project-id" \
BUCKET="your-data-bucket" \
./scripts/gcp/setup_storage_iam.sh --apply
```

##### 2. Build and Push Container Images
```bash
# Build Editor
docker build -f editor/Dockerfile -t gcr.io/${PROJECT_ID}/annotation-editor:latest .
docker push gcr.io/${PROJECT_ID}/annotation-editor:latest

# Build Backend
docker build -f backend/Dockerfile -t gcr.io/${PROJECT_ID}/drishti-backend:latest .
docker push gcr.io/${PROJECT_ID}/drishti-backend:latest
```

##### 3. Deploy the Editor Service
```bash
gcloud run deploy annotation-editor \
    --image="gcr.io/${PROJECT_ID}/annotation-editor:latest" \
    --region="asia-south1" \
    --project="${PROJECT_ID}" \
    --service-account="sa-annotation-editor@${PROJECT_ID}.iam.gserviceaccount.com" \
    --ingress=internal \
    --no-allow-unauthenticated \
    --max-instances=1 \
    --concurrency=8 \
    --cpu=2 \
    --memory=4Gi \
    --timeout=300s \
    --add-volume="name=data,type=cloud-storage,bucket=${BUCKET},mount-options=uid=1000;gid=1000;file-mode=0664;dir-mode=0775;stat-cache-ttl-secs=30" \
    --add-volume-mount="volume=data,mount-path=/data" \
    --set-env-vars="ROOT_DIR=/data,EDITOR_URL_PREFIX=/editor,EDITOR_WORKSPACE_DIR=/tmp/editor_ws,STORAGE_PREFLIGHT=true"
```

##### 4. Deploy the Backend Service
```bash
EDITOR_URL=$(gcloud run services describe annotation-editor --region=asia-south1 --format='value(status.url)')

gcloud run deploy drishti-backend \
    --image="gcr.io/${PROJECT_ID}/drishti-backend:latest" \
    --region="asia-south1" \
    --project="${PROJECT_ID}" \
    --service-account="sa-dashboard-backend@${PROJECT_ID}.iam.gserviceaccount.com" \
    --ingress=all \
    --allow-unauthenticated \
    --min-instances=1 \
    --max-instances=10 \
    --cpu=2 \
    --memory=2Gi \
    --timeout=300s \
    --add-volume="name=data,type=cloud-storage,bucket=${BUCKET},mount-options=uid=1000;gid=1000;file-mode=0664;dir-mode=0775;stat-cache-ttl-secs=60" \
    --add-volume-mount="volume=data,mount-path=/data" \
    --set-env-vars="SURVEY_DATA_ROOT=/data,EDITOR_ENABLED=true,EDITOR_INTERNAL_URL=${EDITOR_URL},EDITOR_PROXY_TIMEOUT_SECONDS=300,FRONTEND_URL=https://app.drishti.ai"
```

##### 5. Deploy the Frontend Service
```bash
gcloud builds submit frontend \
    --config=frontend/cloudbuild.yaml \
    --project="${PROJECT_ID}"

gcloud run deploy drishti-frontend \
    --image="asia-south1-docker.pkg.dev/${PROJECT_ID}/${PROJECT_ID}/frontend:latest" \
    --region="asia-south1" \
    --project="${PROJECT_ID}" \
    --allow-unauthenticated
```


---

### Option 2: Sidecar Container on Single Cloud Run Service

Cloud Run supports multi-container services (sidecars). In this configuration, the Backend container and the Editor container run inside the same Cloud Run pod sharing `localhost` and local disk volumes.

#### Advantages
- Simpler networking: `EDITOR_INTERNAL_URL=http://127.0.0.1:5000` (no VPC or service token needed).
- Shared memory volume between containers.

#### Critical Limitation
- **The service must be strictly pinned to `--max-instances=1`.** If the service scales to 2 or more instances, consecutive HTTP requests to `/editor/...` would land on different instances with separate in-memory state, corrupting open survey sessions.

---

## Critical Cloud Run & FUSE Considerations

1. **Keep Workspace on Local Disk:**
   Always set `EDITOR_WORKSPACE_DIR=/tmp/editor_ws`. Never point the workspace or parser temporary cache at the `/data` FUSE mount. Cloud Storage FUSE does not support fast random-access locking, and high IOPS on small temporary files would cause major latency.
2. **Stat Cache TTL:**
   Cloud Run Cloud Storage FUSE mounts use a metadata stat cache (default TTL 60 seconds). When the editor saves `Clean_processed/`, it can take up to the stat cache TTL (30–60s) for the backend to see the newly written files.
3. **Memory Sizing:**
   Memory consumed by the container writable filesystem and the Cloud Storage FUSE cache counts toward the container's memory limit. The Editor is allocated `4Gi` to accommodate large Struct2 JSON files and multi-threaded image frame generation.
4. **Exactly 1 Gunicorn Worker:**
   The Flask editor relies on `parser_state` in process memory. Gunicorn must run with `--workers 1` and multiple threads (`--threads 8`).
