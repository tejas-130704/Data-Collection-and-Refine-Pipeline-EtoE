"""Tests for perspective ↔ equirect geometry remapping."""

from __future__ import annotations

from parser.geometry_remap import DEFAULT_EQ_SIZE, perspective_line_to_equirect


def test_frame0_line_spans_road_on_equirect():
    persp = [289.0, 579.0, 851.0, 579.0]
    eq = perspective_line_to_equirect(persp, equirect_size=DEFAULT_EQ_SIZE)
    assert eq is not None
    x1, y1, x2, y2 = eq
    assert abs(y1 - y2) < 1.0  # flattened horizontal on panorama
    assert x2 - x1 > 400  # spans most of the road width on equirect
    assert 700 < x1 < 900
    assert 1100 < x2 < 1300
