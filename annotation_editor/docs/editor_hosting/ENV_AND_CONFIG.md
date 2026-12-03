# Environment Variables and Configuration Guide

This document details all configuration options and environment variables introduced for hosting the Flask Annotation Editor behind the FastAPI reverse proxy under `/editor`.

---

## Environment Variables Reference

| Service | Variable | Default | Type | Description |
|---|---|---|---|---|
| **backend** | `EDITOR_ENABLED` | `true` | `bool` | Master switch. When `false`, `/editor` routes return 404 and the reachability check is disabled. |
| **backend** | `EDITOR_INTERNAL_URL` | `http://127.0.0.1:5000` | `str` | URL where the private upstream Flask editor service is reachable. |
| **backend** | `EDITOR_PROXY_TIMEOUT_SECONDS` | `300` | `float` | Read and connect timeout in seconds for proxied upstream requests (extended for long Save All and Bulk Delete operations). |
| **backend** | `EDITOR_LOGIN_REDIRECT` | `${FRONTEND_URL}/admin/login` | `str` | Destination URL for unauthenticated browser navigation requests (GET with `Accept: text/html`). |
| **backend** | `SURVEY_DATA_ROOT` | *(repo root)* | `path` | Root directory containing `gps_tracks/`, `processed/`, `Clean_processed/`, etc. In production, points to the mounted GCS bucket path (e.g. `/data`). |
| **editor** | `EDITOR_URL_PREFIX` | `""` | `str` | Base path prefix. Set to `/editor` when running behind the FastAPI proxy; leave empty when running standalone. |
| **editor** | `ROOT_DIR` | *(must be set)* | `path` | Shared survey data root directory. Must equal `SURVEY_DATA_ROOT`. |
| **editor** | `EDITOR_WORKSPACE_DIR` | `<ROOT_DIR>/Clean_processed/.workspace` | `path` | Local directory for temporary files, parser cache, and logs. In cloud setups, configure to local/ephemeral disk (`/tmp/editor_ws`). |
| **editor** | `STORAGE_PREFLIGHT` | `true` | `bool` | When `true`, runs the sentinel write/read self-test at server start. |
| **editor** | `STORAGE_WRITE_CHECK_FILE` | `<ROOT_DIR>/Clean_processed/.editor_write_check` | `path` | Scratch file path for the storage preflight self-test. |
| **frontend** | `REACT_APP_EDITOR_URL` | `${REACT_APP_BACKEND_URL}/editor/` | `str` | Target URL for the "Annotation Editor" navigation link in `AdminPanel.js`. |

---

## Example `.env` Configurations

### 1. Local Development (`.env` in repo root)
```bash
# Data directory
SURVEY_DATA_ROOT=/home/kshana/Nagarscan-AI-goa
ROOT_DIR=/home/kshana/Nagarscan-AI-goa

# Backend
PORT=8000
EDITOR_ENABLED=true
EDITOR_INTERNAL_URL=http://127.0.0.1:5000
FRONTEND_URL=http://localhost:3000

# Editor
EDITOR_URL_PREFIX=/editor
EDITOR_WORKSPACE_DIR=/tmp/editor_ws
STORAGE_PREFLIGHT=true

# Frontend
REACT_APP_BACKEND_URL=http://localhost:8000
REACT_APP_EDITOR_URL=http://localhost:8000/editor/
```

### 2. Docker Compose (`docker-compose.yml`)
In Docker Compose, services communicate over the internal docker bridge network:
- `backend` sets `EDITOR_INTERNAL_URL=http://editor:5000`
- `editor` sets `ROOT_DIR=/data`, `EDITOR_URL_PREFIX=/editor`
- Data root is mounted into both containers at `/data`.

### 3. Google Cloud Run (Production with Cloud Storage FUSE)
- Mount GCS bucket to `/data` in both containers.
- Backend env:
  ```bash
  SURVEY_DATA_ROOT=/data
  EDITOR_ENABLED=true
  EDITOR_INTERNAL_URL=https://annotation-editor-...run.app
  FRONTEND_URL=https://app.drishti.ai
  ```
- Editor env:
  ```bash
  ROOT_DIR=/data
  EDITOR_URL_PREFIX=/editor
  EDITOR_WORKSPACE_DIR=/tmp/editor_ws
  STORAGE_PREFLIGHT=true
  ```
