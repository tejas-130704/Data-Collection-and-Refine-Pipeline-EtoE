"""Road surface width measurement on front-perspective segmentation masks.

Ported from measure_road_length.py — pure geometry, no model inference.
Used by the main pipeline after Pass B (perspective-space masks).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, TYPE_CHECKING

import numpy as np

from .config import RoadGeometryConfig

if TYPE_CHECKING:
    from .pano_fov import PerspectiveMap


@dataclass(frozen=True)
class SurfaceGeometry:
    y_row: int
    line_start_x: Optional[int]
    line_end_x: Optional[int]
    pixel_count: int
    width_m: float
    encroachment: bool
    line_equirect_xyxy: Optional[List[float]] = None

    def line_xyxy(self) -> Optional[List[float]]:
        """Measurement span as [x1, y1, x2, y2] in front-perspective pixels."""
        if self.line_start_x is None or self.line_end_x is None:
            return None
        return [
            float(self.line_start_x),
            float(self.y_row),
            float(self.line_end_x),
            float(self.y_row),
        ]

    def panorama_line_xyxy(self) -> Optional[List[float]]:
        """Measurement span on the equirect canvas (for panorama annotation)."""
        return self.line_equirect_xyxy


def keep_largest_road_segment(road_mask: np.ndarray) -> np.ndarray:
    """Keep only the largest 8-connected foreground segment."""
    road_mask = road_mask.astype(bool)
    if road_mask.size == 0 or not np.any(road_mask):
        return road_mask

    try:
        import cv2

        binary = road_mask.astype(np.uint8)
        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(binary, connectivity=8)
        if num_labels <= 1:
            return np.zeros_like(road_mask, dtype=bool)

        areas = stats[1:, cv2.CC_STAT_AREA]
        largest_label = int(np.argmax(areas) + 1)
        return labels == largest_label
    except ImportError:
        h, w = road_mask.shape
        visited = np.zeros_like(road_mask, dtype=bool)
        best_mask = np.zeros_like(road_mask, dtype=bool)
        best_area = 0
        neighbors = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]

        for y in range(h):
            for x in range(w):
                if not road_mask[y, x] or visited[y, x]:
                    continue
                stack = [(y, x)]
                visited[y, x] = True
                component: List[tuple[int, int]] = []
                while stack:
                    cy, cx = stack.pop()
                    component.append((cy, cx))
                    for dy, dx in neighbors:
                        ny, nx = cy + dy, cx + dx
                        if (
                            0 <= ny < h
                            and 0 <= nx < w
                            and road_mask[ny, nx]
                            and not visited[ny, nx]
                        ):
                            visited[ny, nx] = True
                            stack.append((ny, nx))
                if len(component) > best_area:
                    best_area = len(component)
                    best_mask = np.zeros_like(road_mask, dtype=bool)
                    for cy, cx in component:
                        best_mask[cy, cx] = True
        return best_mask


def count_road_pixels_on_row(
    road_mask: np.ndarray,
    y_row: int,
) -> tuple[int, Optional[int], Optional[int]]:
    """Horizontal span on row Y; gaps between start and end are included."""
    if road_mask.ndim != 2:
        raise ValueError(f"Expected 2D road mask, got shape {road_mask.shape}")

    height, _width = road_mask.shape
    if height == 0:
        return 0, None, None

    y_row = int(np.clip(y_row, 0, height - 1))
    row = road_mask[y_row, :].astype(bool)
    xs = np.flatnonzero(row)
    if xs.size == 0:
        return 0, None, None

    line_start_x = int(xs[0])
    line_end_x = int(xs[-1])
    pixel_count = line_end_x - line_start_x + 1
    return pixel_count, line_start_x, line_end_x


def union_label_masks(
    fov_dets: Sequence[object],
    label: str,
    canvas_shape: tuple[int, int],
) -> np.ndarray:
    """Union all perspective-space instance masks for one label."""
    h, w = canvas_shape
    union = np.zeros((h, w), dtype=bool)
    for det in fov_dets:
        if getattr(det, "label", None) != label:
            continue
        mask = getattr(det, "mask", None)
        if mask is None:
            continue
        m = np.asarray(mask, dtype=bool)
        if m.shape != union.shape:
            continue
        union |= m
    return union


def measure_surface_width(
    mask: np.ndarray,
    *,
    y_row: int,
    meters_per_pixel: float,
    encroachment_threshold_m: float,
) -> SurfaceGeometry:
    """Measure width from a boolean mask; encroachment when width < threshold."""
    cleaned = keep_largest_road_segment(mask)
    pixel_count, line_start_x, line_end_x = count_road_pixels_on_row(cleaned, y_row)
    width_m = float(pixel_count) * float(meters_per_pixel)
    return SurfaceGeometry(
        y_row=y_row,
        line_start_x=line_start_x,
        line_end_x=line_end_x,
        pixel_count=pixel_count,
        width_m=round(width_m, 6),
        encroachment=width_m < encroachment_threshold_m,
    )


def empty_surface_geometry(cfg: RoadGeometryConfig) -> SurfaceGeometry:
    """No road pixels on the measurement row."""
    return SurfaceGeometry(
        y_row=cfg.y_row,
        line_start_x=None,
        line_end_x=None,
        pixel_count=0,
        width_m=0.0,
        encroachment=True,
    )


def union_surface_masks(
    fov_dets: Sequence[object],
    labels: Sequence[str],
    canvas_shape: tuple[int, int],
) -> np.ndarray:
    """Union perspective masks for all surface labels (road + unpaved_road, etc.)."""
    union = np.zeros(canvas_shape, dtype=bool)
    for label in labels:
        union |= union_label_masks(fov_dets, label, canvas_shape)
    return union


def measure_combined_road_geometry(
    fov_dets: Sequence[object],
    labels: Sequence[str],
    cfg: RoadGeometryConfig,
    *,
    canvas_shape: tuple[int, int],
) -> Dict[str, SurfaceGeometry]:
    """Single width at ``cfg.y_row`` on the 120° front face, labelled ``road``.

    Unions ``road`` + ``unpaved_road`` (and any other ``measure_labels``) before
    measuring — one horizontal span on perspective row Y (default 579).
    """
    union = union_surface_masks(fov_dets, labels, canvas_shape)
    if not np.any(union):
        return {"road": empty_surface_geometry(cfg)}
    pixel_count, line_start_x, line_end_x = count_road_pixels_on_row(union, cfg.y_row)
    width_m = float(pixel_count) * float(cfg.meters_per_pixel)
    return {
        "road": SurfaceGeometry(
            y_row=cfg.y_row,
            line_start_x=line_start_x,
            line_end_x=line_end_x,
            pixel_count=pixel_count,
            width_m=round(width_m, 6),
            encroachment=width_m < cfg.encroachment_threshold_m,
        )
    }


def measure_labels_from_perspective_masks(
    fov_dets: Sequence[object],
    labels: Sequence[str],
    cfg: RoadGeometryConfig,
    *,
    canvas_shape: tuple[int, int],
) -> Dict[str, SurfaceGeometry]:
    """Per-label width measurement from Pass B perspective detections."""
    out: Dict[str, SurfaceGeometry] = {}
    for label in labels:
        union = union_label_masks(fov_dets, label, canvas_shape)
        if not np.any(union):
            out[label] = empty_surface_geometry(cfg)
            continue
        out[label] = measure_surface_width(
            union,
            y_row=cfg.y_row,
            meters_per_pixel=cfg.meters_per_pixel,
            encroachment_threshold_m=cfg.encroachment_threshold_m,
        )
    return out


def attach_equirect_lines(
    geometry: Dict[str, SurfaceGeometry],
    pmap: "PerspectiveMap",
) -> Dict[str, SurfaceGeometry]:
    """Remap front-face row-Y lines onto the panorama as perfectly horizontal segments."""
    from .pano_fov import remap_line_to_equirect

    out: Dict[str, SurfaceGeometry] = {}
    for label, geom in geometry.items():
        persp_line = geom.line_xyxy()
        if persp_line is None:
            out[label] = geom
            continue
        eq_line = remap_line_to_equirect(persp_line, pmap)
        if eq_line is not None:
            x1, y1, x2, y2 = eq_line
            y = int(round((y1 + y2) / 2.0))
            xa, xb = sorted((x1, x2))
            eq_line = [float(xa), float(y), float(xb), float(y)]
        out[label] = replace(geom, line_equirect_xyxy=eq_line)
    return out
