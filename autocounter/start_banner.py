"""Detect the bright full-width 「对局开始」 splash without OCR.

While that banner is shown the whole table is dimmed and the table reader
cannot read hands, badges or bottom cards.  The banner is therefore the
earliest reliable start signal; the normal table reader takes over as soon as
the banner disappears.
"""
from __future__ import annotations


def start_banner_bounds(image) -> tuple[int, int] | None:
    """Return original-image (top, bottom) rows of the banner band, if present."""
    if image is None or getattr(image, "size", 0) == 0:
        return None
    import cv2
    import numpy as np

    height, width = image.shape[:2]
    if width < 640 or height < 360:
        return None
    small = cv2.resize(
        image,
        (1280, max(1, int(round(height * 1280.0 / width)))),
        interpolation=cv2.INTER_AREA,
    )
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    screen_h = gray.shape[0]
    y0, y1 = int(screen_h * 0.30), int(screen_h * 0.62)
    if y1 <= y0:
        return None
    rows = gray[y0:y1]
    bright_fraction = (rows > 170).mean(axis=1)
    # The real banner spans almost the whole width for ~13% of screen height.
    # A whole bright row is rare on a normal dark table (bright hands are
    # much lower on the screen and only cover part of the width).
    needed = max(24, int(screen_h * 0.055))
    run = longest = 0
    best_start = best_end = 0
    for index, fraction in enumerate(bright_fraction):
        if fraction >= 0.35:
            run += 1
            if run > longest:
                longest = run
                best_start = index + 1 - run
                best_end = index + 1
        else:
            run = 0
    if longest < needed:
        return None
    top = int(round((y0 + best_start) * height / screen_h))
    bottom = int(round((y0 + best_end) * height / screen_h))
    return top, bottom


def looks_like_start_banner(image) -> bool:
    """True for the wide bright mid-screen band shown before a deal begins."""
    return start_banner_bounds(image) is not None
