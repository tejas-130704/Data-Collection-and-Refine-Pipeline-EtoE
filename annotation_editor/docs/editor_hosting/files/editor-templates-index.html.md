# File Documentation: `editor/templates/index.html`

## Status
**MODIFIED**

## Why This File Changed
Injects window.EDITOR_BASE, prefixes stylesheet/scripts, and adds storage warning banner.

## Summary of Changes
- Replaces /static/css/style.css with {{ prefix }}/static/css/style.css.
- Replaces /static/js/*.js with {{ prefix }}/static/js/*.js.
- Injects <script>window.EDITOR_BASE = {{ prefix | tojson }};</script>.
- Adds #storage-banner div element.

## Symbols Table
HTML Template structure

## Exact Diff
```diff
diff --git a/editor/templates/index.html b/editor/templates/index.html
index bca4e78..eb60e25 100644
--- a/editor/templates/index.html
+++ b/editor/templates/index.html
@@ -8,7 +8,7 @@
 <link rel="preconnect" href="https://fonts.googleapis.com">
 <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
 <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap" rel="stylesheet">
-<link rel="stylesheet" href="/static/css/style.css">
+<link rel="stylesheet" href="{{ prefix }}/static/css/style.css">
 </head>
 <body>
 
@@ -291,7 +291,13 @@
 <!-- ── Toast notification ────────────────────────────────────────────── -->
 <div id="toast" class="toast hidden"></div>
 
-<script src="/static/js/surveys.js"></script>
-<script src="/static/js/editor.js"></script>
+<!-- ── Storage warning banner (shown when storage_writable is false) ───── -->
+<div id="storage-banner" class="storage-banner hidden">
+  ⚠ Storage is <strong>not writable</strong>. Saving is disabled. Check server logs and permissions.
+</div>
+
+<script>window.EDITOR_BASE = {{ prefix | tojson }};</script>
+<script src="{{ prefix }}/static/js/surveys.js"></script>
+<script src="{{ prefix }}/static/js/editor.js"></script>
 </body>
 </html>
\ No newline at end of file

```

## Callers and Dependents Affected
editor/app.py index() route

## Configuration and Environment
`prefix passed from Flask route`

## Tests Covering This File
editor/tests/test_hosting.py::test_index_with_prefix, test_index_without_prefix

## Port Notes for Nagarscan-ai
Jinja2 template renders valid HTML with empty or /editor prefix.
