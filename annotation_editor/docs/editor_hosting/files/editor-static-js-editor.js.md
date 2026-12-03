# File Documentation: `editor/static/js/editor.js`

## Status
**MODIFIED**

## Why This File Changed
Replaces hardcoded /api/... and frame image URLs with apiUrl() helper resolving relative to window.EDITOR_BASE.

## Summary of Changes
- Defines BASE = window.EDITOR_BASE || '' and apiUrl(path) helper at top.
- Replaced 25+ fetch('/api/...') calls with fetch(apiUrl('/api/...')).
- Replaced frame image loading URL with apiUrl(/api/frame_image/...).
- Ensures backward compatibility: when EDITOR_BASE is empty, URLs remain identical to original.

## Symbols Table
| `apiUrl(path: string) -> string` | Added | Resolves API path relative to BASE |

## Exact Diff
```diff
diff --git a/editor/static/js/editor.js b/editor/static/js/editor.js
index 50301c1..a0e5134 100644
--- a/editor/static/js/editor.js
+++ b/editor/static/js/editor.js
@@ -5,6 +5,16 @@
 
 "use strict";
 
+// ---------------------------------------------------------------------------
+// URL prefix support  (set by the template when running behind a proxy)
+// BASE is '' when running standalone, '/editor' when behind FastAPI proxy.
+// ---------------------------------------------------------------------------
+const BASE = (typeof window.EDITOR_BASE === "string") ? window.EDITOR_BASE : "";
+function apiUrl(path) {
+  // path must start with /
+  return BASE + path;
+}
+
 const state = {
   frameIndices: [],
   currentPos: 0,
@@ -169,7 +179,7 @@ async function startNewTask() {
 
   let data;
   try {
-    const res = await fetch("/api/new_task", {
+    const res = await fetch(apiUrl("/api/new_task"), {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({ frames_dir: framesDir, json_path: jsonPath, output_dir: outputDir }),
@@ -216,7 +226,7 @@ async function continueTask() {
 
   let data;
   try {
-    const res = await fetch("/api/continue_task", {
+    const res = await fetch(apiUrl("/api/continue_task"), {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({ log_path: logPath }),
@@ -394,7 +404,7 @@ async function submitBulkDelete() {
 
   let data;
   try {
-    const res = await fetch("/api/detection/bulk_delete", {
+    const res = await fetch(apiUrl("/api/detection/bulk_delete"), {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({ label, from_frame: fromFrame, to_frame: toFrame }),
@@ -506,8 +516,8 @@ async function loadFrame(pos) {
   showOverlay("Loading\u2026");
 
   const [frameData] = await Promise.all([
-    fetch(`/api/frame/${state.currentFramePos}`).then(r => r.json()),
-    loadImage(`/api/frame_image/${state.currentFramePos}`),
+    fetch(apiUrl(`/api/frame/${state.currentFramePos}`)).then(r => r.json()),
+    loadImage(apiUrl(`/api/frame_image/${state.currentFramePos}`)),
   ]);
 
   hideOverlay();
@@ -1139,7 +1149,7 @@ function finishDrawBox(endCx, endCy) {
   const box = [Math.round(p1.x), Math.round(p1.y), Math.round(p2.x), Math.round(p2.y)];
 
   pushUndoSnapshot();
-  fetch("/api/detection/add", {
+  fetch(apiUrl("/api/detection/add"), {
     method: "POST",
     headers: { "Content-Type": "application/json" },
     body: JSON.stringify({ frame_position: state.currentFramePos, label, box_xyxy: box }),
@@ -1171,7 +1181,7 @@ function finishDrawGeometryLine(endCx, endCy) {
   const line_xyxy = [Math.round(p1.x), Math.round(p1.y), Math.round(p2.x), Math.round(p2.y)];
 
   pushUndoSnapshot();
-  fetch("/api/geometry/update", {
+  fetch(apiUrl("/api/geometry/update"), {
     method: "POST",
     headers: { "Content-Type": "application/json" },
     body: JSON.stringify({
@@ -1367,7 +1377,7 @@ function onGeometryWidthChange() {
 
 function clearGeometry() {
   pushUndoSnapshot();
-  fetch("/api/geometry/update", {
+  fetch(apiUrl("/api/geometry/update"), {
     method: "POST",
     headers: { "Content-Type": "application/json" },
     body: JSON.stringify({ frame_position: state.currentFramePos, clear: true }),
@@ -1419,7 +1429,7 @@ function deleteSelected() {
   if (!ids.length) return;
   pushUndoSnapshot();
   Promise.all(ids.map(localId =>
-    fetch("/api/detection/delete", {
+    fetch(apiUrl("/api/detection/delete"), {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({ frame_position: state.currentFramePos, local_id: localId }),
@@ -1445,7 +1455,7 @@ function deleteById(localId) {
 
 function syncDetectionUpdate(det) {
   markFrameModified();
-  fetch("/api/detection/update", {
+  fetch(apiUrl("/api/detection/update"), {
     method: "POST",
     headers: { "Content-Type": "application/json" },
     body: JSON.stringify({
@@ -1472,7 +1482,7 @@ function syncGeometryUpdate(extraUpdates) {
     if (dispLine) body.line_xyxy = dispLine;
   }
 
-  fetch("/api/geometry/update", {
+  fetch(apiUrl("/api/geometry/update"), {
     method: "POST",
     headers: { "Content-Type": "application/json" },
     body: JSON.stringify(body),
@@ -1533,7 +1543,7 @@ function updateHistoryButtons() {
 async function applySnapshot(snapshot) {
   state.historyApplying = true;
   try {
-    const res = await fetch("/api/frame/restore", {
+    const res = await fetch(apiUrl("/api/frame/restore"), {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({
@@ -1571,7 +1581,7 @@ async function applySnapshot(snapshot) {
 async function applyBulkRestore(snapshots) {
   state.historyApplying = true;
   try {
-    const res = await fetch("/api/frame/bulk_restore", {
+    const res = await fetch(apiUrl("/api/frame/bulk_restore"), {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({
@@ -1653,7 +1663,7 @@ async function redo() {
     const entry = state.globalHistory.redo.pop();
     let data;
     try {
-      const res = await fetch("/api/detection/bulk_delete", {
+      const res = await fetch(apiUrl("/api/detection/bulk_delete"), {
         method: "POST",
         headers: { "Content-Type": "application/json" },
         body: JSON.stringify({
@@ -1710,7 +1720,7 @@ async function saveCurrentFrame() {
   const statusEl = document.getElementById("save-status");
   statusEl.textContent = "Saving\u2026";
   try {
-    const res = await fetch("/api/save_frame", {
+    const res = await fetch(apiUrl("/api/save_frame"), {
       method: "POST",
       headers: { "Content-Type": "application/json" },
       body: JSON.stringify({ frame_position: state.currentFramePos }),
@@ -1721,7 +1731,7 @@ async function saveCurrentFrame() {
     if (data.ok) {
       toast("Frame saved", "success");
       if (state.logPath) {
-        fetch("/api/log_frame_saved", {
+        fetch(apiUrl("/api/log_frame_saved"), {
           method: "POST",
           headers: { "Content-Type": "application/json" },
           body: JSON.stringify({ frame_position: state.currentFramePos }),
@@ -1741,7 +1751,7 @@ async function saveAllFrames() {
   const statusEl = document.getElementById("save-status");
   statusEl.textContent = "Saving all frames\u2026";
   try {
-    const res = await fetch("/api/save_all", { method: "POST" });
+    const res = await fetch(apiUrl("/api/save_all"), { method: "POST" });
     const data = await res.json();
     if (data.ok) {
       statusEl.textContent = `\u2713 All saved \u2192 ${data.output_dir}`;
@@ -1750,7 +1760,7 @@ async function saveAllFrames() {
         const positionsToLog = state.frameIndices.filter(pos => pos <= state.lastModifiedFramePos);
         for (const pos of positionsToLog) {
           if (!state.savedFramePositions.includes(pos)) {
-            fetch("/api/log_frame_saved", {
+            fetch(apiUrl("/api/log_frame_saved"), {
               method: "POST",
               headers: { "Content-Type": "application/json" },
               body: JSON.stringify({ frame_position: pos }),

```

## Callers and Dependents Affected
Annotation editor client-side engine.

## Configuration and Environment
`window.EDITOR_BASE set by index.html`

## Tests Covering This File
editor/tests/test_hosting.py, browser manual verification

## Port Notes for Nagarscan-ai
All API calls now route through the configured prefix.
