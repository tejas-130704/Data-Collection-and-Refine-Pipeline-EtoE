"""Configuration for the post-detection filter / decision layer."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Literal, Sequence, Tuple


ContainmentAction = Literal["discard_a", "discard_b"]


@dataclass(frozen=True)
class ContainmentRule:
    """When containment(class_a bbox inside class_b bbox) >= threshold, apply action.

    ``discard_a`` drops the class_a detection; ``discard_b`` drops class_b.
    """
    class_a: str
    class_b: str
    threshold: float
    action: ContainmentAction
    enabled: bool = True


@dataclass(frozen=True)
class MaskOverlapRule:
    """When the fraction of class_a mask overlapping any class_b mask(s) >= threshold,
    apply action (typically discard class_a).

    ``class_b_any_of``: overlap is measured against the union of all detections
    whose label is in this set (e.g. road + unpaved_road).
    """
    class_a: str
    class_b_any_of: Tuple[str, ...]
    threshold: float
    action: ContainmentAction = "discard_a"
    enabled: bool = True


@dataclass(frozen=True)
class RelabelRule:
    """When inner_class is nested inside outer_class, relabel outer_class."""
    inner_class: str
    outer_class: str
    threshold: float
    new_label: str
    enabled: bool = True


@dataclass
class FilterConfig:
    # Rule 1 — per-class minimum segmentation (mask) area in pixels; missing -> 0.
    min_seg_area_by_class: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_MIN_SEG_AREA)
    )

    # Rule 2 — same-class merge:
    #   - IoU >= threshold -> union bbox
    #   - inter/min(area) >= threshold -> union bbox  (matches "70% overlapped" intuition)
    #   - high containment -> parent (larger box) survives, child dropped
    same_class_merge_iou_by_class: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_SAME_CLASS_MERGE_IOU)
    )
    same_class_merge_overlap_by_class: Dict[str, float] = field(
        default_factory=lambda: dict(DEFAULT_SAME_CLASS_MERGE_OVERLAP)
    )
    same_class_nested_containment_threshold: float = 0.75

    # Cross-class bbox containment table (pothole/drainage, hoarding/shop, …).
    containment_rules: List[ContainmentRule] = field(
        default_factory=lambda: list(DEFAULT_CONTAINMENT_RULES)
    )

    # Cross-class segmentation overlap table (drainage vs road / unpaved_road, …).
    mask_overlap_rules: List[MaskOverlapRule] = field(
        default_factory=lambda: list(DEFAULT_MASK_OVERLAP_RULES)
    )

    # Relabel pass — runs after all discard / merge rules.
    relabel_rules: List[RelabelRule] = field(default_factory=lambda: list(DEFAULT_RELABEL_RULES))

    # Extra colors for relabeled classes (used by annotation if not in ClassSpec).
    relabel_colors: Dict[str, tuple[int, int, int]] = field(
        default_factory=lambda: {"commercial building": (65, 105, 225)}
    )

    def merge_iou_for(self, class_name: str) -> float:
        return self.same_class_merge_iou_by_class.get(class_name, 0.75)

    def merge_overlap_for(self, class_name: str) -> float:
        """Intersection / min(area_a, area_b) threshold for same-class merge."""
        return self.same_class_merge_overlap_by_class.get(class_name, 0.70)

    def min_seg_area_for(self, class_name: str) -> float:
        return self.min_seg_area_by_class.get(class_name, 0.0)


# Minimum segmentation mask area (foreground pixels). Tunable per class.
# street_light_pole / electricity_pole: 100 as specified.
DEFAULT_MIN_SEG_AREA: Dict[str, float] = {
    "tree": 1600.0,
    "street_light_pole": 100.0,
    "electricity_pole": 100.0,
    "building": 2000.0,
    "flyover": 2000.0,
    "hoarding": 200.0,
    "shop": 100.0,
    "unpaved_road": 1500.0,
    "road": 2000.0,
    "manhole": 80.0,
    "pothole": 40.0,
    "cracks": 50.0,
    "traffic_light": 100.0,
    "drainage": 100.0,
}

DEFAULT_SAME_CLASS_MERGE_IOU: Dict[str, float] = {
    "tree": 0.50,
    "street_light_pole": 0.75,
    "electricity_pole": 0.75,
    "building": 0.55,
    "flyover": 0.80,
    "hoarding": 0.75,
    "shop": 0.75,
    "unpaved_road": 0.75,
    "road": 0.75,
    "manhole": 0.75,
    "pothole": 0.75,
    "cracks": 0.65,
    "traffic_light": 0.75,
    "drainage": 0.75,
}

# Intersection / min(bbox areas). This is what "70% overlapped" usually means
# visually — stricter than looking similar, looser than IoU for partial overlaps.
DEFAULT_SAME_CLASS_MERGE_OVERLAP: Dict[str, float] = {
    "tree": 0.65,
    "street_light_pole": 0.70,
    "electricity_pole": 0.70,
    "building": 0.65,
    "flyover": 0.70,
    "hoarding": 0.70,
    "shop": 0.70,
    "unpaved_road": 0.70,
    "road": 0.70,
    "manhole": 0.70,
    "pothole": 0.70,
    "cracks": 0.65,
    "traffic_light": 0.70,
    "drainage": 0.70,
}

DEFAULT_CONTAINMENT_RULES: List[ContainmentRule] = [
    # Pothole inside drainage (>=90%) -> drop pothole (bbox containment).
    ContainmentRule("pothole", "drainage", 0.90, "discard_a", enabled=True),
    # Hoarding overlapping a shop (>=80% of hoarding bbox inside shop) is a
    # shop board, not a standalone hoarding — drop the hoarding detection.
    ContainmentRule("hoarding", "shop", 0.80, "discard_a", enabled=True),
    # Hoarding nested in a building / commercial building (>90%) is on the
    # facade, not a standalone hoarding — drop it.
    ContainmentRule("hoarding", "building", 0.90, "discard_a", enabled=True),
    ContainmentRule("hoarding", "commercial building", 0.50, "discard_a", enabled=True),
]

DEFAULT_MASK_OVERLAP_RULES: List[MaskOverlapRule] = [
    # Drainage mask overlapping road OR unpaved_road by >50% of drainage area -> drop drainage.
    MaskOverlapRule(
        class_a="drainage",
        class_b_any_of=("road", "unpaved_road"),
        threshold=0.50,
        action="discard_a",
        enabled=True,
    ),
]

DEFAULT_RELABEL_RULES: List[RelabelRule] = [
    # Shop nested in building (>=90%) -> relabel building.
    RelabelRule("shop", "building", 0.90, "commercial building", enabled=True),
]
