# File Documentation: `editor/static/css/style.css`

## Status
**MODIFIED**

## Why This File Changed
Adds styles for the persistent storage warning banner displayed when storage is not writable.

## Summary of Changes
- Appends .storage-banner class with fixed top positioning, bold warning styling, and z-index 10000.

## Symbols Table
`.storage-banner` CSS rule

## Exact Diff
```diff
diff --git a/editor/static/css/style.css b/editor/static/css/style.css
index 7cb5477..bef5f6a 100644
--- a/editor/static/css/style.css
+++ b/editor/static/css/style.css
@@ -837,3 +837,10 @@ select:focus { border-color: var(--accent); }
   white-space: nowrap; flex-shrink: 0;
 }
 .btn-back-surveys:hover { background: var(--accent); color: #fff; border-color: var(--accent); }
+
+/* -- Storage write warning banner ----------------------------------------- */
+.storage-banner {
+  position: fixed; top: 0; left: 0; right: 0; z-index: 9999;
+  background: #7d1010; color: #ffd0d0; font-size: 13px; font-weight: 600;
+  padding: 8px 16px; text-align: center; border-bottom: 2px solid #f85149;
+}

```

## Callers and Dependents Affected
editor/templates/index.html, editor/static/js/surveys.js

## Configuration and Environment
`None`

## Tests Covering This File
Inspected CSS rendering in browser.

## Port Notes for Nagarscan-ai
Appended at end of stylesheet.
