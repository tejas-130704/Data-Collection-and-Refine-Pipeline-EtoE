"""Detection settings, loaded from config/detection.toml. Standard library only."""
from __future__ import annotations

import hashlib
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path

GROUPS = ("surrounding", "road_object", "road_surface")
BACKENDS = ("trt", "pytorch")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ClassSpec:
    name: str
    prompt: str
    threshold: float
    color: tuple[int, int, int]
    group: str


@dataclass(frozen=True)
class DetectionConfig:
    imgsz: int
    checkpoint: str
    backbone: str
    enc_dec: str
    max_classes: int
    nms_iou: float
    per_class_nms: bool
    warmup: int
    annotated_frames: bool
    jpeg_quality: int
    box_width: int
    image_extensions: tuple[str, ...]
    classes: tuple[ClassSpec, ...]
    filter_enabled: bool = True

    @property
    def prompts(self) -> list[str]:
        return [c.prompt for c in self.classes]

    @property
    def min_threshold(self) -> float:
        """Lowest class threshold: the detector runs at this, then each class is re-filtered."""
        return min(c.threshold for c in self.classes)

    @property
    def by_prompt(self) -> dict[str, ClassSpec]:
        return {c.prompt: c for c in self.classes}

    @property
    def needs_engines(self) -> bool:
        return "trt" in (self.backbone, self.enc_dec)

    @property
    def text_cache_name(self) -> str:
        """Text embeddings depend only on the prompt list, so the file name carries its hash."""
        digest = hashlib.sha1(json.dumps(self.prompts).encode()).hexdigest()[:10]
        return f"text_cache_{digest}.pt"


def load_config(path: Path) -> DetectionConfig:
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    try:
        model, engine = raw["model"], raw["engine"]
        infer, out = raw.get("inference", {}), raw.get("output", {})
        classes = tuple(_class(n, s) for n, s in raw["classes"].items())
        filt = raw.get("filter", {})
        cfg = DetectionConfig(
            imgsz=int(model["imgsz"]),
            checkpoint=str(model.get("checkpoint", "sam3.pt")),
            backbone=str(engine.get("backbone", "trt")),
            enc_dec=str(engine.get("enc_dec", "trt")),
            max_classes=int(engine.get("max_classes", 4)),
            nms_iou=float(infer.get("nms_iou", 0.7)),
            per_class_nms=bool(infer.get("per_class_nms", True)),
            warmup=int(infer.get("warmup", 3)),
            annotated_frames=bool(out.get("annotated_frames", True)),
            jpeg_quality=int(out.get("jpeg_quality", 92)),
            box_width=int(out.get("box_width", 2)),
            image_extensions=tuple(out.get("image_extensions", [".jpg", ".jpeg", ".png", ".bmp"])),
            classes=classes,
            filter_enabled=bool(filt.get("enabled", True)),
        )
    except KeyError as e:
        raise ConfigError(f"{path}: missing {e}") from None
    _validate(cfg, path)
    return cfg


def _class(name: str, spec: dict) -> ClassSpec:
    try:
        color = tuple(int(v) for v in spec.get("color", [255, 64, 64]))
        return ClassSpec(name, str(spec["prompt"]), float(spec["threshold"]), color,
                         str(spec.get("group", "surrounding")))
    except KeyError as e:
        raise ConfigError(f"class '{name}': missing {e}") from None


def _validate(cfg: DetectionConfig, path: Path) -> None:
    errors = []
    if cfg.imgsz % 14:
        errors.append(f"model.imgsz must be divisible by 14, got {cfg.imgsz}")
    for key, value in (("backbone", cfg.backbone), ("enc_dec", cfg.enc_dec)):
        if value not in BACKENDS:
            errors.append(f"engine.{key} must be one of {BACKENDS}, got '{value}'")
    if cfg.max_classes < 1:
        errors.append("engine.max_classes must be >= 1")
    if not cfg.classes:
        errors.append("define at least one [classes.<name>]")
    prompts = cfg.prompts
    if len(set(prompts)) != len(prompts):
        errors.append("two classes share the same prompt (prompts must be unique)")
    for c in cfg.classes:
        if not 0.0 < c.threshold < 1.0:
            errors.append(f"class '{c.name}': threshold must be between 0 and 1")
        if len(c.color) != 3 or not all(0 <= v <= 255 for v in c.color):
            errors.append(f"class '{c.name}': color must be [r, g, b] with values 0-255")
        if c.group not in GROUPS:
            errors.append(f"class '{c.name}': group must be one of {GROUPS}, got '{c.group}'")
    if errors:
        raise ConfigError(f"{path}:\n  - " + "\n  - ".join(errors))
