"""Post-detection filter / decision node.

Runs between raw SAM3 detections and frame output (JSON + annotation).
Designed as a standalone node for future ROS2 wiring:

    filtered = FilterNode(cfg).filter_frame(raw_result)

Pipeline order:
  1. Per-class MIN_SEG_AREA discard (segmentation / mask pixel count)
  2. Same-class merge (IoU union + nested parent-wins)
  3. Cross-class bbox containment discards
  4. Cross-class segmentation-mask overlap discards
  5. Relabel pass (after all discards / merges)
"""

from __future__ import annotations

import copy
from typing import Dict, List, Optional, Set

import numpy as np

from .engine import Detection, FrameResult
from .filter_config import ContainmentRule, FilterConfig, MaskOverlapRule, RelabelRule


# ------------------------------------------------------------------ geometry
def box_area(box: List[float]) -> float:
    x1, y1, x2, y2 = box
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def box_intersection_area(a: List[float], b: List[float]) -> float:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    return max(0.0, x2 - x1) * max(0.0, y2 - y1)


def box_union(a: List[float], b: List[float]) -> List[float]:
    return [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]


def iou(a: List[float], b: List[float]) -> float:
    inter = box_intersection_area(a, b)
    if inter <= 0.0:
        return 0.0
    union = box_area(a) + box_area(b) - inter
    return inter / union if union > 0.0 else 0.0


def containment_ratio(inner: List[float], outer: List[float]) -> float:
    """Fraction of ``inner`` bbox area that lies inside ``outer``."""
    area_inner = box_area(inner)
    if area_inner <= 0.0:
        return 0.0
    return box_intersection_area(inner, outer) / area_inner


def mask_area(mask: Optional[np.ndarray]) -> float:
    """Foreground pixel count of a boolean / binary segmentation mask."""
    if mask is None:
        return 0.0
    return float(np.count_nonzero(mask))


def mask_overlap_ratio(mask_a: Optional[np.ndarray], mask_b: Optional[np.ndarray]) -> float:
    """Fraction of mask_a pixels that also lie in mask_b."""
    if mask_a is None or mask_b is None:
        return 0.0
    if mask_a.shape != mask_b.shape:
        return 0.0
    area_a = np.count_nonzero(mask_a)
    if area_a == 0:
        return 0.0
    inter = np.count_nonzero(np.logical_and(mask_a, mask_b))
    return float(inter) / float(area_a)


def intersection_over_min_area(a: List[float], b: List[float]) -> float:
    """Fraction of the *smaller* box covered by the intersection (visual overlap %)."""
    inter = box_intersection_area(a, b)
    if inter <= 0.0:
        return 0.0
    min_a = min(box_area(a), box_area(b))
    return inter / min_a if min_a > 0.0 else 0.0


def _merge_masks(a: Optional[np.ndarray], b: Optional[np.ndarray]) -> Optional[np.ndarray]:
    if a is None and b is None:
        return None
    if a is None:
        return b.copy() if b is not None else None
    if b is None:
        return a.copy()
    if a.shape != b.shape:
        return a.copy()
    return np.logical_or(a, b)


def _union_detection(a: Detection, b: Detection) -> Detection:
    return Detection(
        label=a.label,
        score=max(a.score, b.score),
        box_xyxy=box_union(a.box_xyxy, b.box_xyxy),
        mask=_merge_masks(a.mask, b.mask),
        # Keep filter-only if BOTH are filter-only; otherwise the result is annotatable.
        for_filter_only=a.for_filter_only and b.for_filter_only,
    )


# ------------------------------------------------------------------ node
class FilterNode:
    """Config-driven filter / decision layer between detection and output."""

    def __init__(self, config: Optional[FilterConfig] = None):
        self.config = config or FilterConfig()

    def filter_frame(self, result: FrameResult) -> FrameResult:
        dets = copy.deepcopy(result.detections)
        dets = self._apply_min_seg_area(dets)
        dets = self._apply_same_class_merge(dets)
        dets = self._apply_containment_rules(dets)
        dets = self._apply_mask_overlap_rules(dets)
        dets = self._apply_relabel_rules(dets)
        dets = self._drop_filter_only(dets)
        return FrameResult(
            frame_name=result.frame_name,
            width=result.width,
            height=result.height,
            detections=dets,
            surface_geometry=dict(result.surface_geometry),
        )

    # -------------------------------------------------------------- rule 1
    def _apply_min_seg_area(self, dets: List[Detection]) -> List[Detection]:
        """Discard detections whose segmentation mask area is below the per-class minimum."""
        out: List[Detection] = []
        for d in dets:
            min_area = self.config.min_seg_area_for(d.label)
            if mask_area(d.mask) >= min_area:
                out.append(d)
        return out

    # -------------------------------------------------------------- rule 2
    def _apply_same_class_merge(self, dets: List[Detection]) -> List[Detection]:
        # Do not merge filter-only (full-frame road) with annotatable FOV road.
        by_key: Dict[tuple, List[Detection]] = {}
        for d in dets:
            by_key.setdefault((d.label, d.for_filter_only), []).append(d)

        merged: List[Detection] = []
        nested_thresh = self.config.same_class_nested_containment_threshold

        for (label, _), group in by_key.items():
            iou_thresh = self.config.merge_iou_for(label)
            overlap_thresh = self.config.merge_overlap_for(label)
            merged.extend(
                self._merge_same_class_group(group, iou_thresh, nested_thresh, overlap_thresh)
            )
        return merged

    def _merge_same_class_group(
        self,
        group: List[Detection],
        iou_thresh: float,
        nested_thresh: float,
        overlap_thresh: float,
    ) -> List[Detection]:
        items = list(group)
        if len(items) <= 1:
            return items

        changed = True
        while changed:
            changed = False
            i = 0
            while i < len(items):
                j = i + 1
                action_taken = False
                while j < len(items):
                    a, b = items[i], items[j]
                    overlap_iou = iou(a.box_xyxy, b.box_xyxy)
                    overlap_min = intersection_over_min_area(a.box_xyxy, b.box_xyxy)
                    a_in_b = containment_ratio(a.box_xyxy, b.box_xyxy)
                    b_in_a = containment_ratio(b.box_xyxy, a.box_xyxy)

                    # Merge to union when IoU is high OR most of the smaller box overlaps.
                    if overlap_iou >= iou_thresh or overlap_min >= overlap_thresh:
                        items[i] = _union_detection(a, b)
                        del items[j]
                        changed = True
                        action_taken = True
                        break
                    if a_in_b >= nested_thresh and box_area(b.box_xyxy) >= box_area(a.box_xyxy):
                        del items[i]
                        changed = True
                        action_taken = True
                        break
                    if b_in_a >= nested_thresh and box_area(a.box_xyxy) >= box_area(b.box_xyxy):
                        del items[j]
                        changed = True
                        action_taken = True
                        continue
                    j += 1
                if not action_taken:
                    i += 1
        return items

    # ------------------------------------------------------ bbox containment
    def _apply_containment_rules(self, dets: List[Detection]) -> List[Detection]:
        discard: Set[int] = set()
        for rule in self.config.containment_rules:
            if not rule.enabled:
                continue
            self._eval_containment_rule(dets, rule, discard)
        return [d for i, d in enumerate(dets) if i not in discard]

    def _eval_containment_rule(
        self,
        dets: List[Detection],
        rule: ContainmentRule,
        discard: Set[int],
    ) -> None:
        for i, det_a in enumerate(dets):
            if i in discard or det_a.label != rule.class_a:
                continue
            for j, det_b in enumerate(dets):
                if j in discard or i == j or det_b.label != rule.class_b:
                    continue
                if containment_ratio(det_a.box_xyxy, det_b.box_xyxy) >= rule.threshold:
                    if rule.action == "discard_a":
                        discard.add(i)
                    else:
                        discard.add(j)

    # ----------------------------------------------- segmentation overlap
    def _apply_mask_overlap_rules(self, dets: List[Detection]) -> List[Detection]:
        discard: Set[int] = set()
        for rule in self.config.mask_overlap_rules:
            if not rule.enabled:
                continue
            self._eval_mask_overlap_rule(dets, rule, discard)
        return [d for i, d in enumerate(dets) if i not in discard]

    def _eval_mask_overlap_rule(
        self,
        dets: List[Detection],
        rule: MaskOverlapRule,
        discard: Set[int],
    ) -> None:
        # Prefer full-frame filter-only road masks when present (drainage filter).
        b_masks = [
            d.mask for d in dets
            if d.label in rule.class_b_any_of
            and d.mask is not None
            and d.for_filter_only
        ]
        if not b_masks:
            b_masks = [
                d.mask for d in dets
                if d.label in rule.class_b_any_of and d.mask is not None
            ]
        if not b_masks:
            return
        union_b = b_masks[0].astype(bool).copy()
        for m in b_masks[1:]:
            if m.shape == union_b.shape:
                union_b |= m.astype(bool)

        for i, det_a in enumerate(dets):
            if i in discard or det_a.label != rule.class_a or det_a.for_filter_only:
                continue
            if mask_overlap_ratio(det_a.mask, union_b) >= rule.threshold:
                if rule.action == "discard_a":
                    discard.add(i)
                else:
                    for j, det_b in enumerate(dets):
                        if j in discard or det_b.label not in rule.class_b_any_of:
                            continue
                        if mask_overlap_ratio(det_a.mask, det_b.mask) >= rule.threshold:
                            discard.add(j)

    def _drop_filter_only(self, dets: List[Detection]) -> List[Detection]:
        """Remove silent full-frame road/unpaved used only for drainage filtering."""
        return [d for d in dets if not d.for_filter_only]

    # -------------------------------------------------------------- relabel
    def _apply_relabel_rules(self, dets: List[Detection]) -> List[Detection]:
        out = list(dets)
        for rule in self.config.relabel_rules:
            if not rule.enabled:
                continue
            out = self._eval_relabel_rule(out, rule)
        return out

    def _eval_relabel_rule(self, dets: List[Detection], rule: RelabelRule) -> List[Detection]:
        relabel_outer: Set[int] = set()
        for i, outer in enumerate(dets):
            if outer.label != rule.outer_class:
                continue
            for inner in dets:
                if inner.label != rule.inner_class:
                    continue
                if containment_ratio(inner.box_xyxy, outer.box_xyxy) >= rule.threshold:
                    relabel_outer.add(i)
                    break

        if not relabel_outer:
            return dets

        updated: List[Detection] = []
        for i, det in enumerate(dets):
            if i in relabel_outer:
                updated.append(Detection(
                    label=rule.new_label,
                    score=det.score,
                    box_xyxy=list(det.box_xyxy),
                    mask=det.mask.copy() if det.mask is not None else None,
                    for_filter_only=det.for_filter_only,
                ))
            else:
                updated.append(det)
        return updated

    def extended_palette(self, base_palette: Dict[str, tuple[int, int, int]]) -> Dict[str, tuple[int, int, int]]:
        """Merge detection class colors with relabel-target colors."""
        palette = dict(base_palette)
        palette.update(self.config.relabel_colors)
        return palette
