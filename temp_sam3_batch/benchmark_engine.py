"""SAM3 detection-only benchmark
===============================

Uses ONLY the detection part of SAM3BatchEngine (model + text embeddings +
the `_detect_classes_on_image` logic). No panorama FOV pass, no road geometry,
no filter node, no JSON/annotation pipeline in the timed path.

Classes: person, car, bicycle, dog  (override with --classes)

Per-image timing is split into the same stages as the reference DART log so
the numbers can be compared directly:

    preprocess  : HF processor (PIL -> resized/normalised tensor -> GPU)
    backbone    : vision encoder forward                (DART: "Backbone forward")
    decode      : text-conditioned decoder, all prompts (DART: "Prediction")
    postprocess : sigmoid / threshold / box scaling / .cpu()
    total       : wall-clock of the whole detect call

Examples
--------
    # single image, 30 timed runs after 5 warm-up runs (like-for-like with DART)
    python -m sam3_batch.benchmark_engine --image frame_000277.webp

    # a folder of frames, one pass each
    python -m sam3_batch.benchmark_engine --frames ./frames --repeat 1

    # include mask (segmentation) cost too
    python -m sam3_batch.benchmark_engine --image frame_000277.webp --with-masks
"""

from __future__ import annotations

import argparse
import csv
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List, Optional, Sequence

import numpy as np
import torch
from PIL import Image

from .config import ClassSpec, RoadGeometryConfig, SAM3Config
from .engine import Detection, SAM3BatchEngine, _expand_vision_embeds

DEFAULT_CLASSES = ["person", "car", "bicycle", "dog"]
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}

COLORS = {
    "person": (255, 80, 80),
    "car": (80, 220, 80),
    "bicycle": (80, 150, 255),
    "dog": (255, 200, 50),
}

# Reference numbers copied from the DART `demo_multiclass.py --fast
# --detection-only` log (1920x960 frame, 4 classes). Override on the CLI.
REF = {
    "backbone_fwd_ms": 142.7,     # "Backbone forward"
    "predict_ms": 141.8,          # "Prediction took"
    "total_ms": 484.8,            # "Total time" (single cold run)
}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def sync(device: torch.device) -> None:
    if device.type == "cuda":
        torch.cuda.synchronize(device)


def now() -> float:
    return time.perf_counter()


@dataclass
class StageTimes:
    preprocess: float = 0.0
    backbone: float = 0.0
    decode: float = 0.0
    postprocess: float = 0.0
    total: float = 0.0


@dataclass
class RunRecord:
    image: str
    iteration: int
    load_ms: float
    times: StageTimes
    n_det: int
    per_class: Dict[str, int] = field(default_factory=dict)


def build_config(classes: Sequence[str], score_thr: float, dtype: str,
                 device: str) -> SAM3Config:
    """SAM3Config trimmed to detection of `classes` only."""
    cfg = SAM3Config(
        device=device,
        dtype=dtype,
        classes={c: ClassSpec(c, score_thr, COLORS.get(c, (255, 255, 255)))
                 for c in classes},
        road_related_classes=[],
        road_surface_classes=[],
        road_object_classes=[],
        full_frame_filter_only_classes=[],
        class_batch_size=len(classes),      # all prompts in ONE decoder pass
        cuda_empty_cache_interval=0,        # no cache flush inside timed loop
        save_annotations=False,
    )
    cfg.road_geometry = RoadGeometryConfig(enabled=False)
    return cfg


# --------------------------------------------------------------------------- #
# timed detection (mirrors SAM3BatchEngine._detect_classes_on_image)
# --------------------------------------------------------------------------- #
@torch.no_grad()
def timed_detect(
    engine: SAM3BatchEngine,
    image: Image.Image,
    class_names: Sequence[str],
    *,
    with_masks: bool = False,
):
    """Same computation as `engine._detect_classes_on_image`, with a
    synchronised timer around every stage.

    with_masks=False -> boxes/scores only (comparable to DART --detection-only)
    with_masks=True  -> engine's full post_process_instance_segmentation path
                        incl. mask upsampling + GPU->CPU copy of every mask
    """
    cfg, dev = engine.cfg, engine.device
    names = [n for n in class_names if n in engine._name_to_idx]
    t = StageTimes()
    if not names:
        return [], t

    # ---- preprocess (CPU resize/normalise + H2D) -------------------------
    sync(dev)
    t0 = now()
    inputs = engine.processor(images=image, return_tensors="pt").to(dev)
    pixel_values = inputs.pixel_values.to(engine.dtype)
    target_size = inputs.get("original_sizes").tolist()      # [[H, W]]
    sync(dev)
    t1 = now()

    # ---- backbone ----------------------------------------------------------
    vision_embeds = engine.model.get_vision_features(pixel_values=pixel_values)
    sync(dev)
    t2 = now()

    detections: List[Detection] = []
    decode_s = 0.0
    post_s = 0.0
    bs = max(1, cfg.class_batch_size)
    floor = cfg.post_process_score_threshold

    for start in range(0, len(names), bs):
        chunk = names[start:start + bs]
        idxs = engine._indices_for(chunk)
        bsz = len(chunk)
        idx_t = torch.as_tensor(idxs, device=engine._text_embeds.device, dtype=torch.long)

        # ---- decode --------------------------------------------------------
        d0 = now()
        text_embeds = SimpleNamespace(pooler_output=engine._text_embeds[idx_t])
        attn_mask = engine._text_attn[idx_t]
        vb = _expand_vision_embeds(vision_embeds, bsz)
        outputs = engine.model(vision_embeds=vb, text_embeds=text_embeds,
                               attention_mask=attn_mask)
        sync(dev)
        d1 = now()
        decode_s += d1 - d0

        # ---- postprocess ---------------------------------------------------
        if with_masks:
            results = engine.processor.post_process_instance_segmentation(
                outputs,
                threshold=floor,
                mask_threshold=cfg.mask_threshold,
                target_sizes=target_size * bsz,
            )
            for name, res in zip(chunk, results):
                thr = cfg.score_threshold_for(name)
                for mask, box, score in zip(res["masks"], res["boxes"], res["scores"]):
                    s = float(score)
                    if s < thr:
                        continue
                    detections.append(Detection(
                        label=name, score=s,
                        box_xyxy=[float(v) for v in box],
                        mask=mask.cpu().numpy().astype(bool),
                    ))
            del results
        else:
            # Boxes only: skips mask sigmoid + bilinear upsample + mask D2H.
            # Same scoring rule as HF post_process_instance_segmentation:
            # sigmoid(pred_logits) * sigmoid(presence_logits), boxes are
            # normalised xyxy scaled to the original (W, H).
            scores = outputs.pred_logits.float().sigmoid()           # (B, Q)
            presence = getattr(outputs, "presence_logits", None)
            if presence is not None:
                scores = scores * presence.float().sigmoid()
            boxes = outputs.pred_boxes.float()                        # (B, Q, 4)
            h, w = target_size[0]
            boxes = boxes * boxes.new_tensor([w, h, w, h])
            keep = scores > floor
            # one device->host transfer for the whole chunk
            scores_c, boxes_c, keep_c = scores.cpu(), boxes.cpu(), keep.cpu()
            for b, name in enumerate(chunk):
                thr = cfg.score_threshold_for(name)
                k = keep_c[b]
                for s, box in zip(scores_c[b][k].tolist(), boxes_c[b][k].tolist()):
                    if s < thr:
                        continue
                    detections.append(Detection(label=name, score=s, box_xyxy=box))
        sync(dev)
        post_s += now() - d1
        del outputs, vb

    del vision_embeds, inputs, pixel_values
    t_end = now()

    t.preprocess = (t1 - t0) * 1000
    t.backbone = (t2 - t1) * 1000
    t.decode = decode_s * 1000
    t.postprocess = post_s * 1000
    t.total = (t_end - t0) * 1000
    return detections, t


# --------------------------------------------------------------------------- #
# optional annotation (outside the timed path)
# --------------------------------------------------------------------------- #
def annotate(image: Image.Image, dets: Sequence[Detection], out_path: Path) -> None:
    import cv2

    canvas = np.array(image.convert("RGB"))
    for d in dets:
        color = COLORS.get(d.label, (255, 255, 255))
        if d.mask is not None:
            m = np.asarray(d.mask).squeeze().astype(bool)
            if m.shape == canvas.shape[:2]:
                canvas[m] = (canvas[m] * 0.45 + np.array(color) * 0.55).astype(np.uint8)
        x1, y1, x2, y2 = map(int, d.box_xyxy)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)
        cv2.putText(canvas, f"{d.label} {d.score:.2f}", (x1, max(y1 - 8, 15)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2, cv2.LINE_AA)
    cv2.imwrite(str(out_path), cv2.cvtColor(canvas, cv2.COLOR_RGB2BGR))


# --------------------------------------------------------------------------- #
# stats / reporting
# --------------------------------------------------------------------------- #
def summarize(values: List[float]) -> Dict[str, float]:
    arr = np.asarray(values, dtype=np.float64)
    return {
        "mean": float(arr.mean()),
        "median": float(np.median(arr)),
        "std": float(arr.std(ddof=1)) if len(arr) > 1 else 0.0,
        "min": float(arr.min()),
        "p95": float(np.percentile(arr, 95)),
        "max": float(arr.max()),
    }


def collect_images(args) -> List[Path]:
    if args.image:
        p = Path(args.image).expanduser().resolve()
        if not p.is_file():
            raise SystemExit(f"Image not found: {p}")
        return [p]
    d = Path(args.frames).expanduser().resolve()
    if not d.is_dir():
        raise SystemExit(f"Frames directory not found: {d}")
    imgs = sorted(p for p in d.rglob("*")
                  if p.is_file() and p.suffix.lower() in IMAGE_EXTENSIONS)
    if args.max_frames > 0:
        imgs = imgs[:args.max_frames]
    if not imgs:
        raise SystemExit(f"No images found under {d}")
    return imgs


def print_report(records: List[RunRecord], args, gpu_name: str, model_load_ms: float,
                 text_ms: float, cold: StageTimes) -> Dict:
    stages = ["preprocess", "backbone", "decode", "postprocess", "total"]
    stats = {s: summarize([getattr(r.times, s) for r in records]) for s in stages}
    load_stats = summarize([r.load_ms for r in records])
    n_det = [r.n_det for r in records]

    line = "=" * 78
    mode = "boxes + masks" if args.with_masks else "boxes only"
    print(f"\n{line}\nSAM3 DETECTION BENCHMARK  ({mode})\n{line}")
    print(f"GPU              : {gpu_name}")
    print(f"dtype            : {args.dtype}")
    print(f"Classes          : {', '.join(args.classes)}   (thr={args.score_threshold})")
    print(f"Timed runs       : {len(records)}   (warm-up discarded: {args.warmup})")
    print(f"Model load       : {model_load_ms:.1f} ms")
    print(f"Text encoding    : {text_ms:.1f} ms  (one-time, all prompts)")
    print(f"Detections/image : mean {np.mean(n_det):.1f}  (min {min(n_det)}, max {max(n_det)})")

    print(f"\n{'stage (ms)':<14}{'mean':>9}{'median':>9}{'std':>8}{'min':>9}{'p95':>9}{'max':>9}")
    print("-" * 67)
    for s in stages:
        v = stats[s]
        print(f"{s:<14}{v['mean']:>9.1f}{v['median']:>9.1f}{v['std']:>8.1f}"
              f"{v['min']:>9.1f}{v['p95']:>9.1f}{v['max']:>9.1f}")
    print(f"\nSteady-state throughput : {1000 / stats['total']['mean']:.2f} FPS (mean) / "
          f"{1000 / stats['total']['median']:.2f} FPS (median)")
    print(f"Image decode (not timed): {load_stats['mean']:.1f} ms mean")

    # ---- comparison with DART reference ------------------------------------
    ref_fwd, ref_pred, ref_total = (args.ref_backbone_fwd_ms, args.ref_predict_ms,
                                    args.ref_total_ms)
    mine_core = stats["backbone"]["mean"] + stats["decode"]["mean"]

    print(f"\n{line}\nCOMPARISON vs DART reference (--fast --detection-only)\n{line}")
    print(f"{'metric':<36}{'DART':>9}{'this':>9}{'speed-up':>11}")
    print("-" * 65)

    def row(name, ref, mine):
        print(f"{name:<36}{ref:>9.1f}{mine:>9.1f}{ref / mine:>10.2f}x")

    row("backbone fwd (ms)", ref_fwd, stats["backbone"]["mean"])
    row("decoder / prediction (ms)", ref_pred, stats["decode"]["mean"])
    row("backbone + decoder, steady (ms)", ref_fwd + ref_pred, mine_core)
    row("end-to-end, cold 1st call (ms)", ref_total, cold.total)
    row("end-to-end, steady (ms)", ref_total, stats["total"]["mean"])
    print("-" * 65)
    print("Note: DART's 484.8 ms is a single cold run (its 343 ms 'backbone encoding'\n"
          "is ~200 ms above its own 142.7 ms 'backbone forward' breakdown). The fairest\n"
          "rows are 'backbone + decoder, steady' and 'cold 1st call' vs DART's total.")

    return {
        "gpu": gpu_name,
        "dtype": args.dtype,
        "classes": args.classes,
        "score_threshold": args.score_threshold,
        "with_masks": args.with_masks,
        "model_load_ms": model_load_ms,
        "text_encode_ms": text_ms,
        "timed_runs": len(records),
        "warmup_runs": args.warmup,
        "cold_first_call_ms": cold.total,
        "stats_ms": stats,
        "image_decode_ms": load_stats,
        "mean_detections": float(np.mean(n_det)),
        "reference": {"backbone_fwd_ms": ref_fwd, "predict_ms": ref_pred,
                      "total_ms": ref_total},
    }


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> None:
    ap = argparse.ArgumentParser(description="SAM3 detection-only benchmark")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--image", help="single image to benchmark repeatedly")
    src.add_argument("--frames", help="directory of images")
    ap.add_argument("--classes", nargs="+", default=DEFAULT_CLASSES)
    ap.add_argument("--score-threshold", type=float, default=0.5)
    ap.add_argument("--dtype", default="float16",
                    choices=["float16", "bfloat16", "float32"],
                    help="float16 matches DART --fast (engine default is bfloat16)")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--warmup", type=int, default=5, help="untimed warm-up runs")
    ap.add_argument("--repeat", type=int, default=30,
                    help="timed passes over the image list (use 1 for a frame folder)")
    ap.add_argument("--max-frames", type=int, default=0)
    ap.add_argument("--with-masks", action="store_true",
                    help="also compute/transfer instance masks "
                         "(slower; not part of DART --detection-only)")
    ap.add_argument("--out", default="benchmark_out")
    ap.add_argument("--save-annotated", action="store_true",
                    help="save one annotated image per input (outside timing)")
    ap.add_argument("--ref-backbone-fwd-ms", type=float, default=REF["backbone_fwd_ms"])
    ap.add_argument("--ref-predict-ms", type=float, default=REF["predict_ms"])
    ap.add_argument("--ref-total-ms", type=float, default=REF["total_ms"])
    args = ap.parse_args()

    if args.device == "cuda" and not torch.cuda.is_available():
        raise SystemExit("CUDA requested but not available (use --device cpu)")

    images = collect_images(args)
    out_dir = Path(args.out).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg = build_config(args.classes, args.score_threshold, args.dtype, args.device)

    print(f"Loading SAM3 ({args.dtype}) on {args.device} ...")
    t0 = now()
    engine = SAM3BatchEngine(cfg)
    sync(engine.device)
    model_load_ms = (now() - t0) * 1000

    # text encoding: engine encoded once in __init__; time a warm repeat call
    engine._encode_classes(cfg.class_prompts)
    sync(engine.device)
    t0 = now()
    engine._encode_classes(cfg.class_prompts)
    sync(engine.device)
    text_ms = (now() - t0) * 1000

    gpu_name = (torch.cuda.get_device_name(engine.device)
                if engine.device.type == "cuda" else "cpu")
    print(f"GPU: {gpu_name} | images: {len(images)} | classes: {args.classes}\n")

    # decode all images up-front so disk/decode never leaks into inference timing
    loaded = []
    for p in images:
        l0 = now()
        with Image.open(p) as im:
            img = im.convert("RGB")
        loaded.append((p, img, (now() - l0) * 1000))

    # ---- cold first call (what a one-shot CLI run, like DART's log, sees) ----
    _, img0, _ = loaded[0]
    _, cold = timed_detect(engine, img0, args.classes, with_masks=args.with_masks)
    print(f"cold first call : {cold.total:.1f} ms  (preprocess {cold.preprocess:.1f} | "
          f"backbone {cold.backbone:.1f} | decode {cold.decode:.1f} | "
          f"post {cold.postprocess:.1f})")

    # ---- warm-up (discarded) ---------------------------------------------------
    for _ in range(args.warmup):
        timed_detect(engine, img0, args.classes, with_masks=args.with_masks)

    # ---- timed loop ----------------------------------------------------------------
    print(f"\n{'image':<28}{'it':>4}{'prep':>8}{'bbone':>8}{'decode':>8}"
          f"{'post':>8}{'total':>9}{'dets':>6}")
    print("-" * 79)
    records: List[RunRecord] = []
    last_dets: Dict[str, List[Detection]] = {}
    for it in range(args.repeat):
        for p, img, load_ms in loaded:
            dets, tm = timed_detect(engine, img, args.classes, with_masks=args.with_masks)
            per_class = {c: sum(1 for d in dets if d.label == c) for c in args.classes}
            records.append(RunRecord(p.name, it, load_ms, tm, len(dets), per_class))
            last_dets[p.name] = dets
            if len(loaded) > 1 or it < 5 or it == args.repeat - 1:
                print(f"{p.name[:27]:<28}{it:>4}{tm.preprocess:>8.1f}{tm.backbone:>8.1f}"
                      f"{tm.decode:>8.1f}{tm.postprocess:>8.1f}{tm.total:>9.1f}{len(dets):>6}")

    summary = print_report(records, args, gpu_name, model_load_ms, text_ms, cold)

    # ---- detections of the first image (sanity check against DART's list) ----------
    first = loaded[0][0].name
    print(f"\nDetections for {first} (last timed run):")
    for i, d in enumerate(sorted(last_dets[first], key=lambda d: -d.score)):
        x1, y1, x2, y2 = (int(v) for v in d.box_xyxy)
        print(f"  [{i}] {d.label:<10} score={d.score:.3f}  box=[{x1},{y1},{x2},{y2}]")

    # ---- artefacts -------------------------------------------------------------------
    csv_path = out_dir / "benchmark_runs.csv"
    with open(csv_path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["image", "iteration", "load_ms", "preprocess_ms", "backbone_ms",
                    "decode_ms", "postprocess_ms", "total_ms", "n_detections"]
                   + [f"n_{c}" for c in args.classes])
        for r in records:
            w.writerow([r.image, r.iteration, f"{r.load_ms:.2f}",
                        f"{r.times.preprocess:.2f}", f"{r.times.backbone:.2f}",
                        f"{r.times.decode:.2f}", f"{r.times.postprocess:.2f}",
                        f"{r.times.total:.2f}", r.n_det]
                       + [r.per_class.get(c, 0) for c in args.classes])
    json_path = out_dir / "benchmark_summary.json"
    json_path.write_text(json.dumps(summary, indent=2))

    if args.save_annotated:
        for p, img, _ in loaded:
            annotate(img, last_dets[p.name], out_dir / f"{p.stem}_annotated.jpg")

    print(f"\nSaved: {csv_path}\n       {json_path}")


if __name__ == "__main__":
    main()