# File Documentation: `editor/parser/annotation_parser.py`

## Status
**MODIFIED**

## Why This File Changed
Implements post-write verification for output JSON files on Cloud Storage FUSE mounts.

## Summary of Changes
- After json.dump(), immediately re-reads and parses the saved JSON.
- Logs verified frame count and file size.
- Raises IOError if the written file is missing or corrupted.

## Symbols Table
| `write_json(self, output_path: str) -> None` | Modified | Adds post-write re-read and parse verification |

## Exact Diff
```diff
diff --git a/editor/parser/annotation_parser.py b/editor/parser/annotation_parser.py
index 46960b6..4bd380b 100644
--- a/editor/parser/annotation_parser.py
+++ b/editor/parser/annotation_parser.py
@@ -590,6 +590,19 @@ class AnnotationParser:
         with open(out, "w", encoding="utf-8") as fh:
             json.dump(export, fh, indent=2, ensure_ascii=False)
 
+        # Post-write verification (re-read and parse)
+        try:
+            with open(out, "r", encoding="utf-8") as fh:
+                verified = json.load(fh)
+            num_frames = len(verified.get("frames", []))
+            size = out.stat().st_size
+            import logging
+            logging.getLogger(__name__).info(
+                f"[VERIFY] Verified output JSON at {out} ({size} bytes, {num_frames} frames)"
+            )
+        except Exception as exc:
+            raise IOError(f"Post-write verification failed for {out}: {exc}") from exc
+
     # ------------------------------------------------------------------
     # Frame image filename helpers
     # ------------------------------------------------------------------

```

## Callers and Dependents Affected
editor/app.py save_all_frames(), _do_autosave(), api_save_json().

## Configuration and Environment
`None`

## Tests Covering This File
editor/tests/test_hosting.py::test_post_write_verification

## Port Notes for Nagarscan-ai
Ensures data integrity on non-POSIX FUSE mounts.
