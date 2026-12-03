"""Detector: one image in, per-class detections out.

The expensive ViT backbone runs ONCE per image (predictor.set_image). Its feature map is then
reused for all classes at once (predictor.predict), which DART batches through the
encoder-decoder - in chunks of engine.max_classes if there are more classes than that.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .config import ClassSpec, DetectionConfig


@dataclass(frozen=True)
class Detection:
    label: str                    # class key from the config, e.g. "pothole"
    score: float
    box_xyxy: list[float]         # pixel coordinates in the ORIGINAL image


@dataclass
class Timing:
    frames: int = 0
    backbone_s: float = 0.0
    heads_s: float = 0.0

    def summary(self) -> str:
        n = max(self.frames, 1)
        return (f"backbone {self.backbone_s / n * 1000:.0f} ms + classes/NMS "
                f"{self.heads_s / n * 1000:.0f} ms per frame")


def _list(x):
    return x.tolist() if hasattr(x, "tolist") else list(x)


def _sync() -> None:
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.synchronize()
    except ImportError:
        pass


class Detector:
    def __init__(self, cfg: DetectionConfig, predictor):
        """predictor: anything with set_image(image) and predict(state, ...) like DART's.
        Passed in (not created here) so tests can use a fake one."""
        self.cfg = cfg
        self.predictor = predictor
        self.by_prompt: dict[str, ClassSpec] = cfg.by_prompt
        self.timing = Timing()

    def detect(self, image) -> list[Detection]:
        t0 = time.perf_counter()
        state = self.predictor.set_image(image)               # backbone: once per image
        _sync()
        t1 = time.perf_counter()
        res = self.predictor.predict(                          # all classes share that result
            state,
            confidence_threshold=self.cfg.min_threshold,
            nms_threshold=self.cfg.nms_iou,
            per_class_nms=self.cfg.per_class_nms,
        )
        _sync()
        t2 = time.perf_counter()
        self.timing.frames += 1
        self.timing.backbone_s += t1 - t0
        self.timing.heads_s += t2 - t1
        return self._to_detections(res)

    def _to_detections(self, res: dict) -> list[Detection]:
        """Map DART's output back to our class keys and apply each class's own threshold."""
        if res.get("boxes") is None:
            return []
        out = []
        for prompt, score, box in zip(res["class_names"], _list(res["scores"]), _list(res["boxes"])):
            spec = self.by_prompt.get(prompt)
            if spec is None or score < spec.threshold:
                continue
            out.append(Detection(spec.name, float(score), [float(v) for v in box]))
        return out

    def warmup(self, image, runs: int) -> None:
        for _ in range(runs):
            self.detect(image)
        self.timing = Timing()                                 # do not count warm-up


def build_predictor(cfg: DetectionConfig, paths, engines, device: str = "cuda"):
    """Create DART's predictor for this config. Imports torch/DART, so it only runs in the
    detection environment."""
    from sam3.model.sam3_multiclass_fast import Sam3MultiClassPredictorFast, _TRTModelStub

    need = engines.required(cfg) if engines else {}
    text_cache = paths.text_cache(cfg)

    # Fastest start-up: both parts are TensorRT and the text embeddings are cached, so the
    # 3 GB checkpoint does not need to be loaded at all (DART's stub only works at 1008).
    if cfg.backbone == "trt" and cfg.enc_dec == "trt" and text_cache.exists() and cfg.imgsz == 1008:
        model = _TRTModelStub(device=device)
    else:
        from sam3.model_builder import build_sam3_image_model
        model = build_sam3_image_model(device=device, checkpoint_path=str(paths.checkpoint(cfg)),
                                       eval_mode=True)
        if cfg.imgsz != 1008:
            model.backbone.vision_backbone.position_encoding.precompute_for_resolution(cfg.imgsz)

    predictor = Sam3MultiClassPredictorFast(
        model, device=device, resolution=cfg.imgsz, use_fp16=True, presence_threshold=0.05,
        detection_only=True,
        trt_engine_path=str(need["backbone"]) if "backbone" in need else None,
        trt_enc_dec_engine_path=str(need["enc_dec"]) if "enc_dec" in need else None,
        trt_max_classes=cfg.max_classes,
    )
    # Prompts are the class names DART sees. Computes the text embeddings once and saves them.
    predictor.set_classes(cfg.prompts, text_cache=str(text_cache))
    return predictor
