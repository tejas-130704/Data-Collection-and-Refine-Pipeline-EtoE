"""Registry: the only place that knows the pipeline order.
Each stage module has default_input(cfg) and run(cfg, input_path)."""
from . import convert, gps, gps_clean, detect, webp, annotate

STAGES = {
    "convert": convert,       # 0. .insv  -> .mp4
    "gps": gps,               # 1. videos -> GPS tracks
    "gps_clean": gps_clean,   # 2. GPS tracks + videos -> filtered tracks + raw frames
    "detect": detect,         # 3. raw frames -> annotated frames + json
    "webp": webp,             # 4. frames -> lossless webp in place
    "annotate": annotate,     # 5. json + frames -> corrected json + frames (Clean_processed/)
}
