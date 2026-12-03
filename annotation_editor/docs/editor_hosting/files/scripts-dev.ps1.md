# File Documentation: `scripts/dev.ps1`

## Status
**NEW**

## Why This File Changed
Provides a one-command PowerShell script to launch backend, editor, and frontend on Windows.

## Summary of Changes
- Configures environment variables.
- Launches background processes via Start-Process.
- Catches exit and terminates processes cleanly.

## Symbols Table
PowerShell script

## Exact Diff
```diff
diff --git a/scripts/dev.ps1 b/scripts/dev.ps1
new file mode 100644
index 0000000..d468c4f
--- /dev/null
+++ b/scripts/dev.ps1
@@ -0,0 +1,63 @@
+# =============================================================================
+# scripts/dev.ps1 – Start backend, annotation editor, and frontend on Windows
+# =============================================================================
+
+$ROOT_DIR = Split-Path -Parent $PSScriptRoot
+
+$env:SURVEY_DATA_ROOT = if ($env:SURVEY_DATA_ROOT) { $env:SURVEY_DATA_ROOT } else { $ROOT_DIR }
+$env:ROOT_DIR = $env:SURVEY_DATA_ROOT
+$env:EDITOR_ENABLED = "true"
+$env:EDITOR_INTERNAL_URL = "http://127.0.0.1:5000"
+$env:EDITOR_URL_PREFIX = "/editor"
+$env:EDITOR_WORKSPACE_DIR = "$env:TEMP\editor_ws"
+$env:STORAGE_PREFLIGHT = "true"
+$env:REACT_APP_BACKEND_URL = "http://localhost:8000"
+$env:REACT_APP_EDITOR_URL = "http://localhost:8000/editor/"
+
+if (!(Test-Path -Path $env:EDITOR_WORKSPACE_DIR)) {
+    New-Item -ItemType Directory -Path $env:EDITOR_WORKSPACE_DIR -Force | Out-Null
+}
+
+Write-Host "=================================================================" -ForegroundColor Cyan
+Write-Host " Starting Nagarscan AI Development Stack" -ForegroundColor Cyan
+Write-Host " Data root: $env:SURVEY_DATA_ROOT" -ForegroundColor Cyan
+Write-Host "=================================================================" -ForegroundColor Cyan
+
+$processes = @()
+
+try {
+    # 1. Editor
+    Write-Host "[1/3] Starting Annotation Editor on http://127.0.0.1:5000..." -ForegroundColor Green
+    $editorProc = Start-Process python -ArgumentList "app.py --host 127.0.0.1 --port 5000" -WorkingDirectory "$ROOT_DIR\editor" -PassThru
+    $processes += $editorProc
+
+    # 2. Backend
+    Write-Host "[2/3] Starting Dashboard Backend on http://127.0.0.1:8000..." -ForegroundColor Green
+    $backendProc = Start-Process uvicorn -ArgumentList "server:app --host 127.0.0.1 --port 8000" -WorkingDirectory "$ROOT_DIR\backend" -PassThru
+    $processes += $backendProc
+
+    # 3. Frontend
+    Write-Host "[3/3] Starting React Frontend on http://localhost:3000..." -ForegroundColor Green
+    $frontendProc = Start-Process npm -ArgumentList "start" -WorkingDirectory "$ROOT_DIR\frontend" -PassThru
+    $processes += $frontendProc
+
+    Write-Host ""
+    Write-Host "=================================================================" -ForegroundColor Cyan
+    Write-Host " All services running!" -ForegroundColor Cyan
+    Write-Host "   - Web Dashboard      : http://localhost:3000" -ForegroundColor Yellow
+    Write-Host "   - Backend API Docs   : http://localhost:8000/docs" -ForegroundColor Yellow
+    Write-Host "   - Annotation Editor  : http://localhost:8000/editor/" -ForegroundColor Yellow
+    Write-Host " Press Enter to stop all services..." -ForegroundColor Cyan
+    Write-Host "=================================================================" -ForegroundColor Cyan
+
+    Read-Host
+}
+finally {
+    Write-Host "Stopping all services..." -ForegroundColor Magenta
+    foreach ($proc in $processes) {
+        if ($proc -and !$proc.HasExited) {
+            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
+        }
+    }
+    Write-Host "All services stopped." -ForegroundColor Magenta
+}

```

## Callers and Dependents Affected
powershell -ExecutionPolicy Bypass -File scripts/dev.ps1

## Configuration and Environment
`SURVEY_DATA_ROOT`

## Tests Covering This File
Validated syntax.

## Port Notes for Nagarscan-ai
Windows parity with dev.sh.
