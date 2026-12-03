# Survey Data Collection & Refinement Pipeline

## Pipeline Phases Overview

### 0. Data Conversion
- **Stage**: `convert`
- **Use**: Video `.insv` Files (`data/insv/`)
- **Fetch**: Video `.mp4` files (`data/videos/survey<N>/`), moved inputs to `data/done_insv/survey<N>/`

### 1. Data Gathering
- **Stage**: `gps`
- **Use**: Video List (`data/videos/survey<N>/`)
- **Fetch**: Corresponding GPS track files (`data/gps_tracks/survey<N>/`)

### 2. Data Cleaning (GPS Track Outliers & Frame Mapping)
- **Stage**: `gps_clean`
- **Use**: GPS Track files, Videos
- **Fetch**: Filtered GPS Track Files (`data/cleaned_json/survey<N>/`) and Corresponding Video raw frames folder (`data/surveyed/survey<N>/<segment>/`)

### 3. Detection Pipeline (SAM3 / DART on TensorRT)
- **Stage**: `detect`
- **Use**: Raw frames folder (`data/surveyed/survey<N>/<segment>/`)
- **Fetch**: Annotated Frames and JSON data (`data/processed/survey<N>/<segment>/frames/` and `<segment>.json`)

### 4. WebP Conversion
- **Stage**: `webp`
- **Use**: Frames folders (`data/surveyed/` and `data/processed/`)
- **Fetch**: JPEG / PNG images converted in-place to lossless WebP images without losing data.
- **Backup Flow**: Raw surveyed frames are safely staged in `data/surveyed/old/survey<N>/<segment>/` during conversion, verified, and cleaned upon success.

### 5. Data Annotation Re-correcting (Annotation Editor Web UI)
- **Stage**: `annotate`
- **Use**: Detection JSON and frames from `processed/` and `surveyed/`
- **Fetch**: Verified & edited clean annotations saved to `data/Clean_processed/survey<N>/<segment>/` (`frames/` and `<segment>.json`, with session workspace logs in `data/Clean_processed/.workspace/`)

---

## File Structure

```
project/
├── .env
├── run.py                    <- single entry point (CLI & UI runner)
├── pipeline/
│   ├── core/                 <- shared tools: config, storage, survey, runner
│   │   ├── config.py
│   │   ├── storage.py
│   │   ├── survey.py
│   │   ├── runner.py
│   │   └── log.py
│   ├── modules/              <- core algorithmic modules
│   │   ├── conversion/
│   │   ├── gps_fetch/
│   │   ├── gps_clean/
│   │   └── detection/
│   └── stages/               <- thin runners, pipeline order registry
│       ├── __init__.py       <- registry: 0. convert, 1. gps, 2. gps_clean, 3. detect, 4. webp, 5. annotate
│       ├── convert.py        <- 0. .insv -> .mp4
│       ├── gps.py            <- 1. fetch GPS tracks
│       ├── gps_clean.py      <- 2. outlier cleaning + raw frames
│       ├── detect.py         <- 3. SAM3 detection
│       ├── webp.py           <- 4. lossless webp conversion
│       └── annotate.py       <- 5. annotation re-correction (points to annotation_editor)
├── annotation_editor/        <- Interactive annotation re-correction Web UI
│   ├── app.py
│   └── ...
├── pipeline_ui/              <- Pipeline management & monitoring Web UI
│   ├── app.py
│   └── ...
├── insta360SDK/testSDKDemo   <- Vendor SDK for .insv conversion
└── data/                     <- Canonical data layout
    ├── insv/                 <- Shared inbox for raw 360 camera files
    ├── done_insv/survey<N>/  <- Converted raw insv archive
    ├── videos/survey<N>/     <- Extracted MP4 videos
    ├── gps_tracks/survey<N>/ <- Raw GPS track JSONs from API
    ├── cleaned_json/survey<N>/<- Cleaned, outlier-filtered GPS JSONs
    ├── surveyed/survey<N>/<segment>/   <- Extracted raw frames
    ├── processed/survey<N>/<segment>/  <- Detection frames & segment JSON
    ├── Clean_processed/survey<N>/<segment>/ <- Human-verified annotations (frames/ + segment JSON)
    ├── ignored/              <- Separated failed files (insv/ and noGPS/)
    └── .trash/               <- Safe soft-deletion archive
```

---

## Setup
```bash
pip install -r requirements.txt
cp .env.example .env        # fill in the API key
# place the converter at insta360SDK/testSDKDemo and chmod +x it
```

## CLI Usage

### Running the Pipeline
Two modes (one is required):

| Mode | Meaning |
|---|---|
| `--all-nodes` | Run from `--start` (default: first stage) to the last stage |
| `--single-node STAGE` | Run only that specific stage (`convert`, `gps`, `gps_clean`, `detect`, `webp`, `annotate`) |

Optional in both modes: `--survey N` (run for specific survey without changing `.env`) and `--input PATH` (override input path).

```bash
python run.py --all-nodes                      # new survey (SURVEY_NO+1), every stage
python run.py --all-nodes --same-survey        # current survey, every stage
python run.py --all-nodes --start gps --survey 7                              # resume from gps
python run.py --all-nodes --start gps --survey 7 --input data/videos/survey7  # with explicit input
python run.py --single-node gps --survey 7     # only gps
python run.py --single-node detect --survey 7  # only detection
python -m pipeline.core.survey                 # bump SURVEY_NO only
```

## Detection (Stage 3: DART / SAM3 on TensorRT)
One-time setup (builds everything for this machine GPU):
```bash
HF_TOKEN=hf_xxx python setup_detection.py      # token only needed the first time
python setup_detection.py --check              # check readiness
```
Configured via `config/detection.toml`.
- Reads: `data/surveyed/survey<N>/<segment>/`
- Writes: `data/processed/survey<N>/<segment>/frames/` and `<segment>.json`

## Web Services

### Pipeline UI
Run the administrative pipeline dashboard on port 5055:
```bash
python3 -m pipeline_ui.app --base data --root . --port 5055
```

### Annotation Editor
Run the annotation editor on port 5000:
```bash
cd annotation_editor
./run.sh
```
Saved edits are exported directly to `data/Clean_processed/survey<N>/<segment>/`.
