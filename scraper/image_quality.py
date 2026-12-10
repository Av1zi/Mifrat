"""Shared cover acceptance rules for the downloader and publish check."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

try:
    from scraper.image_pixels import load_pixels, rgb_at
except ImportError:
    from image_pixels import load_pixels, rgb_at  # type: ignore[no-redef]

DARK_COVER_ALLOWLIST = Path(__file__).resolve().parent.parent / "data" / "matching" / "image_dark_ok.json"

# A border pixel is "black" when every channel is under this; a cover is
# black-bordered when at least DARK_SHARE of its sampled border is black.
BLACK_CUTOFF = 40
DARK_SHARE = 0.85


def border_black_share(img: Image.Image) -> float:
    """Share of sampled border pixels (2px frame) that are near-black."""
    rgb = img.convert("RGB")
    width, height = rgb.size
    px = load_pixels(rgb)
    if width < 8 or height < 8:
        # Tiny image: the whole frame is border — sample every pixel instead
        # of reporting a reassuring 0.0 for an all-black 4x4.
        dark = total = 0
        for y in range(height):
            for x in range(width):
                r, g, b = rgb_at(px, x, y)
                total += 1
                if r < BLACK_CUTOFF and g < BLACK_CUTOFF and b < BLACK_CUTOFF:
                    dark += 1
        return dark / total if total else 0.0
    step_x = max(1, width // 100)
    step_y = max(1, height // 100)
    dark = total = 0
    points = [(x, y) for x in range(0, width, step_x) for y in (0, 1, height - 2, height - 1)]
    points += [(x, y) for y in range(0, height, step_y) for x in (0, 1, width - 2, width - 1)]
    for x, y in points:
        r, g, b = rgb_at(px, x, y)
        total += 1
        if r < BLACK_CUTOFF and g < BLACK_CUTOFF and b < BLACK_CUTOFF:
            dark += 1
    return dark / total if total else 0.0


def load_dark_cover_allowlist() -> dict[str, str]:
    # A malformed/hand-edited ledger falls back to empty (like the
    # image_score loaders) instead of crashing the publish check.
    try:
        data = json.loads(DARK_COVER_ALLOWLIST.read_text(encoding="utf-8"))
        covers = data.get("covers") or {}
        return {str(k): str(v) for k, v in covers.items()}
    except (OSError, ValueError, AttributeError, TypeError):
        return {}
