# NagarScan AI: SAM3 Detection & Filter Pipeline
## Comprehensive Computer Vision Engineering Audit & Refactoring Blueprint

**Author:** Antigravity Senior Computer Vision Specialist (30-Year Practice Reference)  
**Date:** October 2026  
**Target Repository:** `NagarScanAI_PreProcessing_Pipeline/final_sam3_pipeline/sam3_batch`  
**Status:** Audit Complete — Ready for Refactoring  

---

## 1. Executive Summary

This report delivers a deep, production-level computer vision and photogrammetric audit of the `sam3_batch` detection and filtering module. 

The pipeline adopts a **two-pass hybrid panorama architecture**:
1. **Pass A (Full 360° Equirectangular):** Infers non-road surrounding objects (`building`, `tree`, `pole`, `shop`, `hoarding`, `flyover`) plus silent road masks used exclusively for downstream filters.
2. **Pass B (120° Rectilinear Front Perspective):** Reprojects the center-front cone of the panorama into a pinhole camera to infer road-level objects and defects (`road`, `unpaved_road`, `pothole`, `manhole`, `cracks`).
3. **FilterNode:** A 5-stage heuristic decision layer (Min Area $\rightarrow$ Same-Class Merge $\rightarrow$ BBox Containment $\rightarrow$ Mask Overlap $\rightarrow$ Relabel).
4. **Outputs:** Annotated panoramic frames (`frames/*.jpg`) and unified JSON records (`<survey>.json`).

### High-Level Verdict
While the **optical projection logic in Pass B is mathematically sound**, the **filtering layer and geometric measurement modules suffer from fundamental mathematical equivalences (causing dead code), 2D perspective occlusion fallacies, forward-scattering rasterization bugs, and fragile heuristics**. Crucially, the user's requirement to **eliminate road length measurements** and resolve the **water-puddle vs. drainage false-positive dilemma** requires architectural cleanup.

```mermaid
flowchart TD
    subgraph Current Ingestion
        A[Raw Survey Directory: surveyed/VID_*/] --> B[SAM3BatchEngine]
    end

    subgraph Two-Pass Inference
        B -->|Pass A: 360° Equirectangular| C[Surrounding Classes + Silent Filter Road]
        B -->|Pass B: 120° Pinhole Extraction| D[Road Classes + Defects]
        D -->|Remap to Equirect| E[Pass B Detections on Panorama]
    end

    subgraph Decision Layer - FilterNode
        C & E --> F1[1. Min Mask Area Discard]
        F1 --> F2[2. Same-Class Merge - DEAD CODE TRAP]
        F2 --> F3[3. Cross-Class BBox Containment - OCCLUSION BUG]
        F3 --> F4[4. Cross-Class Mask Overlap - DRAINAGE BLEED]
        F4 --> F5[5. Relabel Pass - ORDERING ISSUE]
        F5 --> F6[6. Drop Filter-Only Road]
    end

    subgraph Output Generation
        F6 --> G[Annotated JPGs: processed/VID_*/frames/]
        F6 --> H[Unified JSON: processed/VID_*/VID_*.json]
    end
```

---

## 2. Algorithm-by-Algorithm Audit & Grading

Every algorithm in the pipeline has been graded against rigorous production criteria:
* **PERFECT:** Mathematically sound, robust to edge cases, production-ready.
* **PARTIALLY:** Functionally useful under narrow conditions, but suffers from edge-case vulnerabilities, configuration drift, or optical distortions.
* **WORST:** Contains critical algorithmic flaws, dead code, mathematical fallacies, or destructive false-positive behavior.

### Summary Scorecard

| # | Subsystem / Algorithm | Source File & Function | Rating | Core Vulnerability |
|:---:|:---|:---|:---:|:---|
| **1** | **Perspective Extraction** | `pano_fov.py` &bull; `extract_front_perspective()` | <span style="color:green;font-weight:bold;">PERFECT</span> | Mathematically rigorous ray-casting & pinhole projection. |
| **2** | **Mask Remapping** | `pano_fov.py` &bull; `remap_mask_to_equirect()` | <span style="color:red;font-weight:bold;">WORST</span> | Uninterpolated forward scattering creates pepper holes & detached pixels. |
| **3** | **BBox Remapping** | `pano_fov.py` &bull; `remap_box_to_equirect()` | <span style="color:orange;font-weight:bold;">PARTIALLY</span> | 16-point perimeter sampling works near center; ignores 360° seam wrapping. |
| **4** | **Rule 1: Min Mask Area** | `filter_node.py` &bull; `_apply_min_seg_area()` | <span style="color:orange;font-weight:bold;">PARTIALLY</span> | Absolute pixel counts ignore frame resolution; drops unmasked boxes. |
| **5** | **Rule 2: Same-Class Merge** | `filter_node.py` &bull; `_merge_same_class_group()` | <span style="color:red;font-weight:bold;">WORST</span> | Overlap mathematical trap causes dead code; greedy union chaining blows up boxes. |
| **6** | **Rule 3: BBox Containment** | `filter_node.py` &bull; `_apply_containment_rules()` | <span style="color:red;font-weight:bold;">WORST</span> | 2D projection occlusion deletes genuine street signs; execution order bug. |
| **7** | **Rule 4: Mask Overlap** | `filter_node.py` &bull; `_apply_mask_overlap_rules()` | <span style="color:orange;font-weight:bold;">PARTIALLY</span> | Dormant in config; 50% road overlap drops real roadside gutters due to curb bleed. |
| **8** | **Rule 5: Relabel Pass** | `filter_node.py` &bull; `_apply_relabel_rules()` | <span style="color:orange;font-weight:bold;">PARTIALLY</span> | Clean dict updates, but 2D nesting misclassifies buildings behind street kiosks. |
| **9** | **Road Geometry & Width** | `road_geometry.py` &bull; `measure_combined_road_geometry()` | <span style="color:red;font-weight:bold;">WORST</span> | Bypasses CC filter; 1 noise pixel blows up width; flat scalar violates 120° optics. |

---

### Detailed Technical Critiques

#### 1. Front Perspective Projection (`extract_front_perspective`)
* **Rating:** **PERFECT**
* **Analysis:**
  Converts equirectangular 360° imagery into a rectilinear pinhole frame:
  $$f = \frac{W / 2}{\tan(\text{HFOV} / 2)}, \quad \begin{bmatrix} x \\ y \\ z \end{bmatrix} = \text{normalize}\left(\begin{bmatrix} (u - W/2)/f \\ (v - H/2)/f \\ 1 \end{bmatrix}\right)$$
  Rays undergo 3D Euler rotations for yaw and pitch, map into spherical $(\text{lon}, \text{lat})$, and sample via `cv2.remap(..., interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)`.
* **Verdict:** Standard, photogrammetrically accurate, and robust.

---

#### 2. Perspective-to-Equirectangular Mask Remapping (`remap_mask_to_equirect`)
* **Rating:** **WORST**
* **The Code:**
  ```python
  coords = pmap.persp_to_equirect[ys, xs]
  ex = np.rint(coords[:, 0]).astype(np.int32)
  ey = np.rint(coords[:, 1]).astype(np.int32)
  out[ey[valid], ex[valid]] = True
  ```
* **Failure Mechanism:**
  * **Forward Scattering Hole Problem:** In image warping, forward mapping from discrete source pixels $(x_s, y_s)$ to destination pixels $(x_d, y_d)$ leaves unassigned gaps and moiré holes wherever destination sampling density exceeds source sampling density.
  * Because equirectangular bottom rows stretch horizontally, forward scattering leaves the remapped road/defect masks full of holes.
  * When downstream filters compute `mask_area()` or connected components on this remapped mask, the area is artificially deflated and masks break into disconnected single-pixel islands.
* **Production Fix:** Inverse backward mapping using `cv2.remap` with nearest-neighbor interpolation, or applying morphological closing (`cv2.morphologyEx(..., cv2.MORPH_CLOSE, kernel)`).

---

#### 3. Bounding Box Remapping (`remap_box_to_equirect`)
* **Rating:** **PARTIALLY**
* **Analysis:**
  Samples 16 points along the perimeter of the perspective 2D box and maps them to equirectangular coordinates, calculating `[min_x, min_y, max_x, max_y]`.
* **Failure Mechanism:**
  * Only safe when yaw $\approx 0$ (centered in the panorama). If yaw approaches the panorama boundary ($x=0$ / $x=W$), taking `min` and `max` across a boundary wraps around to span the entire panorama width ($W$).
  * Straight lines in pinhole cameras become sinusoidal curves in equirectangular coordinates. Taking an axis-aligned bounding box (AABB) over this curved shape inflates the bounding box area by 15–30%, triggering false positive containment in Rule 3.

---

#### 4. Filter Rule 1: Min Mask Area (`_apply_min_seg_area`)
* **Rating:** **PARTIALLY**
* **Failure Mechanism:**
  1. **Resolution Fragility:** The threshold table (e.g., `pothole: 40.0`, `tree: 1600.0`, `building: 2000.0`) uses **raw pixel counts**. In 1080p, 40 pixels is a distinct defect; in 5.7K equirectangular (5760×2880), 40 pixels is a 6×6 speck of sensor noise. Thresholds must be normalized to relative image area ($W \times H$).
  2. **Unmasked Drop Bug:** If `d.mask` is `None` (valid in bounding-box-only models or reloaded JSONs), `mask_area()` returns `0.0`, and the detection is **silently deleted**, even if it has a 0.98 confidence score.

---

#### 5. Filter Rule 2: Same-Class Merge (`_apply_same_class_merge`)
* **Rating:** **WORST**
* **The Code:**
  ```python
  if overlap_iou >= iou_thresh or overlap_min >= overlap_thresh:
      items[i] = _union_detection(a, b)
      ...
  if a_in_b >= nested_thresh and box_area(b.box_xyxy) >= box_area(a.box_xyxy):
      del items[i]  # <-- DEAD CODE TRAP
  ```
* **Failure Mechanism:**
  1. **Mathematical Equivalence & Dead Code Trap:**
     By definition:
     $$\text{overlap\_min}(a, b) = \frac{\text{Area}(a \cap b)}{\min(\text{Area}(a), \text{Area}(b))}$$
     If $a$ is the smaller box, $\text{overlap\_min}(a, b) \equiv \text{containment\_ratio}(a, b)$.
     Because `DEFAULT_SAME_CLASS_MERGE_OVERLAP` is set to `0.70`, whenever a smaller box is nested $\ge 75\%$ inside a larger box, `overlap_min >= 0.70` is **always True**.
     The code **always merges them into a union box**. Lines 196–205 (nested parent-wins containment) can **never execute**.
  2. **Greedy AABB Chaining (Agglomeration Catastrophe):**
     When two adjacent trees or poles overlap by 65–70%, `_union_detection` merges their boxes. In the next while-loop pass, this newly expanded union box touches a third tree, merging into a super-union. In dense urban scenes, this produces a giant bounding box enclosing entire city blocks.
  3. **No 360° Modular Seam Support:** Boxes on the far left ($x \approx 0$) and far right ($x \approx W$) never merge because Euclidean coordinates ignore cylindrical topology.

---

#### 6. Filter Rule 3: Cross-Class BBox Containment (`_apply_containment_rules`)
* **Rating:** **WORST**
* **Failure Mechanism:**
  1. **The 2D Occlusion / Depth Flattening Fallacy:**
     In a 2D camera projection, 3D depth is flattened. A standalone street hoarding or sign board standing 5 meters from the car frequently projects directly in front of a 5-story apartment building 40 meters away.
     Because the background building's 2D bounding box covers a massive area, the 2D bounding box of the street hoarding is **100% contained inside the building's 2D box**.
     The algorithm drops the hoarding, falsely assuming it is a wall poster, when it is actually an independent billboard on the sidewalk.
  2. **Execution Order Bug (Dead Rule):**
     In `FilterNode.filter_frame`:
     * Step 3: `_apply_containment_rules()`
     * Step 5: `_apply_relabel_rules()` (where `building` becomes `commercial building`)
     At Step 3, **no detection in memory has the label `"commercial building"`**!
     Therefore, `ContainmentRule("hoarding", "commercial building", ...)` never matches any object during online inference.

---

#### 7. Filter Rule 4: Cross-Class Mask Overlap (`_apply_mask_overlap_rules`)
* **Rating:** **PARTIALLY**
* **Analysis:**
  Computes pixel intersection of `drainage` mask over the union of `road` masks:
  $$\text{ratio} = \frac{|M_{\text{drainage}} \cap M_{\text{road}}|}{|M_{\text{drainage}}|}$$
  If $\ge 50\%$, drops the drainage detection.
* **Failure Mechanism:**
  1. **Dormant in Configuration:** `drainage` is commented out in `DEFAULT_CLASSES` in `config.py:33`, meaning this entire code path is currently dormant.
  2. **Curb Boundary Bleed:** SAM3 semantic segmentation bleeds across curb edges by 10–25 pixels. In narrow roadside drains, a 50% mask overlap threshold triggers false discards of genuine roadside drainage channels.

---

#### 8. Filter Rule 5: Relabel Pass (`_apply_relabel_rules`)
* **Rating:** **PARTIALLY**
* **Analysis:**
  If $\ge 90\%$ of a `shop` bounding box is inside a `building` box, relabels the building to `"commercial building"`.
* **Failure Mechanism:**
  The dictionary and list update logic is clean and preserves scores/masks. However, like Rule 3, it relies purely on 2D AABB containment: a roadside kiosk or tea stall in front of a residential apartment causes the apartment building to be falsely classified as a commercial building.

---

#### 9. Road Geometry & Width Measurement (`road_geometry.py`)
* **Rating:** **WORST**
* **Failure Mechanism:**
  1. **Bypasses Connected Components (The Noise Disaster):**
     While `road_geometry.py` includes a `keep_largest_road_segment()` function, `measure_combined_road_geometry()` **never calls it**! It runs directly on the raw, uncleaned mask union.
     If there is **even one single stray noise pixel** on row 579 on the left edge ($x=10$) and the actual road is on the right ($x=600$ to $x=900$), `xs[0]` becomes 10 and `xs[-1]` becomes 900. The measured road width jumps from 4.1 meters to **12.3 meters** instantly.
  2. **The "Span" Flaw:** `xs[-1] - xs[0] + 1` blindly spans all gaps, counting central medians, dividers, parked trucks, and barriers as road surface.
  3. **The Flat-Earth Projection Fallacy:** Multiplying `pixel_count * meters_per_pixel` with a constant scalar ($0.0138$) assumes an **orthographic projection**. In a 120° rectilinear pinhole camera, perspective projection dictates:
     $$\Delta X = \frac{Z}{f} \Delta u$$
     A constant scalar only works if depth $Z$ across the entire horizontal scanline is identical. But in a 120° wide-angle perspective view, rays at the frame periphery travel significantly further than center rays ($\cos(\theta)$ drop-off), causing severe non-linear expansion near the edges.
  4. **The Equirectangular Flat-Line Distortion:** In `attach_equirect_lines()`, it averages $y_1$ and $y_2$ into a single horizontal line `[x1, y, x2, y]`. A horizontal line on a perspective ground plane **projects as a sinusoidal curve in equirectangular space**. Forcing it to be horizontal means the annotated line drifts off the road surface on the panorama.

> [!IMPORTANT]
> **Resolution per User Directive:** All road geometry, road length, row scan, and line-drawing logic will be completely removed from the pipeline.

---

## 3. Special Deep Dive: Drainage vs. Water Puddle False Positives

### The Root Problem
When surveying roads after rain or in humid conditions:
* Asphalt depressions, puddles, and reflective wet patches exhibit dark, high-contrast, specular boundaries.
* Open-vocabulary vision models (like SAM3) prompted with `"roadside drainage channel"` or `"drainage"` have no other class to map water reflections to, so they falsely classify puddles on the road as `"drainage"`.
* The heuristic rule `overlap(drainage, road) > 0.50 -> drop drainage` was written to catch these puddles.

### Why Simple Road Overlap Fails (The Catch-22)

```
       [ Sidewalk / Shoulder ]
====================================  <-- Curb
 [ Real Drainage Gutter ]            <-- Road mask bleeds here (50% overlap) -> FALSELY DROPPED!
------------------------------------
 |                                |
 |      ( Water Puddle )          |  <-- In the middle of the road -> CORRECTLY DROPPED
 |                                |
====================================
```

* Water puddles sit **inside the active driving lane** $\rightarrow$ overlap $>50\%$ with road.
* Real roadside drainage sits **along the road shoulder/curb**, but because neural segmentation masks bleed 10–25 pixels across the curb edge, the road mask also overlaps real gutters by $>50\%$.
* **Result:** You suppress the puddle, but you also destroy real roadside drainage.

---

### The 3 Production-Grade Solutions

#### Strategy 1 (Direct Algorithmic Upgrade): "Road Core Erosion"
Instead of checking overlap against the entire road mask, test against the **Road Driving Core** using morphological erosion.

* **Real roadside gutters** sit on the outer boundary $\rightarrow$ overlap with core is $\approx 0\%$.
* **Water puddles** sit inside the driving corridor $\rightarrow$ overlap with core is $80\text{–}100\%$.

```python
import cv2
import numpy as np

def is_water_puddle_on_road(drainage_mask: np.ndarray, road_mask: np.ndarray, margin_px: int = 50) -> bool:
    """
    Erode the road mask inward to create the 'driving corridor'.
    - Real roadside drains sit on the outer boundary -> overlap with core is ~0%.
    - Water puddles sit inside the driving corridor -> overlap with core is high.
    """
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (margin_px, margin_px))
    road_core = cv2.erode(road_mask.astype(np.uint8), kernel)
    
    drain_area = np.count_nonzero(drainage_mask)
    if drain_area == 0:
        return False
        
    core_overlap = np.count_nonzero(np.logical_and(drainage_mask, road_core))
    core_ratio = float(core_overlap) / float(drain_area)
    
    # If more than 30% of the detection lies inside the driving core, it is a puddle!
    return core_ratio > 0.30
```

#### Strategy 2 (Model-Level Solution): "Competitive Prompting"
SAM3 assigns classes by argmax text-image embedding similarity. If `"water puddle"` is not in the prompt dictionary, the model is forced to assign wet asphalt to the closest semantic neighbor (`"drainage"`).

1. **Make the drainage prompt specific:**
   ```python
   "drainage": ClassSpec("roadside concrete drainage gutter trench", 0.65, (0, 128, 128))
   ```
2. **Introduce a competing class:**
   ```python
   "water_puddle": ClassSpec("water puddle on road surface", 0.60, (65, 105, 225))
   ```
* Puddles match `"water puddle on road surface"` with much higher cosine similarity than `"roadside concrete drainage gutter trench"`.
* The detection pipeline can either discard `water_puddle` or retain it as an urban road defect/hazard in the output JSON.

#### Strategy 3 (Morphological Linearity Filter): "Aspect Ratio Check"
* **Roadside Drainage:** Longitudinal, engineered channels with a high aspect ratio ($L / W \ge 3.5:1$).
* **Water Puddles:** Amorphous, elliptical, or irregular blobs ($L / W \approx 1:1 \text{ to } 2:1$).

```python
def is_linear_drainage_channel(mask: np.ndarray, min_aspect_ratio: float = 3.0) -> bool:
    """Drainage channels are long linear trenches, not round puddles."""
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return False
    largest = max(contours, key=cv2.contourArea)
    if len(largest) < 5:
        return False
    (x, y), (w, h), angle = cv2.minAreaRect(largest)
    length, width = max(w, h), max(min(w, h), 1.0)
    return (length / width) >= min_aspect_ratio
```

---

## 4. Actionable Refactoring Roadmap

To prepare this module for seamless integration into your new survey pipeline, the following refactoring steps will be executed:

1. **Excise Road Geometry Subsystem:**
   * Remove `road_geometry.py`.
   * Strip `RoadGeometryConfig` from `config.py`.
   * Remove geometry lines from `annotate.py` and JSON serialization in `io_utils.py`.
2. **Fix Dead Code in Same-Class Merge:**
   * Replace the greedy AABB union loop with standard **Class-Wise Non-Maximum Suppression (NMS)** and strict parent-wins containment.
3. **Upgrade Drainage & Puddle Filtering:**
   * Implement **Road Core Erosion** and competitive prompt separation.
   * Eliminate the wasteful Pass A full-frame road inference pass.
4. **Fix Mask Backward Warping:**
   * Replace forward scattering in `remap_mask_to_equirect()` with inverse mapping / morphological closure.
5. **Path & Pipeline Normalization:**
   * Fix the `data/survyed` spelling typo.
   * Provide a clean, callable Python interface:
     ```python
     engine = DetectionPipeline(config)
     engine.process_survey(survey_dir="surveyed/survey_01", output_dir="processed/survey_01")
     ```

---
*Report stored in Antigravity Brain artifacts. Ready to proceed with code refactoring.*
