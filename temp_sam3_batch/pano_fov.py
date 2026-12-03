"""Equirectangular panorama ↔ front perspective helpers (120° FOV).

``extract_front_perspective`` builds a true rectilinear (pinhole) front view —
not a center crop of the panorama.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image

try:
    import cv2
except ImportError:  # pragma: no cover
    cv2 = None  # type: ignore


@dataclass(frozen=True)
class PerspectiveMap:
    """Maps a perspective view back onto the source equirectangular frame."""
    equirect_w: int
    equirect_h: int
    persp_w: int
    persp_h: int
    # For each perspective pixel: equirect (x, y). Shape (persp_h, persp_w, 2), float32.
    # Invalid samples are (-1, -1).
    persp_to_equirect: np.ndarray
    yaw_deg: float
    hfov_deg: float


def extract_front_perspective(
    equirect: Image.Image,
    *,
    fov_deg: float = 120.0,
    yaw_deg: float = 0.0,
    pitch_deg: float = 0.0,
    out_height: Optional[int] = None,
    out_width: Optional[int] = None,
    # Back-compat aliases used by engine/config
    hfov_deg: Optional[float] = None,
) -> Tuple[Image.Image, PerspectiveMap]:
    """Extract a rectilinear FRONT VIEW from an equirectangular 360° panorama.

    Defaults match a pure front face:
      - HFOV = VFOV = ``fov_deg`` (120°)
      - ``yaw_deg=0``, ``pitch_deg=0`` → looks straight at panorama center
      - square output: ``out_h = source_h``, ``out_w = out_h``

    This is a pinhole perspective remap, **not** a rectangular center crop
    of width ``source_w * 120/360``.
    """
    if hfov_deg is not None:
        fov_deg = hfov_deg
    if not (0.0 < float(fov_deg) < 180.0):
        raise ValueError(f"fov_deg must be in (0, 180), got {fov_deg}")

    eq = np.asarray(equirect.convert("RGB"), dtype=np.uint8)
    source_h, source_w = eq.shape[:2]

    # 1. Output size — defaults: out_h = source_h, out_w = out_h (square)
    out_h = int(source_h if out_height is None else out_height)
    out_w = int(out_h if out_width is None else out_width)
    if out_h < 1 or out_w < 1:
        raise ValueError(f"invalid output size: {out_w}x{out_h}")

    # 2. Pixel-center grid for the perspective image
    u = np.linspace(0.5, out_w - 0.5, out_w, dtype=np.float64)
    v = np.linspace(0.5, out_h - 0.5, out_h, dtype=np.float64)
    uu, vv = np.meshgrid(u, v)

    # 3. Focal length from FOV (square pixels)
    fov_rad = np.deg2rad(float(fov_deg))
    fx = (out_w / 2.0) / np.tan(fov_rad / 2.0)
    fy = fx

    # 4. Camera rays in pinhole camera space
    #    looking along +Z, image Y positive downward
    x = (uu - out_w / 2.0) / fx
    y = (vv - out_h / 2.0) / fy
    z = np.ones_like(x)
    norm = np.sqrt(x * x + y * y + z * z)
    x = x / norm
    y = y / norm
    z = z / norm

    # 5. Rotate camera direction (yaw around Y, then pitch around X)
    yaw_rad = np.deg2rad(float(yaw_deg))
    pitch_rad = np.deg2rad(float(pitch_deg))
    cy, sy = np.cos(yaw_rad), np.sin(yaw_rad)
    cp, sp = np.cos(pitch_rad), np.sin(pitch_rad)

    # Yaw
    x1 = cy * x + sy * z
    y1 = y
    z1 = -sy * x + cy * z
    # Pitch
    x2 = x1
    y2 = cp * y1 - sp * z1
    z2 = sp * y1 + cp * z1

    # 6. Direction → spherical coords
    #    lon ∈ [−π, π], 0 = forward; lat ∈ [−π/2, π/2], +lat = down in image
    lon = np.arctan2(x2, z2)
    lat = np.arcsin(np.clip(y2, -1.0, 1.0))

    # 7. Sphere → equirectangular pixel coords
    map_x = (lon + np.pi) / (2.0 * np.pi) * source_w
    map_y = (lat + np.pi / 2.0) / np.pi * source_h

    # 8. Sample the panorama
    persp = _sample_equirect(eq, map_x, map_y)

    p2e = np.stack([map_x, map_y], axis=-1).astype(np.float32)
    valid = (
        np.isfinite(map_x)
        & np.isfinite(map_y)
        & (map_y >= 0.0)
        & (map_y < float(source_h))
    )
    p2e[~valid] = -1.0

    pmap = PerspectiveMap(
        equirect_w=source_w,
        equirect_h=source_h,
        persp_w=out_w,
        persp_h=out_h,
        persp_to_equirect=p2e,
        yaw_deg=float(yaw_deg),
        hfov_deg=float(fov_deg),
    )
    return Image.fromarray(persp), pmap


def _sample_equirect(
    image: np.ndarray,
    map_x: np.ndarray,
    map_y: np.ndarray,
) -> np.ndarray:
    """Prefer cv2.remap (INTER_LINEAR, BORDER_WRAP on X); else bilinear fallback."""
    h, w = image.shape[:2]
    mx = map_x.astype(np.float32)
    my = map_y.astype(np.float32)

    if cv2 is not None:
        # Wrap X by mapping into [0, w) ourselves; clamp Y.
        # (BORDER_WRAP only applies to out-of-range src coords; map_x may be
        # slightly outside after float math, so normalize first.)
        mx_w = np.mod(mx, float(w))
        my_c = np.clip(my, 0.0, float(h - 1))
        return cv2.remap(
            image,
            mx_w,
            my_c,
            interpolation=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_WRAP,
        )

    return _bilinear_sample_wrap_x(image, mx, my)


def _bilinear_sample_wrap_x(
    image: np.ndarray,
    map_x: np.ndarray,
    map_y: np.ndarray,
) -> np.ndarray:
    """Bilinear sample: X modular wrap, Y clipped (no OpenCV)."""
    h, w = image.shape[:2]
    x = np.mod(map_x, w)
    y = np.clip(map_y, 0.0, h - 1.001)

    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = (x0 + 1) % w
    y1 = np.clip(y0 + 1, 0, h - 1)

    # Fractional weights use continuous x in [x0, x0+1] before modular index wrap
    fx = x - x0.astype(np.float64)
    fy = y - y0.astype(np.float64)
    wa = (1.0 - fx) * (1.0 - fy)
    wb = fx * (1.0 - fy)
    wc = (1.0 - fx) * fy
    wd = fx * fy

    Ia = image[y0, x0].astype(np.float32)
    Ib = image[y0, x1].astype(np.float32)
    Ic = image[y1, x0].astype(np.float32)
    Id = image[y1, x1].astype(np.float32)
    out = (
        Ia * wa[..., None]
        + Ib * wb[..., None]
        + Ic * wc[..., None]
        + Id * wd[..., None]
    )
    return np.clip(out, 0, 255).astype(np.uint8)


def remap_point_to_equirect(px: float, py: float, pmap: PerspectiveMap) -> Optional[tuple[float, float]]:
    """Map one perspective pixel to equirect coordinates."""
    ix = int(round(px))
    iy = int(round(py))
    if ix < 0 or iy < 0 or ix >= pmap.persp_w or iy >= pmap.persp_h:
        return None
    ex, ey = pmap.persp_to_equirect[iy, ix]
    if ex < 0 or ey < 0:
        return None
    return float(ex), float(ey)


def remap_line_to_equirect(line_xyxy: List[float], pmap: PerspectiveMap) -> Optional[List[float]]:
    """Map a perspective measurement line to equirect [x1, y1, x2, y2]."""
    if len(line_xyxy) != 4:
        return None
    p1 = remap_point_to_equirect(line_xyxy[0], line_xyxy[1], pmap)
    p2 = remap_point_to_equirect(line_xyxy[2], line_xyxy[3], pmap)
    if p1 is None or p2 is None:
        return None
    return [p1[0], p1[1], p2[0], p2[1]]


def remap_box_to_equirect(box_xyxy: List[float], pmap: PerspectiveMap) -> List[float]:
    """Map a perspective-axis-aligned box to an equirect AABB via edge samples."""
    x1, y1, x2, y2 = box_xyxy
    xs = np.linspace(x1, x2, num=16)
    ys = np.linspace(y1, y2, num=16)
    pts = []
    for x in xs:
        pts.append((x, y1))
        pts.append((x, y2))
    for y in ys:
        pts.append((x1, y))
        pts.append((x2, y))

    eq_pts = []
    for px, py in pts:
        ix = int(round(px))
        iy = int(round(py))
        if ix < 0 or iy < 0 or ix >= pmap.persp_w or iy >= pmap.persp_h:
            continue
        ex, ey = pmap.persp_to_equirect[iy, ix]
        if ex < 0 or ey < 0:
            continue
        eq_pts.append((float(ex), float(ey)))

    if not eq_pts:
        return [0.0, 0.0, 0.0, 0.0]

    arr = np.asarray(eq_pts, dtype=np.float32)
    return [
        float(arr[:, 0].min()),
        float(arr[:, 1].min()),
        float(arr[:, 0].max()),
        float(arr[:, 1].max()),
    ]


def remap_mask_to_equirect(mask: Optional[np.ndarray], pmap: PerspectiveMap) -> Optional[np.ndarray]:
    """Scatter a perspective boolean mask onto the equirectangular canvas."""
    if mask is None:
        return None
    if mask.shape[:2] != (pmap.persp_h, pmap.persp_w):
        from PIL import Image as PILImage
        mask_img = PILImage.fromarray(mask.astype(np.uint8) * 255).resize(
            (pmap.persp_w, pmap.persp_h), PILImage.NEAREST
        )
        mask = np.asarray(mask_img) > 127

    out = np.zeros((pmap.equirect_h, pmap.equirect_w), dtype=bool)
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return out

    coords = pmap.persp_to_equirect[ys, xs]
    ex = np.rint(coords[:, 0]).astype(np.int32)
    ey = np.rint(coords[:, 1]).astype(np.int32)
    valid = (ex >= 0) & (ey >= 0) & (ex < pmap.equirect_w) & (ey < pmap.equirect_h)
    out[ey[valid], ex[valid]] = True
    return out
