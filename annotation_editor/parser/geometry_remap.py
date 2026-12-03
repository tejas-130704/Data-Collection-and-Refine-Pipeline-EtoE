"""
Remap road.geometry lines from front-perspective space to equirectangular canvas.

Struct2 JSON stores line_xyxy in the 120° front-perspective coordinate system
(same as sam3_batch Pass B). Annotated panorama frames are equirectangular —
lines must be remapped before drawing (see sam3_batch/annotate.py).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image

from .pano_fov import (
    PerspectiveMap,
    extract_front_perspective,
    remap_line_to_equirect,
)

DEFAULT_FOV_DEG = 120.0
DEFAULT_EQ_SIZE = (1920, 960)


def _image_size(image_path: Optional[str]) -> Tuple[int, int]:
    if image_path:
        path = Path(image_path)
        if path.is_file():
            img = cv2.imread(str(path))
            if img is not None:
                h, w = img.shape[:2]
                return w, h
    return DEFAULT_EQ_SIZE


@lru_cache(maxsize=8)
def _perspective_map_for_size(equirect_w: int, equirect_h: int, fov_deg: float) -> PerspectiveMap:
    dummy = Image.new("RGB", (equirect_w, equirect_h))
    _, pmap = extract_front_perspective(dummy, fov_deg=fov_deg)
    return pmap


def perspective_line_to_equirect(
    line_xyxy: List[float],
    image_path: Optional[str] = None,
    *,
    equirect_size: Optional[Tuple[int, int]] = None,
    fov_deg: float = DEFAULT_FOV_DEG,
) -> Optional[List[float]]:
    """
    Map a perspective measurement line to a horizontal equirect segment.
    Matches sam3_batch.road_geometry.attach_equirect_lines flattening.
    """
    if not line_xyxy or len(line_xyxy) < 4:
        return None

    if equirect_size is not None:
        w, h = equirect_size
    else:
        w, h = _image_size(image_path)

    pmap = _perspective_map_for_size(w, h, fov_deg)
    eq_line = remap_line_to_equirect([float(v) for v in line_xyxy], pmap)
    if eq_line is None:
        return None

    x1, y1, x2, y2 = eq_line
    y = int(round((y1 + y2) / 2.0))
    xa, xb = sorted((float(x1), float(x2)))
    if xb <= xa:
        return None
    return [xa, float(y), xb, float(y)]


def equirect_line_to_perspective(
    line_xyxy: List[float],
    image_path: Optional[str] = None,
    *,
    equirect_size: Optional[Tuple[int, int]] = None,
    fov_deg: float = DEFAULT_FOV_DEG,
) -> Optional[List[float]]:
    """Inverse-map an equirect line back to perspective (for cache/export)."""
    if not line_xyxy or len(line_xyxy) < 4:
        return None

    if equirect_size is not None:
        w, h = equirect_size
    else:
        w, h = _image_size(image_path)

    pmap = _perspective_map_for_size(w, h, fov_deg)
    p1 = _nearest_perspective_point(line_xyxy[0], line_xyxy[1], pmap)
    p2 = _nearest_perspective_point(line_xyxy[2], line_xyxy[3], pmap)
    if p1 is None or p2 is None:
        return None

    y = int(round((p1[1] + p2[1]) / 2.0))
    xa, xb = sorted((p1[0], p2[0]))
    return [float(xa), float(y), float(xb), float(y)]


def _nearest_perspective_point(ex: float, ey: float, pmap: PerspectiveMap) -> Optional[Tuple[float, float]]:
    coords = pmap.persp_to_equirect
    valid = coords[:, :, 0] >= 0
    if not np.any(valid):
        return None
    diff = coords - np.array([ex, ey], dtype=np.float32)
    dist = np.sum(diff * diff, axis=-1)
    dist[~valid] = np.inf
    iy, ix = np.unravel_index(int(np.argmin(dist)), dist.shape)
    return float(ix), float(iy)
