# File Documentation: `editor/requirements.txt`

## Status
**MODIFIED**

## Why This File Changed
Adds gunicorn WSGI server for production deployment.

## Summary of Changes
- Appends gunicorn>=21.2.0.

## Symbols Table
N/A

## Exact Diff
```diff
diff --git a/editor/requirements.txt b/editor/requirements.txt
index 23237dc..fd4d36a 100644
--- a/editor/requirements.txt
+++ b/editor/requirements.txt
@@ -4,3 +4,4 @@ Pillow>=10.0.0
 numpy>=1.24.0
 pytest>=7.0.0
 python-dotenv>=1.0.0
+gunicorn>=21.0.0

```

## Callers and Dependents Affected
pip install -r editor/requirements.txt

## Configuration and Environment
`None`

## Tests Covering This File
Verified gunicorn app:app import.

## Port Notes for Nagarscan-ai
Single package addition.
