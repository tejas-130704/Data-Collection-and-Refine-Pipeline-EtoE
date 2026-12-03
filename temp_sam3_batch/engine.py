"""SAM3BatchEngine
================

Per frame (panorama-aware):
    1. Full-frame detection for non-road classes + silent road/unpaved
       (road/unpaved masks feed the drainage filter; not annotated).
    2. Extract a 120° front perspective, detect road-related classes,
       remap boxes/masks back onto the equirectangular frame for annotation.
    3. Cleanup CUDA memory periodically.
"""

from __future__ import annotations

import dataclasses
import gc
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Dict, List, Optional, Sequence

import numpy as np
import torch
from PIL import Image
from transformers import Sam3Model, Sam3Processor

from .config import SAM3Config
from .hf_auth import prepare_model_load
from .pano_fov import (
    extract_front_perspective,
    remap_box_to_equirect,
    remap_mask_to_equirect,
)
from .road_geometry import (
    SurfaceGeometry,
    attach_equirect_lines,
    measure_combined_road_geometry,
)


@dataclass
class Detection:
    label: str
    score: float
    box_xyxy: List[float]                 # absolute pixel coords (equirect / full frame)
    mask: Optional[np.ndarray] = None      # HxW bool on full-frame canvas
    for_filter_only: bool = False          # True => used by filters, never annotated/JSON


@dataclass
class FrameResult:
    frame_name: str
    width: int
    height: int
    detections: List[Detection] = field(default_factory=list)
    surface_geometry: Dict[str, SurfaceGeometry] = field(default_factory=dict)


def _expand_vision_embeds(vision_embeds, batch_size: int):
    """Expand every batch-dim-1 tensor inside the vision encoder output to
    `batch_size` using `.expand()` (a view, not a copy) so the same encoded
    image can be paired with `batch_size` different text prompts in one
    decoder forward pass without re-running the backbone."""
    if isinstance(vision_embeds, torch.Tensor):
        return vision_embeds.expand(batch_size, *vision_embeds.shape[1:])

    if dataclasses.is_dataclass(vision_embeds):
        updated = {}
        for f in dataclasses.fields(vision_embeds):
            val = getattr(vision_embeds, f.name)
            if isinstance(val, torch.Tensor) and val.shape[0] == 1:
                updated[f.name] = val.expand(batch_size, *val.shape[1:])
            elif isinstance(val, (list, tuple)):
                updated[f.name] = type(val)(
                    v.expand(batch_size, *v.shape[1:])
                    if isinstance(v, torch.Tensor) and v.shape[0] == 1 else v
                    for v in val
                )
            else:
                updated[f.name] = val
        return dataclasses.replace(vision_embeds, **updated)

    raise TypeError(f"Unsupported vision_embeds type: {type(vision_embeds)}")


class SAM3BatchEngine:
    def __init__(self, cfg: SAM3Config):
        self.cfg = cfg
        self.device = torch.device(cfg.device)
        self.dtype = getattr(torch, cfg.dtype)

        source, load_kwargs = prepare_model_load(model_id=cfg.model_id)
        print(f"Loading {cfg.model_id} from {source} ...")
        self.processor = Sam3Processor.from_pretrained(cfg.model_id, **load_kwargs)
        self.model = (
            Sam3Model.from_pretrained(cfg.model_id, dtype=self.dtype, **load_kwargs)
            .to(self.device)
            .eval()
        )

        self._text_embeds, self._text_attn = self._encode_classes(cfg.class_prompts)
        self._name_to_idx = {name: i for i, name in enumerate(cfg.class_names)}
        self._frames_since_cache_flush = 0

    def flush_cuda_cache(self) -> None:
        """Return cached CUDA allocations to the driver (slow — use sparingly)."""
        if self.device.type == "cuda":
            torch.cuda.empty_cache()
        self._frames_since_cache_flush = 0

    @torch.no_grad()
    def _encode_classes(self, prompts: List[str]):
        inputs = self.processor(text=prompts, return_tensors="pt", padding=True).to(self.device)
        text_out = self.model.get_text_features(**inputs, return_dict=True)
        return text_out.pooler_output, inputs.attention_mask

    def _indices_for(self, class_names: Sequence[str]) -> List[int]:
        return [self._name_to_idx[n] for n in class_names if n in self._name_to_idx]

    @torch.no_grad()
    def _detect_classes_on_image(
        self,
        image: Image.Image,
        class_names: Sequence[str],
        *,
        for_filter_only: bool = False,
    ) -> List[Detection]:
        """Run SAM3 for a subset of classes on one image (own backbone pass)."""
        names = [n for n in class_names if n in self._name_to_idx]
        if not names:
            return []

        img_inputs = self.processor(images=image, return_tensors="pt").to(self.device)
        vision_embeds = self.model.get_vision_features(pixel_values=img_inputs.pixel_values)
        target_size = img_inputs.get("original_sizes").tolist()
        detections: List[Detection] = []

        for start in range(0, len(names), self.cfg.class_batch_size):
            end = min(start + self.cfg.class_batch_size, len(names))
            chunk = names[start:end]
            idxs = self._indices_for(chunk)
            bsz = len(chunk)
            idx_t = torch.as_tensor(idxs, device=self._text_embeds.device, dtype=torch.long)

            text_embeds = SimpleNamespace(pooler_output=self._text_embeds[idx_t])
            attn_mask = self._text_attn[idx_t]
            vb = _expand_vision_embeds(vision_embeds, bsz)

            outputs = self.model(vision_embeds=vb, text_embeds=text_embeds, attention_mask=attn_mask)
            batch_results = self.processor.post_process_instance_segmentation(
                outputs,
                threshold=self.cfg.post_process_score_threshold,
                mask_threshold=self.cfg.mask_threshold,
                target_sizes=target_size * bsz,
            )

            for name, res in zip(chunk, batch_results):
                score_thresh = self.cfg.score_threshold_for(name)
                for mask, box, score in zip(res["masks"], res["boxes"], res["scores"]):
                    score_f = float(score)
                    if score_f < score_thresh:
                        continue
                    detections.append(Detection(
                        label=name,
                        score=score_f,
                        box_xyxy=[float(v) for v in box],
                        mask=(mask.cpu().numpy().astype(bool) if mask is not None else None),
                        for_filter_only=for_filter_only,
                    ))

            del outputs, vb, batch_results

        del vision_embeds, img_inputs
        return detections

    @torch.no_grad()
    def detect_frame(self, image: Image.Image, frame_name: str) -> FrameResult:
        w, h = image.size
        cfg = self.cfg

        detections: List[Detection] = []

        # --- Pass A: full panorama ---
        # Non-road classes (annotated) + road/unpaved (filter-only).
        full_annotate = list(cfg.full_frame_annotate_classes)
        full_filter = list(cfg.full_frame_filter_only_classes)

        if full_annotate:
            detections.extend(
                self._detect_classes_on_image(image, full_annotate, for_filter_only=False)
            )
        if full_filter:
            detections.extend(
                self._detect_classes_on_image(image, full_filter, for_filter_only=True)
            )

        # --- Pass B: 120° rectilinear front face for road-related classes ---
        surface_geometry: Dict[str, SurfaceGeometry] = {}
        if cfg.road_related_classes:
            fov_kwargs = dict(
                fov_deg=cfg.front_hfov_deg,
                yaw_deg=cfg.front_yaw_deg,
                pitch_deg=cfg.front_pitch_deg,
                out_height=cfg.front_persp_height,
                out_width=cfg.front_persp_width,
            )
            persp, pmap = extract_front_perspective(image, **fov_kwargs)
            fov_dets = self._detect_classes_on_image(
                persp, cfg.road_related_classes, for_filter_only=False
            )

            if cfg.road_geometry.enabled:
                surface_geometry = measure_combined_road_geometry(
                    fov_dets,
                    cfg.road_geometry.measure_labels,
                    cfg.road_geometry,
                    canvas_shape=(persp.height, persp.width),
                )
                surface_geometry = attach_equirect_lines(surface_geometry, pmap)

            for d in fov_dets:
                detections.append(Detection(
                    label=d.label,
                    score=d.score,
                    box_xyxy=remap_box_to_equirect(d.box_xyxy, pmap),
                    mask=remap_mask_to_equirect(d.mask, pmap),
                    for_filter_only=False,
                ))

        gc.collect()
        self._frames_since_cache_flush += 1
        interval = self.cfg.cuda_empty_cache_interval
        if interval > 0 and self._frames_since_cache_flush >= interval:
            self.flush_cuda_cache()

        return FrameResult(
            frame_name=frame_name,
            width=w,
            height=h,
            detections=detections,
            surface_geometry=surface_geometry,
        )
