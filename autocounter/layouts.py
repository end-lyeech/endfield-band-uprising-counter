"""Aspect-ratio layouts for the Band Uprising table reader.

The upstream reader was calibrated for a 1280x720 (16:9) client.  16:10
windows keep the same horizontal positions, while the lower HUD (hand,
played rows, counts and badges) moves down by about 41 pixels at width 1280.
This module applies that layout only while reading a frame.
"""
from __future__ import annotations

from contextlib import contextmanager

from .vendor.wb import glyphs as G
from .vendor.wb.ddz import table as T


def aspect_kind(width: int, height: int) -> str:
    aspect = width / float(height)
    if abs(aspect - 16 / 10) <= 0.035:
        return "16:10"
    if abs(aspect - 16 / 9) <= 0.035:
        return "16:9"
    return "other"


def _shift_positions(mapping, dy):
    return {k: (x, y + dy) for k, (x, y) in mapping.items()}


@contextmanager
def layout_for(width: int, height: int):
    """Temporarily point the vendored reader at the matching layout."""
    kind = aspect_kind(width, height)
    if kind != "16:10":
        # The upstream 1280x720 layout is the default.
        yield kind
        return

    saved = {
        "G_H": G.H,
        "T_H": T.H,
        "HAND": T.HAND,
        "ROWS": T.ROWS,
        "COUNTS": T.COUNTS,
        "CLOCKS": T.CLOCKS,
        "PILLS": T.PILLS,
        "BADGES": T.BADGES,
    }
    dy = 41
    try:
        G.H = 800
        T.H = 800
        T.HAND = (641.3, 36.75, 73.5, 500.5, 28.0, 4.5)
        T.ROWS = {
            seat: (cx, step, width_, top + dy, rank_h, dx)
            for seat, (cx, step, width_, top, rank_h, dx) in T.ROWS.items()
        }
        T.COUNTS = {
            seat: tuple(((ix, iy + dy), number_x) for (ix, iy), number_x in variants)
            for seat, variants in T.COUNTS.items()
        }
        T.CLOCKS = _shift_positions(T.CLOCKS, dy)
        T.PILLS = _shift_positions(T.PILLS, dy)
        T.BADGES = _shift_positions(T.BADGES, dy)
        yield kind
    finally:
        G.H = saved["G_H"]
        T.H = saved["T_H"]
        T.HAND = saved["HAND"]
        T.ROWS = saved["ROWS"]
        T.COUNTS = saved["COUNTS"]
        T.CLOCKS = saved["CLOCKS"]
        T.PILLS = saved["PILLS"]
        T.BADGES = saved["BADGES"]
