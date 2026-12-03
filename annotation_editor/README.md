# Annotation Editor
**High-performance local Flask annotation editor for Struct2 frame datasets.**

---

## Project Structure

```
annotation_editor/
├── app.py                      ← Flask backend + rendering logic
├── requirements.txt
├── parser/
│   ├── __init__.py
│   ├── annotation_parser.py    ← Struct2 CRUD + flat internal model
│   └── sharding.py             ← shard/assemble per-frame cache I/O
├── tests/
│   ├── test_sharding.py
│   └── test_annotation_parser.py
├── templates/
│   └── index.html
└── static/
    ├── css/style.css
    └── js/editor.js
```

Output structure (auto-created on save):
```
output/
└── <uploaded_json_name>/
    ├── annotation frames/
    │   ├── frame_000000.jpg
    │   └── ...
    └── <uploaded_json_name>.json
```

Internal scratch space (not a deliverable):
```
output/<uploaded_json_name>/.cache/
├── meta.json
└── frames/
    ├── frame_000000.json
    └── ...
```

The `.cache/` directory holds the sharded flat working model. It is rebuilt on every load and can be deleted safely; export reassembles the canonical Struct2 JSON from these files.

---

## JSON Schema (Struct2)

The editor works exclusively with the grouped Struct2 format:

```
{
  "folder": "<dataset_folder_name>",
  "num_frames": 133,
  "metadata": {
    "class_configuration": {
      "building": 0.56,
      "road": 0.5,
      "pothole": 0.65,
      ...
    }
  },
  "frames": [
    {
      "frame": "frame_000000.jpg",
      "class_count": { "building": 3, "tree": 5, "road": 1 },
      "detections": {
        "surrounding": [
          {
            "label": "building",
            "count": 3,
            "instances": [
              { "id": 1, "score": 0.77, "box_xyxy": [1472, 408, 1632, 536] },
              ...
            ]
          }
        ],
        "road": {
          "objects": [
            {
              "label": "pothole",
              "count": 1,
              "instances": [{ "id": 1, "score": 0.8, "box_xyxy": [...] }]
            }
          ],
          "surface": [
            { "label": "road", "score": 0.98, "box_xyxy": [...] },
            { "label": "unpaved_road", "score": 0.89, "box_xyxy": [...] }
          ],
          "geometry": {
            "line_xyxy": [289, 579, 851, 579],
            "width_m": 4.0,
            "encroachment": false
          }
        }
      }
    }
  ]
}
```

**Editable fields:**
- Bounding boxes: `box_xyxy`, `label`, `score` (via surrounding / road.objects / road.surface groups)
- Road geometry: `line_xyxy`, `width_m`, `encroachment` (one object per frame)

`id` and `count` in grouped sections are derived at export time from list position — never stored or hand-edited.

Legacy Struct1 files must be converted offline before loading (see `convert_struct1_to_struct2.py`).

---

## Installation

```bash
cd annotation_editor

# Create and use a local virtual environment
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Or use the helper script (creates `.venv` automatically on first run):

```bash
chmod +x run.sh
./run.sh
```

Environment variables for `run.sh` (optional):

```bash
FRAMES=/path/to/frames JSON=/path/to/annotations.json OUTPUT=/path/to/output ./run.sh
```

---

## Running

Activate the venv first:

```bash
source .venv/bin/activate
```

### Option A – CLI args (fastest)
```bash
python app.py \
  --frames /path/to/raw_frames \
  --json   /path/to/VID_20260806_124118_00_003_segment_1.json \
  --output /path/to/output
```

### Option B – Browser setup
```bash
python app.py
```
Open `http://localhost:5000` and fill in the paths in the setup dialog.

---

## Tests

```bash
source .venv/bin/activate
pytest
```

---

## Keyboard Shortcuts

| Key | Action |
|-----|--------|
| `←` / `A` | Previous frame |
| `→` / `D` | Next frame |
| `S` | Select tool |
| `N` | Draw tool |
| `G` | Road geometry line tool |
| `Delete` / `Backspace` | Delete selected annotation |
| `Ctrl+S` | Save current frame |
| `Escape` | Deselect |

---

## Features

- **Canvas-based rendering** – boxes drawn client-side, zero page reloads
- **Select + Move + Resize** – drag any handle on a selected box
- **Draw new boxes** – switch to Draw tool, drag to create, pick class from `metadata.class_configuration`
- **Delete** – click × in list or press Delete key
- **Class change** – dropdown in info bar (implemented as add+delete across label groups)
- **Road geometry tool** – single line per frame with normal/encroachment toggle and editable width
- **Frame jump** – type any frame position to jump directly
- **Image cache** – last 64 frames cached server-side for fast back/forward
- **Sharded I/O** – single-frame edits touch only one cache file; full JSON assembled on Save All / Export
- **Save frame** – renders annotated JPEG to output
- **Save all** – saves all frames + exports Struct2 JSON
- **Task log / resume** – checkpoint via log file and JSON diff

---

## Adding New Class Colors

Edit `CLASS_COLORS` dict in `app.py`:
```python
CLASS_COLORS = {
    "my_new_class": (255, 100, 50),   # R, G, B
    ...
}
```
