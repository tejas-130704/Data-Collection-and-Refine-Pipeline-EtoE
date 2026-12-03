"""Lightweight, production-grade 2D bounding-box filter for post-detection refinement.

Pure bounding-box geometry (zero raster masks, zero external vision dependencies).
Designed for continuous video survey frames: scale-invariant, depth-aware, and
strictly guarded against numerical edge cases (inverted bounds, slivers, NaNs).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Set

from .detector import Detection


@dataclass(frozen=True)
class ContainmentRule:
    """Discards class_a when it is geometrically nested inside class_b."""
    class_a: str
    class_b: str
    threshold: float = 0.80           # Area(a ∩ b) / Area(a)
    max_scale_ratio: float = 0.50     # Area(a) / Area(b) upper limit
    enforce_ground_contact: bool = False  # Protect foreground objects by ground base y2


@dataclass(frozen=True)
class RelabelRule:
    """Relabels outer_class when inner_class is nested inside it."""
    inner_class: str
    outer_class: str
    threshold: float = 0.80
    new_label: str = "commercial building"


# Scale-invariant minimum areas (Area / (W * H))
DEFAULT_MIN_NORMALIZED_AREA: Dict[str, float] = {
    "tree": 0.0002,
    "street_light_pole": 0.00004,
    "electricity_pole": 0.00004,
    "building": 0.0004,
    "commercial building": 0.0004,
    "flyover": 0.0005,
    "hoarding": 0.00006,
    "shop": 0.00003,
    "road": 0.0004,
    "manhole": 0.00002,
    "pothole": 0.00002,
    "traffic_light": 0.00003,
    "drainage": 0.00005,
}

# Cross-class containment rules
DEFAULT_CONTAINMENT_RULES: List[ContainmentRule] = [
    # Pothole inside manhole cover or drainage -> false positive texture
    ContainmentRule("pothole", "manhole", threshold=0.75, max_scale_ratio=0.85),
    ContainmentRule("pothole", "drainage", threshold=0.75, max_scale_ratio=0.85),
    # Hoarding inside shop box -> storefront board
    ContainmentRule("hoarding", "shop", threshold=0.75, max_scale_ratio=0.60),
    # Small facade hoarding on building, protected if base y2 is lower (foreground billboard)
    ContainmentRule("hoarding", "building", threshold=0.85, max_scale_ratio=0.35, enforce_ground_contact=True),
    ContainmentRule("hoarding", "commercial building", threshold=0.65, max_scale_ratio=0.50, enforce_ground_contact=True),
]

DEFAULT_RELABEL_RULES: List[RelabelRule] = [
    # Shop nested in building (>=80%) -> commercial building
    RelabelRule("shop", "building", threshold=0.80, new_label="commercial building"),
]


@dataclass
class BBoxFilterConfig:
    enabled: bool = True
    min_box_dim_px: float = 4.0
    nms_iou_threshold: float = 0.60
    parent_containment_threshold: float = 0.70
    min_normalized_area: Dict[str, float] = field(default_factory=lambda: dict(DEFAULT_MIN_NORMALIZED_AREA))
    containment_rules: List[ContainmentRule] = field(default_factory=lambda: list(DEFAULT_CONTAINMENT_RULES))
    relabel_rules: List[RelabelRule] = field(default_factory=lambda: list(DEFAULT_RELABEL_RULES))
    # Hoarding lower 35% rejection (drop pavement banners / fence posters in bottom 35% of frame)
    enable_hoarding_lower_end_filter: bool = True
    hoarding_lower_end_ratio: float = 0.65
    # Drainage vs. Water puddle separation
    enable_drainage_puddle_filter: bool = True
    drainage_linear_aspect_ratio: float = 2.5
    drainage_driving_corridor_ratio: float = 0.70


# ---------------------------------------------------------------------
# Fast, defensive 2D bounding box geometry
# ---------------------------------------------------------------------

def _box_w(b: Sequence[float]) -> float:
    return max(0.0, float(b[2] - b[0]))


def _box_h(b: Sequence[float]) -> float:
    return max(0.0, float(b[3] - b[1]))


def _box_area(b: Sequence[float]) -> float:
    return _box_w(b) * _box_h(b)


def _box_intersection_area(a: Sequence[float], b: Sequence[float]) -> float:
    x1 = max(float(a[0]), float(b[0]))
    y1 = max(float(a[1]), float(b[1]))
    x2 = min(float(a[2]), float(b[2]))
    y2 = min(float(a[3]), float(b[3]))
    if x2 <= x1 or y2 <= y1:
        return 0.0
    return (x2 - x1) * (y2 - y1)


def _box_iou(a: Sequence[float], b: Sequence[float]) -> float:
    inter = _box_intersection_area(a, b)
    if inter <= 0.0:
        return 0.0
    union = _box_area(a) + _box_area(b) - inter
    return inter / union if union > 0.0 else 0.0


def _box_containment(inner: Sequence[float], outer: Sequence[float]) -> float:
    a_inner = _box_area(inner)
    if a_inner <= 0.0:
        return 0.0
    return _box_intersection_area(inner, outer) / a_inner


def _box_union(a: Sequence[float], b: Sequence[float]) -> list[float]:
    return [
        min(float(a[0]), float(b[0])),
        min(float(a[1]), float(b[1])),
        max(float(a[2]), float(b[2])),
        max(float(a[3]), float(b[3])),
    ]


# ---------------------------------------------------------------------
# Filter Engine
# ---------------------------------------------------------------------

class BBoxFilter:
    def __init__(self, config: BBoxFilterConfig | None = None):
        self.config = config or BBoxFilterConfig()

    def filter(self, dets: Sequence[Detection], frame_w: int, frame_h: int) -> list[Detection]:
        """Apply all pure bbox filters sequentially in an edge-case safe manner."""
        if not self.config.enabled or not dets or frame_w <= 0 or frame_h <= 0:
            return list(dets)

        # Stage 1: Sanitize bounds & discard degenerate slivers / tiny areas
        sanitized = self._sanitize_and_size_filter(dets, frame_w, frame_h)
        if not sanitized:
            return []

        # Stage 2: Class-wise Non-Maximum Suppression (IoU) & Parent Containment
        deduped = self._class_wise_nms(sanitized)
        if not deduped:
            return []

        # Stage 3: Hoarding lower 35% rejection (drop low fence posters / pavement banners)
        if self.config.enable_hoarding_lower_end_filter:
            deduped = self._filter_hoardings_lower_end(deduped, frame_h)
            if not deduped:
                return []

        # Stage 4: Topological Relabeling (Shop in Building -> Commercial Building)
        relabeled = self._apply_relabel_rules(deduped)

        # Stage 5: Drainage vs Water Puddle separation
        if self.config.enable_drainage_puddle_filter:
            relabeled = self._filter_drainage_puddles(relabeled)

        # Stage 6: Cross-class Containment (with Scale & Ground Contact Depth Protection)
        filtered = self._cross_class_containment(relabeled)
        return filtered

    def _sanitize_and_size_filter(
        self, dets: Sequence[Detection], frame_w: int, frame_h: int
    ) -> list[Detection]:
        """Clamp coordinates, discard inverted boxes, slivers, and sub-threshold areas."""
        frame_area = float(frame_w * frame_h)
        min_dim = self.config.min_box_dim_px
        area_table = self.config.min_normalized_area

        clean: list[Detection] = []
        for d in dets:
            box = d.box_xyxy
            if len(box) < 4:
                continue

            x1, y1, x2, y2 = float(box[0]), float(box[1]), float(box[2]), float(box[3])
            # Normalize inverted coordinates
            if x1 > x2:
                x1, x2 = x2, x1
            if y1 > y2:
                y1, y2 = y2, y1

            # Clamp cleanly to frame bounds
            x1 = max(0.0, min(x1, float(frame_w)))
            y1 = max(0.0, min(y1, float(frame_h)))
            x2 = max(0.0, min(x2, float(frame_w)))
            y2 = max(0.0, min(y2, float(frame_h)))

            w = x2 - x1
            h = y2 - y1
            if w < min_dim or h < min_dim:
                continue  # Discard sliver or zero-area box

            # Resolution-invariant minimum area check
            box_area = w * h
            min_ratio = area_table.get(d.label, 0.0)
            if min_ratio > 0.0 and (box_area / frame_area) < min_ratio:
                continue

            clean.append(Detection(d.label, float(d.score), [x1, y1, x2, y2]))

        return clean

    def _class_wise_nms(self, dets: list[Detection]) -> list[Detection]:
        """Same-class NMS + parent containment union merge."""
        by_class: dict[str, list[Detection]] = {}
        for d in dets:
            by_class.setdefault(d.label, []).append(d)

        iou_thresh = self.config.nms_iou_threshold
        contain_thresh = self.config.parent_containment_threshold
        out: list[Detection] = []

        for _, group in by_class.items():
            if len(group) == 1:
                out.append(group[0])
                continue

            # Sort descending by confidence score
            group.sort(key=lambda d: d.score, reverse=True)
            suppressed = [False] * len(group)
            boxes = [list(d.box_xyxy) for d in group]

            for i in range(len(group)):
                if suppressed[i]:
                    continue
                a_box = boxes[i]
                a_area = _box_area(a_box)

                for j in range(i + 1, len(group)):
                    if suppressed[j]:
                        continue
                    b_box = boxes[j]
                    b_area = _box_area(b_box)

                    # 1. IoU duplicate suppression
                    if _box_iou(a_box, b_box) >= iou_thresh:
                        suppressed[j] = True
                        continue

                    # 2. Parent-child containment merge: if b is heavily inside a, merge into a
                    if a_area >= b_area and _box_containment(b_box, a_box) >= contain_thresh:
                        boxes[i] = _box_union(boxes[i], b_box)
                        a_box = boxes[i]
                        a_area = _box_area(a_box)
                        suppressed[j] = True

            for idx, d in enumerate(group):
                if not suppressed[idx]:
                    out.append(Detection(d.label, d.score, boxes[idx]))

        return out

    def _filter_hoardings_lower_end(self, dets: list[Detection], frame_h: int) -> list[Detection]:
        """Drop hoardings situated in the bottom 35% of the frame (pavement banners, fence posters)."""
        cut_y = float(frame_h) * self.config.hoarding_lower_end_ratio
        out: list[Detection] = []
        for d in dets:
            if d.label == "hoarding":
                y1 = d.box_xyxy[1]
                y2 = d.box_xyxy[3]
                # If top of box starts below 60% of frame and center lies in bottom 35%
                yc = (y1 + y2) / 2.0
                if y1 >= (cut_y - 0.05 * frame_h) and yc >= cut_y:
                    continue  # Ground-level fence banner / pavement poster
            out.append(d)
        return out

    def _apply_relabel_rules(self, dets: list[Detection]) -> list[Detection]:
        """Relabel building to commercial building if a shop is nested inside it."""
        if not self.config.relabel_rules:
            return dets

        out = list(dets)
        for rule in self.config.relabel_rules:
            relabel_indices: Set[int] = set()
            for i, outer in enumerate(out):
                if outer.label != rule.outer_class:
                    continue
                for inner in out:
                    if inner.label != rule.inner_class:
                        continue
                    if _box_containment(inner.box_xyxy, outer.box_xyxy) >= rule.threshold:
                        relabel_indices.add(i)
                        break

            if relabel_indices:
                out = [
                    Detection(rule.new_label, d.score, list(d.box_xyxy))
                    if idx in relabel_indices else d
                    for idx, d in enumerate(out)
                ]
        return out

    def _filter_drainage_puddles(self, dets: list[Detection]) -> list[Detection]:
        """Separate linear roadside drainage gutters from road water puddles."""
        road_boxes = [d.box_xyxy for d in dets if d.label in ("road", "unpaved_road") and _box_area(d.box_xyxy) > 0]
        if not road_boxes:
            return dets

        min_ar = self.config.drainage_linear_aspect_ratio
        corridor_ratio = self.config.drainage_driving_corridor_ratio
        out: list[Detection] = []

        for d in dets:
            if d.label != "drainage":
                out.append(d)
                continue

            drain_box = d.box_xyxy
            drain_area = _box_area(drain_box)
            if drain_area <= 0:
                continue

            # Check aspect ratio: elongated channels are gutters
            w = _box_w(drain_box)
            h = _box_h(drain_box)
            ar = max(w, h) / max(1.0, min(w, h))
            if ar >= min_ar:
                out.append(d)  # Confirmed linear roadside drainage channel
                continue

            # Check overlap with any road surface
            is_puddle = False
            for r_box in road_boxes:
                inter = _box_intersection_area(drain_box, r_box)
                if (inter / drain_area) >= 0.40:
                    # Inside road surface: check if in central driving corridor
                    r_w = _box_w(r_box)
                    shoulder = ((1.0 - corridor_ratio) / 2.0) * r_w
                    c_x1 = r_box[0] + shoulder
                    c_x2 = r_box[2] - shoulder
                    drain_cx = (drain_box[0] + drain_box[2]) / 2.0
                    if c_x1 <= drain_cx <= c_x2:
                        is_puddle = True
                        break

            if not is_puddle:
                out.append(d)

        return out

    def _cross_class_containment(self, dets: list[Detection]) -> list[Detection]:
        """Cross-class containment filtering with scale ratio and ground-contact depth protection."""
        if len(dets) <= 1:
            return dets

        discard_indices: Set[int] = set()

        for rule in self.config.containment_rules:
            for i, det_a in enumerate(dets):
                if i in discard_indices or det_a.label != rule.class_a:
                    continue

                area_a = _box_area(det_a.box_xyxy)
                if area_a <= 0.0:
                    continue

                for j, det_b in enumerate(dets):
                    if j in discard_indices or i == j or det_b.label != rule.class_b:
                        continue

                    area_b = _box_area(det_b.box_xyxy)
                    if area_b <= 0.0:
                        continue

                    # 1. Geometric containment check
                    if _box_containment(det_a.box_xyxy, det_b.box_xyxy) < rule.threshold:
                        continue

                    # 2. Scale protection: inner 'a' must be smaller than max_scale_ratio * 'b'
                    if (area_a / area_b) > rule.max_scale_ratio:
                        continue

                    # 3. Ground-contact depth protection:
                    # In road street views, an object with a base (y2) extending noticeably
                    # lower than the container object is physically closer in 3D ground space!
                    if rule.enforce_ground_contact:
                        y2_a = det_a.box_xyxy[3]
                        y2_b = det_b.box_xyxy[3]
                        # If base of 'a' reaches lower than base of 'b' (with 5% buffer of b's height)
                        if y2_a > (y2_b + 0.05 * _box_h(det_b.box_xyxy)):
                            continue  # Standalone foreground object occluding background

                    discard_indices.add(i)
                    break

        return [d for idx, d in enumerate(dets) if idx not in discard_indices]
