"""Central configuration. Edit CLASSES / paths here — nothing else in the
pipeline needs to change."""

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .filter_config import FilterConfig


@dataclass(frozen=True)
class ClassSpec:
    """One detection class: SAM3 text prompt, score cutoff, and annotation color."""
    prompt: str
    score_threshold: float = 0.5
    color: Tuple[int, int, int] = (255, 64, 64)  # RGB for bbox + mask overlay


# name (key) -> prompt + per-class threshold + color
DEFAULT_CLASSES: Dict[str, ClassSpec] = {
    "tree": ClassSpec("tree", 0.6, (34, 139, 34)),
    "electricity_pole": ClassSpec("electricity utility pole", 0.65, (128, 128, 128)),
    "street_light_pole": ClassSpec("street light pole", 0.65, (255, 215, 0)),
    "hoarding": ClassSpec("hoarding", 0.6, (255, 140, 0)),
    "shop": ClassSpec("shop", 0.55, (255, 105, 180)),
    "building": ClassSpec("building", 0.56, (70, 130, 180)),
    "flyover": ClassSpec("flyover", 0.9, (138, 43, 226)),
    "road": ClassSpec("road", 0.5, (105, 105, 105)),
    # "unpaved_road": ClassSpec("unpaved road", 0.75, (160, 82, 45)),
    # "cracks": ClassSpec("cracks on road", 0.7, (255, 69, 0)),
    "pothole": ClassSpec("pothole", 0.65, (220, 20, 60)),
    "traffic_light": ClassSpec("traffic light", 0.75, (50, 205, 50)),
    "manhole": ClassSpec("manhole", 0.7, (0, 191, 255)),
    # "drainage": ClassSpec("roadside drainage channel", 0.65, (0, 128, 128)),
}

# Road-related classes: detected on the 120° front perspective, then remapped
# onto the full panorama for annotation.
ROAD_RELATED_CLASSES: List[str] = [
    "road", "unpaved_road", "pothole", "manhole", "cracks",
]

# Subsets of road-related for JSON grouping (surface vs discrete objects).
ROAD_SURFACE_CLASSES: List[str] = ["road", "unpaved_road"]
ROAD_OBJECT_CLASSES: List[str] = ["pothole", "manhole", "cracks"]

# Full-frame road/unpaved detections used only for drainage mask filtering
# (never drawn / never written to annotated JSON).
FULL_FRAME_FILTER_ONLY_CLASSES: List[str] = ["road", "unpaved_road"]


@dataclass
class RoadGeometryConfig:
    """Front-perspective row scan for road / unpaved surface width."""
    enabled: bool = True
    y_row: int = 579
    meters_per_pixel: float = 0.0138
    encroachment_threshold_m: float = 2.5
    measure_labels: List[str] = field(default_factory=lambda: ["road", "unpaved_road"])


@dataclass
class SAM3Config:
    # model
    model_id: str = "facebook/sam3"
    device: str = "cuda"          # "cuda" | "cpu" | "mps"
    dtype: str = "bfloat16"       # "bfloat16" | "float16" | "float32"

    # prompts — name -> ClassSpec (prompt, score_threshold, color)
    classes: Dict[str, ClassSpec] = field(default_factory=lambda: dict(DEFAULT_CLASSES))

    # panorama FOV routing
    road_related_classes: List[str] = field(default_factory=lambda: list(ROAD_RELATED_CLASSES))
    road_surface_classes: List[str] = field(default_factory=lambda: list(ROAD_SURFACE_CLASSES))
    road_object_classes: List[str] = field(default_factory=lambda: list(ROAD_OBJECT_CLASSES))
    full_frame_filter_only_classes: List[str] = field(
        default_factory=lambda: list(FULL_FRAME_FILTER_ONLY_CLASSES)
    )
    # 120° rectilinear front face (pinhole remap, not center crop).
    # Default output is square: out_h = source_h, out_w = out_h.
    front_hfov_deg: float = 120.0
    front_yaw_deg: float = 0.0          # 0 = horizontal center of equirect
    front_pitch_deg: float = 0.0
    front_persp_height: Optional[int] = None   # None → source_h
    front_persp_width: Optional[int] = None    # None → out_h (square HFOV=VFOV)

    # decoding
    class_batch_size: int = 8     # how many class-prompts decoded together per
                                   # forward pass. Lower = less VRAM, more calls.
    mask_threshold: float = 0.5

    # memory — empty_cache() returns VRAM to the driver/OS and is slow (~tens of ms);
    # del + gc is enough every frame; flush the cache every N frames instead.
    cuda_empty_cache_interval: int = 15

    # IO — surveyed raw frames live under survey_parent_dir/<VID_...>/;
    # outputs go to output_dir/<VID_...>/frames/ + <VID_...>.json
    survey_parent_dir: str = "data/survyed"
    output_dir: str = "data/processed"
    image_extensions: Tuple[str, ...] = (".jpg", ".jpeg", ".png", ".bmp", ".webp")
    save_annotations: bool = True     # write annotated JPGs under .../frames/
    annotation_mask_alpha: float = 0.45
    box_width: int = 3
    surrounding_box_width: int = 2
    font_size: Optional[int] = 15
    surrounding_font_size: Optional[int] = 12

    # post-detection filter / decision layer (separate node — ROS2-ready)
    filter: FilterConfig = field(default_factory=FilterConfig)

    # road surface width on front-perspective masks (Pass B, no extra inference)
    road_geometry: RoadGeometryConfig = field(default_factory=RoadGeometryConfig)

    @property
    def class_names(self) -> List[str]:
        return list(self.classes.keys())

    @property
    def class_prompts(self) -> List[str]:
        return [spec.prompt for spec in self.classes.values()]

    @property
    def class_palette(self) -> Dict[str, Tuple[int, int, int]]:
        return {name: spec.color for name, spec in self.classes.items()}

    @property
    def full_frame_annotate_classes(self) -> List[str]:
        """Classes detected on the full panorama and kept for annotation."""
        road = set(self.road_related_classes)
        return [n for n in self.class_names if n not in road]

    def score_threshold_for(self, class_name: str) -> float:
        return self.classes[class_name].score_threshold

    @property
    def post_process_score_threshold(self) -> float:
        """Lowest per-class threshold — used as SAM3 post-process floor."""
        return min(spec.score_threshold for spec in self.classes.values())
