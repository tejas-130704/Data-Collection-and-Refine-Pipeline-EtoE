"""Entry point: process raw frame folder(s) through SAM3 multi-class detection.

Default (no args): batch all survey jobs under ``data/survyed/``.

Single job example::

    python -m sam3_batch.run_folder \\
      --frames data/survyed/VID_20260806_124118_00_003

Batch parent (all VID_* subfolders)::

    python -m sam3_batch.run_folder \\
      --frames data/survyed

Output (default)::

    data/processed/<VID_...>/
      frames/
      <VID_...>.json
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Optional

from tqdm import tqdm

from .bbox_filter_node import BBoxFilterNode
from .config import SAM3Config
from .engine import SAM3BatchEngine
from .filter_node import FilterNode
from .io_utils import (
    class_configuration_payload,
    frame_record,
    list_frame_paths,
    list_survey_job_dirs,
    load_frame,
    resolve_job_output,
    save_annotated_frame,
    save_folder_json,
)


def build_argparser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description=(
            "Run SAM3 detection on raw frame folder(s). "
            "Default: batch all jobs under data/survyed → data/processed."
        )
    )
    p.add_argument(
        "--frames",
        default=None,
        help=(
            "raw frames folder OR parent of VID_* folders "
            "(default: data/survyed — processes every subfolder with images)"
        ),
    )
    p.add_argument(
        "--out",
        default=None,
        help="output root (default: data/processed). Each job → <out>/<VID_name>/",
    )
    p.add_argument("--device", default=None, help="cuda | cpu | mps")
    p.add_argument("--class-batch-size", type=int, default=None)
    p.add_argument(
        "--cuda-empty-cache-interval",
        type=int,
        default=None,
        help="call torch.cuda.empty_cache() every N frames (default: 15; 0 = never)",
    )
    p.add_argument(
        "--no-annotations",
        action="store_true",
        help="skip writing annotated frame images (JSON only)",
    )
    p.add_argument(
        "--no-road-geometry",
        action="store_true",
        help="skip road width / encroachment measurement on surface masks",
    )
    p.add_argument(
        "--y-row",
        type=int,
        default=None,
        help="front-perspective row for road width scan (default: 579)",
    )
    p.add_argument(
        "--meters-per-pixel",
        type=float,
        default=None,
        help="pixel scale for width in meters (default: 0.01316)",
    )
    p.add_argument(
        "--encroachment-threshold",
        type=float,
        default=None,
        help="width below this (m) marks encroachment (default: 2.5)",
    )
    p.add_argument(
        "--filter-type",
        choices=("bbox", "legacy"),
        default="bbox",
        help="filter implementation: 'bbox' (new pure BBox filter without mask/road-length overhead) or 'legacy'",
    )
    p.add_argument(
        "--max-frames",
        type=int,
        default=None,
        help="maximum number of frames to process per job (default: all)",
    )
    return p


def apply_cli_overrides(cfg: SAM3Config, args: argparse.Namespace) -> None:
    cfg.survey_parent_dir = args.frames or cfg.survey_parent_dir
    if args.out:
        cfg.output_dir = args.out
    if args.device:
        cfg.device = args.device
    if args.class_batch_size:
        cfg.class_batch_size = args.class_batch_size
    if args.cuda_empty_cache_interval is not None:
        cfg.cuda_empty_cache_interval = args.cuda_empty_cache_interval
    if args.no_annotations:
        cfg.save_annotations = False
    if args.no_road_geometry:
        cfg.road_geometry.enabled = False
    if args.y_row is not None:
        cfg.road_geometry.y_row = args.y_row
    if args.meters_per_pixel is not None:
        cfg.road_geometry.meters_per_pixel = args.meters_per_pixel
    if args.encroachment_threshold is not None:
        cfg.road_geometry.encroachment_threshold_m = args.encroachment_threshold


def process_job(
    cfg: SAM3Config,
    engine: SAM3BatchEngine,
    filter_node: Any,
    frames_dir: Path,
    max_frames: Optional[int] = None,
) -> tuple[Path, Path, int]:
    """Process one VID_* folder; return job_dir, json_path, frame count."""
    folder_name, job_dir, frames_out, json_path = resolve_job_output(
        str(frames_dir), cfg.output_dir
    )

    frame_paths = list_frame_paths(str(frames_dir), cfg.image_extensions)
    if not frame_paths:
        raise SystemExit(f"No frames found in {frames_dir}")

    if max_frames is not None and max_frames > 0:
        frame_paths = frame_paths[:max_frames]

    palette = filter_node.extended_palette(cfg.class_palette)
    records = []

    if cfg.save_annotations:
        frames_out.mkdir(parents=True, exist_ok=True)

    for path in tqdm(frame_paths, desc=folder_name):
        image = load_frame(path)
        result = engine.detect_frame(image, path.name)
        result = filter_node.filter_frame(result)
        records.append(
            frame_record(
                result,
                road_related_classes=cfg.road_related_classes,
                road_surface_classes=cfg.road_surface_classes,
                road_object_classes=cfg.road_object_classes,
            )
        )

        if cfg.save_annotations:
            save_annotated_frame(
                result,
                image,
                frames_out,
                palette,
                annotation_mask_alpha=cfg.annotation_mask_alpha,
                box_width=cfg.box_width,
                surrounding_box_width=cfg.surrounding_box_width,
                font_size=cfg.font_size,
                surrounding_font_size=cfg.surrounding_font_size,
            )

    save_folder_json(
        folder_name,
        records,
        json_path,
        class_configuration=class_configuration_payload(cfg.classes),
    )
    return job_dir, json_path, len(frame_paths)


def main() -> None:
    args = build_argparser().parse_args()
    cfg = SAM3Config()
    apply_cli_overrides(cfg, args)

    try:
        job_dirs = list_survey_job_dirs(cfg.survey_parent_dir, cfg.image_extensions)
    except (NotADirectoryError, FileNotFoundError) as exc:
        raise SystemExit(str(exc)) from exc

    print(f"Input:       {cfg.survey_parent_dir}")
    print(f"Output:      {cfg.output_dir}")
    print(f"Filter type: {args.filter_type}")
    print(f"Jobs:        {len(job_dirs)}")
    for job in job_dirs:
        print(f"  • {job.name}")

    if args.filter_type == "bbox":
        cfg.road_geometry.enabled = False  # Ignore road length/width calculation
        filter_node = BBoxFilterNode()
        print("Filter: BBoxFilterNode (pure 2D BBox, zero mask overhead, road geometry excised)")
    else:
        filter_node = FilterNode(cfg.filter)
        print("Filter: Legacy FilterNode")

    print(f"Loading SAM3 ({cfg.model_id}) on {cfg.device} ...")
    engine = SAM3BatchEngine(cfg)
    print(f"{len(cfg.class_names)} classes precomputed, decoding {cfg.class_batch_size} at a time.")

    total_frames = 0
    for job_dir_path in job_dirs:
        job_dir, json_path, n_frames = process_job(
            cfg, engine, filter_node, job_dir_path, max_frames=args.max_frames
        )
        total_frames += n_frames
        print(f"Done: {job_dir_path.name} — {n_frames} frames → {job_dir}")
        print(f"  JSON: {json_path}")
        if cfg.save_annotations:
            print(f"  Annotated: {job_dir / 'frames'}")

    engine.flush_cuda_cache()
    print(f"\nAll complete: {len(job_dirs)} job(s), {total_frames} frame(s) total")


if __name__ == "__main__":
    main()
