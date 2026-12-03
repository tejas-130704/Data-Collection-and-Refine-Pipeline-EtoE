# File Documentation: `frontend/Dockerfile`

## Status
**MODIFIED**

## Why This File Changed
Adds REACT_APP_EDITOR_URL build argument and environment variable for Create React App.

## Summary of Changes
- Declares ARG REACT_APP_EDITOR_URL and ENV REACT_APP_EDITOR_URL.

## Symbols Table
N/A

## Exact Diff
```diff
diff --git a/frontend/Dockerfile b/frontend/Dockerfile
index fd59372..05fc618 100644
--- a/frontend/Dockerfile
+++ b/frontend/Dockerfile
@@ -6,9 +6,11 @@ WORKDIR /app/frontend
 ARG REACT_APP_BACKEND_URL
 ARG REACT_APP_GOOGLE_MAPS_API_KEY
 ARG REACT_APP_PANORAMA_REAR_AS_FRONT=true
+ARG REACT_APP_EDITOR_URL
 ENV REACT_APP_BACKEND_URL=${REACT_APP_BACKEND_URL}
 ENV REACT_APP_GOOGLE_MAPS_API_KEY=${REACT_APP_GOOGLE_MAPS_API_KEY}
 ENV REACT_APP_PANORAMA_REAR_AS_FRONT=${REACT_APP_PANORAMA_REAR_AS_FRONT}
+ENV REACT_APP_EDITOR_URL=${REACT_APP_EDITOR_URL}
 
 COPY frontend/package*.json /app/frontend/
 # --legacy-peer-deps: CRA/eslint 9 vs @typescript-eslint nested peers (warnings only).

```

## Callers and Dependents Affected
Docker build

## Configuration and Environment
`REACT_APP_EDITOR_URL`

## Tests Covering This File
Docker build argument validation

## Port Notes for Nagarscan-ai
Allows configuring custom editor URL during production image build.
