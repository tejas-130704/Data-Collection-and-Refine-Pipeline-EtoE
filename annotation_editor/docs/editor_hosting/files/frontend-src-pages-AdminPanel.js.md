# File Documentation: `frontend/src/pages/AdminPanel.js`

## Status
**MODIFIED**

## Why This File Changed
Adds 'Annotation Editor' navigation link button visible to authenticated admins in the header.

## Summary of Changes
- Imports Edit2 icon from lucide-react.
- Renders an 'Annotation Editor' Button linking to REACT_APP_EDITOR_URL in a new tab.
- Falls back to ${REACT_APP_BACKEND_URL}/editor/.

## Symbols Table
JSX Component update

## Exact Diff
```diff
diff --git a/frontend/src/pages/AdminPanel.js b/frontend/src/pages/AdminPanel.js
index 6cc28fd..ebe10b3 100644
--- a/frontend/src/pages/AdminPanel.js
+++ b/frontend/src/pages/AdminPanel.js
@@ -471,6 +471,22 @@ const AdminPanel = () => {
           </div>
 
           <div className="flex items-center gap-3">
+            <Button
+              variant="outline"
+              size="sm"
+              asChild
+              className="border-slate-200 text-slate-700 hover:bg-slate-50 inline-flex items-center gap-1.5"
+            >
+              <a
+                href={process.env.REACT_APP_EDITOR_URL || `${process.env.REACT_APP_BACKEND_URL || ''}/editor/`}
+                target="_blank"
+                rel="noopener noreferrer"
+                data-testid="annotation-editor-link"
+              >
+                <Edit2 className="w-3.5 h-3.5" />
+                Annotation Editor
+              </a>
+            </Button>
             <span className="text-sm text-slate-600 truncate max-w-[200px] sm:max-w-xs">{admin.email}</span>
             <Button
               variant="outline"

```

## Callers and Dependents Affected
Admin dashboard UI

## Configuration and Environment
`REACT_APP_EDITOR_URL, REACT_APP_BACKEND_URL`

## Tests Covering This File
React syntax check, browser inspection

## Port Notes for Nagarscan-ai
Positioned cleanly in admin header next to user email and logout button.
