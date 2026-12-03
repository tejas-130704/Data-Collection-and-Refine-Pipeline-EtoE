"""Production-Grade Bounding-Box Filter & Decision Engine.
=========================================================

Senior Computer Vision Architecture (30-Year Practice Reference).

This module replaces the mask-dependent, computationally heavy, and mathematically
flawed legacy filter node with a high-throughput, pure 2D bounding-box geometric
pipeline.

Key Improvements Over Legacy FilterNode:
1. Pure BBox Processing: Zero mask requirement. Eliminates 16.5MB per-frame raster
   allocations, forward scattering warping artifacts, and silent unmasked drops.
2. Resolution-Invariant Geometry: Minimum areas normalized to frame area (W x H)
   with explicit minimum width/height sliver guards.
3. Class-Wise Non-Maximum Suppression (NMS): Eradicates the mathematical dead-code
   trap and eliminates greedy union chaining / agglomeration bloat.
4. 2D Depth-Aware Containment: Uses vertical ground-contact alignment (y2) and
   scale ratios to prevent foreground objects (e.g. hoardings) from being deleted
   by background buildings.
5. Tri-Factor Drainage vs Puddle Classifier:
   Separates true roadside drainage gutters from road water puddles using:
     a) BBox Intersection over Drainage Area (IoA).
     b) Lateral Road Corridor Placement (Outer Shoulder vs Central Driving Lane).
     c) Aspect Ratio / Elongation (Longitudinal channel vs isotropic puddle).
6. Execution Order Integrity: Relabeling and cross-class dependencies execute in
   strict topological sequence.
7. Road Geometry / Length Calculation: Completely excised.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Literal, Optional, Sequence, Set, Tuple

try:
    from .engine import Detection, FrameResult
except (ImportError, ValueError):
    # Standalone fallback for direct script execution or testing
    @dataclass
    class Detection:
        label: str
        score: float
        box_xyxy: List[float]
        mask: Optional[Any] = None
        for_filter_only: bool = False

    @dataclass
    class FrameResult:
        frame_name: str
        width: int
        height: int
        detections: List[Detection] = field(default_factory=list)
        surface_geometry: Dict[str, Any] = field(default_factory=dict)


ContainmentAction = Literal["discard_a", "discard_b"]


# =====================================================================
# Configuration Dataclasses
# =====================================================================

@dataclass(frozen=True)
class BBoxContainmentRule:
    """Discards a or b when containment(a in b) >= threshold under geometric constraints.
    
    Attributes:
        class_a: Inner / subject class (e.g., 'pothole', 'hoarding').
        class_b: Outer / container class (e.g., 'drainage', 'building').
        threshold: Overlap ratio Area(a ∩ b) / Area(a).
        action: 'discard_a' or 'discard_b'.
        max_area_ratio: a must be smaller than max_area_ratio * Area(b) to be considered
                        a contained sub-component (prevents depth occlusion drops).
        enforce_ground_contact: If True, checks that a does not project lower on the
                                ground plane than b (y2_a <= y2_b + delta).
        enabled: Toggle switch.
    """
    class_a: str
    class_b: str
    threshold: float
    action: ContainmentAction = "discard_a"
    max_area_ratio: float = 0.50
    enforce_ground_contact: bool = False
    enabled: bool = True


@dataclass(frozen=True)
class BBoxRelabelRule:
    """Relabels outer_class when inner_class is nested inside it."""
    inner_class: str
    outer_class: str
    threshold: float
    new_label: str
    enabled: bool = True


@dataclass
class DrainagePuddleRule:
    """Pure bounding-box classifier to separate roadside gutters from water puddles.
    
    A detection labeled 'drainage' that sits inside a 'road' bbox is classified:
      - If located in the central driving corridor and isotropic (low aspect ratio) -> Puddle.
      - If located along the lateral shoulders or highly elongated -> Gutter.
    """
    enabled: bool = True
    road_classes: Tuple[str, ...] = ("road", "unpaved_road")
    target_class: str = "drainage"
    # Central corridor: fraction of road width around the center considered active lanes
    # e.g., 0.70 means middle 70% is driving lane; outer 15% on each side are shoulders.
    driving_corridor_ratio: float = 0.70
    # Roadside drainage trenches are long linear trenches (aspect ratio >= min_linear_aspect_ratio)
    min_linear_aspect_ratio: float = 2.5
    # If overlap of drainage box with road box exceeds this, trigger corridor/aspect check
    road_overlap_trigger: float = 0.40
    # Action when identified as puddle: "discard" or "relabel_to_puddle"
    puddle_action: Literal["discard", "relabel_to_puddle"] = "discard"
    puddle_label: str = "water_puddle"


@dataclass
class BBoxFilterConfig:
    # Rule 1: Normalized minimum bounding box area (Area / (W * H)).
    # Resolution-independent: 1080p, 4K, 5.7K all scale identically.
    min_normalized_area_by_class: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_MIN_NORMALIZED_AREA)
    )
    # Absolute minimum side length (pixels) to filter out 1px or 2px slivers.
    min_box_dim_px: float = 4.0

    # Rule 2: Class-Wise Non-Maximum Suppression (IoU) & Parent Containment
    nms_iou_by_class: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_NMS_IOU)
    )
    # If a smaller box is nested inside a larger same-class box by >= this ratio,
    # the smaller duplicate is merged into the parent (box union).
    same_class_containment_threshold: float = 0.65
    same_class_merge_union: bool = True

    # Rule 3: Cross-Class BBox Containment Rules
    containment_rules: List[BBoxContainmentRule] = field(
        default_factory=lambda: list(DEFAULT_BBOX_CONTAINMENT_RULES)
    )

    # Rule 3b: Hoarding Horizon / Lower-Half Rejection Filter
    # Reject hoarding if >= 50% of its bbox lies in the lower half of the frame (y >= H/2)
    hoarding_lower_half_max_ratio: float = 0.50
    enable_hoarding_horizon_filter: bool = True

    # Rule 3c: High Shop Density Hoarding Suppression
    # If a frame contains >= max_shops_for_hoarding (default 5) shops,
    # reject all hoarding detections in that frame.
    max_shops_for_hoarding: int = 5
    enable_shop_density_hoarding_filter: bool = True

    # Rule 4: Drainage vs Water Puddle BBox Separation
    drainage_puddle_rule: DrainagePuddleRule = field(
        default_factory=DrainagePuddleRule
    )

    # Rule 5: Cross-Class Relabeling Pass
    relabel_rules: List[BBoxRelabelRule] = field(
        default_factory=lambda: list(DEFAULT_BBOX_RELABEL_RULES)
    )

    # Visualization colors for new / relabeled classes
    relabel_colors: Dict[str, Tuple[int, int, int]] = field(
        default_factory=lambda: {
            "commercial building": (65, 105, 225),
            "water_puddle": (30, 144, 255),
        }
    )

    def min_normalized_area_for(self, class_name: str) -> float:
        return self.min_normalized_area_by_class.get(class_name, 0.0)

    def nms_iou_for(self, class_name: str) -> float:
        return self.nms_iou_by_class.get(class_name, 0.60)


# =====================================================================
# Default Calibrated Constants
# =====================================================================

# Normalized Area = Box_Area / (W * H).
# Example: 1e-5 on a 5760x2880 (16.5M px) frame is 165 pixels (~13x13 px box).
DEFAULT_MIN_NORMALIZED_AREA: Dict[str, float] = {
    "tree": 0.0003,            # ~5000 px on 5.7K
    "street_light_pole": 0.00005, # thin vertical structure
    "electricity_pole": 0.00005,
    "building": 0.0005,
    "flyover": 0.0008,
    "hoarding": 0.00008,
    "shop": 0.00003,            # decreased min area threshold for shops
    "unpaved_road": 0.0005,
    "road": 0.0005,
    "manhole": 0.00003,
    "pothole": 0.00002,         # ~330 px on 5.7K (~18x18 px)
    "cracks": 0.00002,
    "traffic_light": 0.00004,
    "drainage": 0.00005,
}

DEFAULT_NMS_IOU: Dict[str, float] = {
    "tree": 0.50,
    "street_light_pole": 0.60,
    "electricity_pole": 0.60,
    "building": 0.50,
    "flyover": 0.60,
    "hoarding": 0.55,
    "shop": 0.55,
    "unpaved_road": 0.65,
    "road": 0.65,
    "manhole": 0.55,
    "pothole": 0.55,
    "cracks": 0.50,
    "traffic_light": 0.60,
    "drainage": 0.55,
}

DEFAULT_BBOX_CONTAINMENT_RULES: List[BBoxContainmentRule] = [
    # 1. Pothole inside drainage trench: true physical containment -> drop pothole
    BBoxContainmentRule(
        class_a="pothole",
        class_b="drainage",
        threshold=0.85,
        action="discard_a",
        max_area_ratio=0.80,
        enforce_ground_contact=False,
    ),
    # 2. Hoarding on a shop front: small signboard inside shop box -> drop hoarding
    BBoxContainmentRule(
        class_a="hoarding",
        class_b="shop",
        threshold=0.80,
        action="discard_a",
        max_area_ratio=0.50,
        enforce_ground_contact=False,
    ),
    # 3. Small advertisement billboard attached to building facade:
    # Guarded by max_area_ratio <= 0.25 and ground contact check to avoid dropping
    # foreground standalone hoardings occluding background towers!
    BBoxContainmentRule(
        class_a="hoarding",
        class_b="building",
        threshold=0.90,
        action="discard_a",
        max_area_ratio=0.25,
        enforce_ground_contact=True,
    ),
    # 4. Hoarding overlapping a commercial building by >= 50% -> reject hoarding
    BBoxContainmentRule(
        class_a="hoarding",
        class_b="commercial building",
        threshold=0.50,
        action="discard_a",
        max_area_ratio=1.0,
        enforce_ground_contact=False,
    ),
]

DEFAULT_BBOX_RELABEL_RULES: List[BBoxRelabelRule] = [
    # Shop nested inside building (>=85%) -> relabel building to commercial building
    BBoxRelabelRule(
        inner_class="shop",
        outer_class="building",
        threshold=0.85,
        new_label="commercial building",
    ),
]


# =====================================================================
# Pure 2D Bounding Box Geometry Helpers (No Raster Masks)
# =====================================================================

def bbox_width(b: Sequence[float]) -> float:
    return max(0.0, float(b[2] - b[0]))


def bbox_height(b: Sequence[float]) -> float:
    return max(0.0, float(b[3] - b[1]))


def bbox_area(b: Sequence[float]) -> float:
    return bbox_width(b) * bbox_height(b)


def bbox_intersection(a: Sequence[float], b: Sequence[float]) -> List[float]:
    x1 = max(float(a[0]), float(b[0]))
    y1 = max(float(a[1]), float(b[1]))
    x2 = min(float(a[2]), float(b[2]))
    y2 = min(float(a[3]), float(b[3]))
    if x2 <= x1 or y2 <= y1:
        return [0.0, 0.0, 0.0, 0.0]
    return [x1, y1, x2, y2]


def bbox_intersection_area(a: Sequence[float], b: Sequence[float]) -> float:
    inter = bbox_intersection(a, b)
    return bbox_area(inter)


def bbox_iou(a: Sequence[float], b: Sequence[float]) -> float:
    inter = bbox_intersection_area(a, b)
    if inter <= 0.0:
        return 0.0
    area_a = bbox_area(a)
    area_b = bbox_area(b)
    union = area_a + area_b - inter
    return inter / union if union > 0.0 else 0.0


def bbox_containment_ratio(inner: Sequence[float], outer: Sequence[float]) -> float:
    """Fraction of inner box area that lies inside outer box: Area(inner ∩ outer) / Area(inner)."""
    area_inner = bbox_area(inner)
    if area_inner <= 0.0:
        return 0.0
    return bbox_intersection_area(inner, outer) / area_inner


def bbox_union(a: Sequence[float], b: Sequence[float]) -> List[float]:
    """Bounding box enclosing both a and b: [min(x1), min(y1), max(x2), max(y2)]."""
    return [
        min(float(a[0]), float(b[0])),
        min(float(a[1]), float(b[1])),
        max(float(a[2]), float(b[2])),
        max(float(a[3]), float(b[3])),
    ]


def bbox_aspect_ratio(b: Sequence[float]) -> float:
    """Max(w, h) / Min(w, h) to measure elongation regardless of orientation."""
    w = bbox_width(b)
    h = bbox_height(b)
    if w <= 0.0 or h <= 0.0:
        return 1.0
    return max(w, h) / max(min(w, h), 1e-4)


# =====================================================================
# Main Filter Node Implementation
# =====================================================================

class BBoxFilterNode:
    """High-performance 2D Bounding-Box Decision & Filter Engine.
    
    Operates without requiring any raster masks or road length/width calculations.
    """

    def __init__(self, config: Optional[BBoxFilterConfig] = None):
        self.config = config or BBoxFilterConfig()

    def filter_frame(self, result: FrameResult) -> FrameResult:
        """Process a FrameResult through the full geometric filter pipeline."""
        w = max(1, result.width)
        h = max(1, result.height)

        # Deepcopy detections to avoid side-effects on original inputs
        dets = [
            Detection(
                label=d.label,
                score=float(d.score),
                box_xyxy=list(d.box_xyxy),
                mask=None,  # Excised: masks are zeroed to free RAM
                for_filter_only=bool(d.for_filter_only),
            )
            for d in result.detections
        ]

        # Pipeline Execution Order (Corrected Topological Order):
        # 1. Discard degenerate slivers and sub-threshold area boxes
        dets = self._apply_min_area_filter(dets, frame_w=w, frame_h=h)

        # 2. Hoarding horizon filter: reject if >= 50% of bbox is in the lower half of image (y >= H/2)
        dets = self._apply_hoarding_horizon_filter(dets, frame_h=h)

        # 3. Score-sorted Class-Wise NMS + Parent Containment (No union bloat)
        dets = self._apply_classwise_nms(dets)

        # 4. High shop density hoarding filter: if >= 5 shops in frame, reject all hoardings
        dets = self._apply_shop_density_hoarding_filter(dets)

        # 5. Relabel pass (Executed BEFORE cross-class containment so rules matching
        #    relabeled classes such as 'commercial building' actually fire!)
        dets = self._apply_relabel_rules(dets)

        # 6. Cross-class BBox Containment (with depth-occlusion protection & hoarding>50% in commercial building)
        dets = self._apply_containment_rules(dets)

        # 7. Pure BBox Drainage vs Water Puddle Classifier
        dets = self._apply_drainage_puddle_filter(dets, frame_w=w)

        # 8. Drop any temporary filter-only objects
        dets = [d for d in dets if not d.for_filter_only]

        return FrameResult(
            frame_name=result.frame_name,
            width=result.width,
            height=result.height,
            detections=dets,
            surface_geometry={},  # Excised road length/width measurements
        )

    # -----------------------------------------------------------------
    # Stage 1: Resolution-Normalized Area & Degenerate Sliver Filter
    # -----------------------------------------------------------------
    def _apply_min_area_filter(
        self, dets: List[Detection], frame_w: int, frame_h: int
    ) -> List[Detection]:
        """Discards boxes whose normalized area (box_area / frame_area) is below threshold,
        or whose width/height is below min_box_dim_px.
        """
        frame_area = float(frame_w * frame_h)
        min_dim = self.config.min_box_dim_px
        survivors: List[Detection] = []

        for d in dets:
            bw = bbox_width(d.box_xyxy)
            bh = bbox_height(d.box_xyxy)
            if bw < min_dim or bh < min_dim:
                continue

            area = bw * bh
            norm_area = area / frame_area
            min_norm_area = self.config.min_normalized_area_for(d.label)

            if norm_area >= min_norm_area:
                survivors.append(d)

        return survivors

    # -----------------------------------------------------------------
    # Stage 1b: Hoarding Horizon / Lower-Half Rejection Filter
    # -----------------------------------------------------------------
    def _apply_hoarding_horizon_filter(
        self, dets: List[Detection], frame_h: int
    ) -> List[Detection]:
        """Reject hoarding detections if >= 50% of the bounding box lies in
        the lower half of the image (y >= frame_h / 2.0).
        """
        if not self.config.enable_hoarding_horizon_filter:
            return dets

        y_mid = float(frame_h) / 2.0
        thresh = self.config.hoarding_lower_half_max_ratio
        survivors: List[Detection] = []

        for d in dets:
            if d.label == "hoarding":
                y1 = float(d.box_xyxy[1])
                y2 = float(d.box_xyxy[3])
                bh = max(1e-4, y2 - y1)
                lower_h = max(0.0, y2 - max(y1, y_mid))
                lower_ratio = lower_h / bh
                if lower_ratio >= thresh:
                    continue  # Reject: >= 50% is in the lower half of the image
            survivors.append(d)

        return survivors

    # -----------------------------------------------------------------
    # Stage 1c: High Shop Density Hoarding Suppression Filter
    # -----------------------------------------------------------------
    def _apply_shop_density_hoarding_filter(
        self, dets: List[Detection]
    ) -> List[Detection]:
        """Reject all hoarding detections if the frame contains >= max_shops_for_hoarding (default 5) shops."""
        if not self.config.enable_shop_density_hoarding_filter:
            return dets

        shop_count = sum(1 for d in dets if d.label == "shop")
        if shop_count >= self.config.max_shops_for_hoarding:
            # Dense commercial market / bazaar: all signboards are storefront boards
            return [d for d in dets if d.label != "hoarding"]

        return dets

    # -----------------------------------------------------------------
    # Stage 2: Class-Wise NMS & Parent-Child Containment
    # -----------------------------------------------------------------
    def _apply_classwise_nms(self, dets: List[Detection]) -> List[Detection]:
        """Eliminates duplicates using standard Score-Sorted Non-Maximum Suppression (NMS)
        and strict parent-child containment.
        
        Solves:
        - Dead code trap in legacy filter.
        - Agglomeration / union explosion in dense scenes (trees, buildings, poles).
        """
        if len(dets) <= 1:
            return dets

        # Group by label
        by_label: Dict[str, List[Detection]] = {}
        for d in dets:
            by_label.setdefault(d.label, []).append(d)

        final_dets: List[Detection] = []
        nested_thresh = self.config.same_class_containment_threshold

        for label, group in by_label.items():
            if len(group) == 1:
                final_dets.append(group[0])
                continue

            iou_thresh = self.config.nms_iou_for(label)

            # Sort descending by confidence score
            sorted_group = sorted(group, key=lambda x: x.score, reverse=True)
            suppressed = [False] * len(sorted_group)

            for i in range(len(sorted_group)):
                if suppressed[i]:
                    continue
                a = sorted_group[i]
                area_a = bbox_area(a.box_xyxy)

                for j in range(i + 1, len(sorted_group)):
                    if suppressed[j]:
                        continue
                    b = sorted_group[j]
                    area_b = bbox_area(b.box_xyxy)

                    # 1. Standard IoU duplicate check (higher score 'a' suppresses lower score 'b')
                    overlap_iou = bbox_iou(a.box_xyxy, b.box_xyxy)
                    if overlap_iou >= iou_thresh:
                        suppressed[j] = True
                        continue

                    # 2. Strict Parent-Child Containment & Box Union Merge:
                    # If b is heavily nested inside a (>= nested_thresh), merge bounds and suppress duplicate b
                    b_in_a = bbox_containment_ratio(b.box_xyxy, a.box_xyxy)
                    if b_in_a >= nested_thresh and area_a >= area_b:
                        if self.config.same_class_merge_union:
                            a.box_xyxy = bbox_union(a.box_xyxy, b.box_xyxy)
                            area_a = bbox_area(a.box_xyxy)
                        suppressed[j] = True
                        continue

                    # If a is heavily nested inside b:
                    a_in_b = bbox_containment_ratio(a.box_xyxy, b.box_xyxy)
                    if a_in_b >= nested_thresh and area_b > area_a:
                        # Parent b contains child a; b wins if score is close, else suppress b
                        if b.score >= 0.85 * a.score:
                            if self.config.same_class_merge_union:
                                b.box_xyxy = bbox_union(b.box_xyxy, a.box_xyxy)
                                b.score = max(a.score, b.score)
                            suppressed[i] = True
                            break
                        else:
                            if self.config.same_class_merge_union:
                                a.box_xyxy = bbox_union(a.box_xyxy, b.box_xyxy)
                                area_a = bbox_area(a.box_xyxy)
                            suppressed[j] = True

            for idx, d in enumerate(sorted_group):
                if not suppressed[idx]:
                    final_dets.append(d)

        return final_dets

    # -----------------------------------------------------------------
    # Stage 3: Topological Relabel Pass
    # -----------------------------------------------------------------
    def _apply_relabel_rules(self, dets: List[Detection]) -> List[Detection]:
        """Relabels outer_class (e.g. building -> commercial building) if an inner_class
        (e.g. shop) is contained inside it.
        """
        out = list(dets)
        for rule in self.config.relabel_rules:
            if not rule.enabled:
                continue

            relabel_outer_indices: Set[int] = set()
            for i, outer in enumerate(out):
                if outer.label != rule.outer_class:
                    continue
                for inner in out:
                    if inner.label != rule.inner_class:
                        continue
                    if bbox_containment_ratio(inner.box_xyxy, outer.box_xyxy) >= rule.threshold:
                        relabel_outer_indices.add(i)
                        break

            if relabel_outer_indices:
                updated: List[Detection] = []
                for i, det in enumerate(out):
                    if i in relabel_outer_indices:
                        updated.append(Detection(
                            label=rule.new_label,
                            score=det.score,
                            box_xyxy=list(det.box_xyxy),
                            mask=None,
                            for_filter_only=det.for_filter_only,
                        ))
                    else:
                        updated.append(det)
                out = updated

        return out

    # -----------------------------------------------------------------
    # Stage 4: Cross-Class BBox Containment (Depth-Occlusion Guarded)
    # -----------------------------------------------------------------
    def _apply_containment_rules(self, dets: List[Detection]) -> List[Detection]:
        """Evaluates cross-class containment while strictly guarding against 2D depth
        flattening fallacies.
        """
        discard_indices: Set[int] = set()

        for rule in self.config.containment_rules:
            if not rule.enabled:
                continue

            for i, det_a in enumerate(dets):
                if i in discard_indices or det_a.label != rule.class_a:
                    continue

                area_a = bbox_area(det_a.box_xyxy)

                for j, det_b in enumerate(dets):
                    if j in discard_indices or i == j or det_b.label != rule.class_b:
                        continue

                    area_b = bbox_area(det_b.box_xyxy)
                    if area_b <= 0.0 or area_a <= 0.0:
                        continue

                    # 1. Containment check: Area(a ∩ b) / Area(a)
                    ratio = bbox_containment_ratio(det_a.box_xyxy, det_b.box_xyxy)
                    if ratio < rule.threshold:
                        continue

                    # 2. Scale Protection: Subject 'a' cannot be larger than max_area_ratio * Area(b)
                    if (area_a / area_b) > rule.max_area_ratio:
                        continue

                    # 3. 2D Ground-Contact Depth Protection:
                    # In street photography, objects with a significantly lower base (y2)
                    # are physically closer to the camera in 3D ground space!
                    if rule.enforce_ground_contact:
                        y2_a = det_a.box_xyxy[3]
                        y2_b = det_b.box_xyxy[3]
                        # If base of 'a' is below base of 'b' (closer to vehicle),
                        # it is an independent foreground object occluding the background!
                        if y2_a > (y2_b + 0.05 * bbox_height(det_b.box_xyxy)):
                            continue

                    # Apply discard action
                    if rule.action == "discard_a":
                        discard_indices.add(i)
                        break
                    else:
                        discard_indices.add(j)

        return [d for i, d in enumerate(dets) if i not in discard_indices]

    # -----------------------------------------------------------------
    # Stage 5: Pure BBox Drainage vs Water Puddle Classifier
    # -----------------------------------------------------------------
    def _apply_drainage_puddle_filter(
        self, dets: List[Detection], frame_w: int
    ) -> List[Detection]:
        """Classifies 'drainage' detections that intersect road surfaces into either:
          - Roadside Gutters: Retained (sit along road shoulders or have high aspect ratio).
          - Water Puddles: Discarded or relabeled (sit inside active driving corridor + low aspect ratio).
        
        Completely eliminates the need for full-frame boolean masks or raster erosion.
        """
        rule = self.config.drainage_puddle_rule
        if not rule.enabled:
            return dets

        # Collect road bounding boxes
        road_boxes = [
            d.box_xyxy for d in dets
            if d.label in rule.road_classes and bbox_area(d.box_xyxy) > 0.0
        ]
        if not road_boxes:
            return dets

        out: List[Detection] = []

        for d in dets:
            if d.label != rule.target_class:
                out.append(d)
                continue

            drain_box = d.box_xyxy
            drain_area = bbox_area(drain_box)
            if drain_area <= 0.0:
                continue

            # Check overlap against any road surface
            is_puddle = False
            for r_box in road_boxes:
                inter_area = bbox_intersection_area(drain_box, r_box)
                road_overlap_ratio = inter_area / drain_area

                if road_overlap_ratio < rule.road_overlap_trigger:
                    continue

                # 1. Aspect Ratio Test:
                # Roadside drains are elongated channels (AR >= min_linear_aspect_ratio).
                # Water puddles are rounded/amorphous patches (AR < min_linear_aspect_ratio).
                ar = bbox_aspect_ratio(drain_box)
                if ar >= rule.min_linear_aspect_ratio:
                    # Elongated -> Confirmed roadside drainage channel
                    continue

                # 2. Driving Corridor Lateral Placement Test:
                # Calculate the road's lateral driving corridor
                r_x1, _, r_x2, _ = r_box
                r_width = r_x2 - r_x1
                if r_width <= 0.0:
                    continue

                shoulder_margin = ((1.0 - rule.driving_corridor_ratio) / 2.0) * r_width
                corridor_x1 = r_x1 + shoulder_margin
                corridor_x2 = r_x2 - shoulder_margin

                drain_cx = (drain_box[0] + drain_box[2]) / 2.0

                # If the center of the detection lies inside the central driving corridor:
                if corridor_x1 <= drain_cx <= corridor_x2:
                    is_puddle = True
                    break

            if is_puddle:
                if rule.puddle_action == "discard":
                    # Discard water puddle
                    continue
                elif rule.puddle_action == "relabel_to_puddle":
                    # Relabel to water puddle
                    out.append(Detection(
                        label=rule.puddle_label,
                        score=d.score,
                        box_xyxy=list(d.box_xyxy),
                        mask=None,
                        for_filter_only=d.for_filter_only,
                    ))
            else:
                out.append(d)

        return out

    def extended_palette(
        self, base_palette: Dict[str, Tuple[int, int, int]]
    ) -> Dict[str, Tuple[int, int, int]]:
        """Merge base visualization palette with relabeled class colors."""
        palette = dict(base_palette)
        palette.update(self.config.relabel_colors)
        return palette
