"""Draw per-frame annotations on the equirectangular panorama.

All detection boxes (surrounding + road-related) use equirect ``box_xyxy``
coordinates. A single combined **road** width line (road ∪ unpaved masks,
measured at front-face row Y=579) is drawn as one horizontal segment on the
panorama.
"""

from __future__ import annotations

from typing import Mapping, Tuple

from PIL import Image, ImageDraw, ImageFont

from .engine import FrameResult

RGB = Tuple[int, int, int]

_FONT_CACHE: dict[int, ImageFont.ImageFont] = {}

_ROAD_WIDTH_LINE_COLOR: RGB = (255, 215, 0)  # gold


def _load_font(size: int = 16) -> ImageFont.ImageFont:
    cached = _FONT_CACHE.get(size)
    if cached is not None:
        return cached
    for path in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ):
        try:
            font = ImageFont.truetype(path, size=size)
            _FONT_CACHE[size] = font
            return font
        except OSError:
            continue
    font = ImageFont.load_default()
    _FONT_CACHE[size] = font
    return font


def _clamp_box(box, w: int, h: int) -> tuple[int, int, int, int] | None:
    """Return a valid integer xyxy inside the image, or None if degenerate."""
    x1, y1, x2, y2 = [int(round(v)) for v in box]
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    x1 = max(0, min(x1, w - 1))
    x2 = max(0, min(x2, w - 1))
    y1 = max(0, min(y1, h - 1))
    y2 = max(0, min(y2, h - 1))
    if x2 <= x1 and y2 <= y1:
        return None
    return x1, y1, x2, y2


def _draw_road_width_line(
    draw: ImageDraw.ImageDraw,
    result: FrameResult,
    font: ImageFont.ImageFont,
    w: int,
    h: int,
) -> None:
    """One horizontal line labelled ``road`` (combined road + unpaved width)."""
    geom = result.surface_geometry.get("road")
    if geom is None:
        return

    line = geom.panorama_line_xyxy()
    if line is None:
        return

    x1, y1, x2, y2 = line
    y = int(round((y1 + y2) / 2.0))
    x1, x2 = int(round(min(x1, x2))), int(round(max(x1, x2)))
    if x2 <= x1:
        return

    x1 = max(0, min(x1, w - 1))
    x2 = max(0, min(x2, w - 1))
    y = max(0, min(y, h - 1))
    if x2 <= x1:
        return

    color = _ROAD_WIDTH_LINE_COLOR
    draw.line((x1, y, x2, y), fill=color, width=4)

    caption = f"road {geom.width_m:.2f}m"
    if geom.encroachment:
        caption += " ENC"
    tx = x1
    ty = max(0, y - 18)
    text_bbox = draw.textbbox((0, 0), caption, font=font)
    tw = text_bbox[2] - text_bbox[0]
    th = text_bbox[3] - text_bbox[1]
    draw.rectangle([tx, ty, tx + tw + 4, ty + th + 4], fill=color)
    draw.text((tx + 2, ty + 2), caption, fill=(0, 0, 0), font=font)


DEFAULT_ROAD_CLASSES = {"road", "unpaved_road", "pothole", "manhole", "cracks"}


def annotate_frame(
    image: Image.Image,
    result: FrameResult,
    class_palette: Mapping[str, RGB],
    *,
    mask_alpha: float = 0.45,  # unused — masks are not drawn
    box_width: int = 3,
    surrounding_box_width: int = 2,
    road_classes: Iterable[str] | None = None,
    font_size: int | None = None,
    surrounding_font_size: int | None = None,
) -> Image.Image:
    """Draw bboxes + labels on the full panorama (all classes, equirect coords).
    
    Surrounding classes use medium outline (``surrounding_box_width``, default 2px)
    and balanced font (size 12) for clear visibility without clutter.
    """
    del mask_alpha
    annotated = image.convert("RGB")
    w, h = annotated.size
    draw = ImageDraw.Draw(annotated)

    # Standard font for road defects/objects; balanced font for surrounding classes
    fsize_road = font_size if font_size is not None else max(15, min(w, h) // 70)
    fsize_surr = surrounding_font_size if surrounding_font_size is not None else max(12, min(w, h) // 85)

    font_road = _load_font(size=fsize_road)
    font_surrounding = _load_font(size=fsize_surr)

    road_set = set(road_classes) if road_classes is not None else DEFAULT_ROAD_CLASSES

    for det in result.detections:
        if det.for_filter_only:
            continue
        clamped = _clamp_box(det.box_xyxy, w, h)
        if clamped is None:
            continue
        x1, y1, x2, y2 = clamped

        color = class_palette.get(det.label, (255, 64, 64))
        caption = f"{det.label} {det.score:.2f}"

        is_road = det.label in road_set

        # Surrounding classes use 2px outline and 12px font; road classes use 3px and 15px
        bw = box_width if is_road else surrounding_box_width
        font = font_road if is_road else font_surrounding
        pad = 2

        draw.rectangle([x1, y1, x2, y2], outline=color, width=bw)

        text_bbox = draw.textbbox((0, 0), caption, font=font)
        tw, th = text_bbox[2] - text_bbox[0], text_bbox[3] - text_bbox[1]
        ty = y1 - th - 2 * pad if y1 - th - 2 * pad >= 0 else y1 + 1
        tx = max(0, min(x1, w - tw - 2 * pad - 1))
        draw.rectangle([tx, ty, tx + tw + 2 * pad, ty + th + 2 * pad], fill=color)
        draw.text((tx + pad, ty + pad), caption, fill=(255, 255, 255), font=font)

    _draw_road_width_line(draw, result, font_road, w, h)
    return annotated
