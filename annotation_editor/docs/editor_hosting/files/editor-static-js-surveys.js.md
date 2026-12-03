# File Documentation: `editor/static/js/surveys.js`

## Status
**MODIFIED**

## Why This File Changed
Adds apiUrl() helper for survey list API calls and toggles storage failure warning banner.

## Summary of Changes
- Defines self-contained apiUrl() helper.
- Replaced /api/surveys, /api/open_survey, /api/close_survey with apiUrl().
- Inspects data.storage.writable and toggles #storage-banner visibility.

## Symbols Table
| `apiUrl(path: string) -> string` | Added | Local prefix resolver |

## Exact Diff
```diff
diff --git a/editor/static/js/surveys.js b/editor/static/js/surveys.js
index e1373eb..a80f180 100644
--- a/editor/static/js/surveys.js
+++ b/editor/static/js/surveys.js
@@ -9,6 +9,13 @@
 
 "use strict";
 
+// apiUrl: resolve a /api/... path relative to EDITOR_BASE prefix (set by template).
+// surveys.js defines its own copy so it does not depend on editor.js load order.
+function apiUrl(path) {
+  const base = (typeof window.EDITOR_BASE === "string") ? window.EDITOR_BASE : "";
+  return base + path;
+}
+
 // ---------------------------------------------------------------------------
 // Public API (called by editor.js and the HTML)
 // ---------------------------------------------------------------------------
@@ -28,7 +35,7 @@ async function loadSurveyList() {
 
   let data;
   try {
-    const res = await fetch("/api/surveys");
+    const res = await fetch(apiUrl("/api/surveys"));
     data = await res.json();
   } catch (err) {
     loading.classList.add("hidden");
@@ -47,6 +54,13 @@ async function loadSurveyList() {
 
   _renderSurveyTable(data);
   container.classList.remove("hidden");
+
+  // Storage write-check banner
+  const banner = document.getElementById("storage-banner");
+  if (banner) {
+    const writable = data.storage && data.storage.writable;
+    banner.classList.toggle("hidden", writable !== false);
+  }
 }
 
 /**
@@ -62,7 +76,7 @@ async function openSurvey(surveyNo, vid) {
 
   let data;
   try {
-    const res = await fetch("/api/open_survey", {
+    const res = await fetch(apiUrl("/api/open_survey"), {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({ survey_no: surveyNo, vid }),
@@ -100,7 +114,7 @@ async function closeSurvey() {
 
   let data;
   try {
-    const res = await fetch("/api/close_survey", { method: "POST" });
+    const res = await fetch(apiUrl("/api/close_survey"), { method: "POST" });
     data = await res.json();
   } catch (err) {
     toast("⚠ Network error while closing: " + err.message, "error");

```

## Callers and Dependents Affected
Survey selection screen.

## Configuration and Environment
`window.EDITOR_BASE`

## Tests Covering This File
editor/tests/test_hosting.py

## Port Notes for Nagarscan-ai
Clean self-contained helper prevents script ordering dependencies.
