"""Finds horizontal contrast edges in captured screen pixels.

An "edge" is a row where luminance jumps by GRADIENT_MIN or more between two
adjacent pixel rows -- window borders, toolbars, dividers, tops of images.
Body text mostly fails the coverage test (its top line is jagged, so no
single row clears LANDING_COVERAGE across the pet's width), which is what
keeps the pet from treating every paragraph as a staircase.

The heavy lifting (vertical difference + threshold) is two Pillow C ops; the
rest is byte scans over strips a few dozen rows tall, well under a
millisecond at the sizes the pet requests.

Even though the pet is always on top, it can't pollute its own scans:
KWin's ScreenShot2 excludes the calling process's windows from the capture
(verified empirically on Plasma 6.7 -- a window shown by the capturing
process is simply absent from the pixels). So the strip under the pet shows
the actual content it stands on, and track_support() can check the columns
directly beneath its feet.
"""

from PIL import Image, ImageChops

GRADIENT_MIN = 30  # 0-255 luminance jump for a pixel to count as an edge
LANDING_COVERAGE = 0.6  # fraction of strip columns that must agree to land on a row
SUPPORT_COVERAGE = 0.5  # fraction of the pet's feet that must still be on the edge
ROW_TOLERANCE = 8  # px a tracked surface may drift per rescan (scroll-riding)
GAP_TOLERANCE = 4  # px of missing edge tolerated when walking out an extent

# QImage::Format -> Pillow raw mode; 4=RGB32, 5=ARGB32, 6=ARGB32_Premultiplied.
# All little-endian BGRA byte order; alpha is 255 for screen content, so
# premultiplied vs not makes no difference and we read them all the same way.
_SUPPORTED_QIMAGE_FORMATS = (4, 5, 6)


def edges_from_capture(meta):
    """KWin capture dict -> (width, rows, bytes) binary edge map, or None.

    Byte [r * width + c] is 255 when luminance changes by >= GRADIENT_MIN
    between capture rows r and r+1 at column c -- i.e. material whose top is
    at capture row r + 1.
    """
    if meta is None or meta.get("format") not in _SUPPORTED_QIMAGE_FORMATS:
        return None
    w, h = meta["width"], meta["height"]
    if w < 1 or h < 2:
        return None
    img = Image.frombuffer("RGBA", (w, h), meta["data"], "raw", "BGRA", meta["stride"], 1).convert("L")
    upper = img.crop((0, 0, w, h - 1))
    lower = img.crop((0, 1, w, h))
    edges = ImageChops.difference(upper, lower).point(lambda v: 255 if v >= GRADIENT_MIN else 0)
    return w, h - 1, edges.tobytes()


def find_landing_row(edge_map, strip_y, min_coverage=LANDING_COVERAGE):
    """Screen y of the topmost material row covering enough of the strip, or None."""
    w, rows, data = edge_map
    needed = max(1, int(w * min_coverage))
    for r in range(rows):
        if data.count(255, r * w, (r + 1) * w) >= needed:
            return strip_y + r + 1
    return None


def track_support(edge_map, strip_x, strip_y, feet_y, pet_x1, pet_x2):
    """Re-locate a contrast surface under the pet; (new_feet_y, x1, x2) or None.

    Finds the edge row nearest the current feet line that still covers
    enough of the pet's own column span [pet_x1, pet_x2] (visible content,
    since the capture excludes our windows), then walks outward from the
    pet's sides to measure how far the surface extends.
    """
    w, rows, data = edge_map
    left_x = max(0, int(pet_x1 - strip_x))  # pet bounds in strip-local columns
    right_x = min(w, int(pet_x2 - strip_x))
    if right_x <= left_x:
        return None
    needed = max(1, int((right_x - left_x) * SUPPORT_COVERAGE))
    expected = feet_y - strip_y - 1

    candidates = sorted(range(rows), key=lambda r: abs(r - expected))
    # exact-row pass first: with row fuzz, the neighbor of a scrolled edge
    # would win just for being closer to the old position (off by one, forever)
    for fuzz in (0, 1):
        for r in candidates:
            if abs(r - expected) > ROW_TOLERANCE:
                break
            count = 0
            for c in range(left_x, right_x):
                if _column_has_edge(data, w, rows, r, c, fuzz):
                    count += 1
            if count < needed:
                continue
            x1 = _walk_extent(data, w, rows, r, left_x, -1)
            x2 = _walk_extent(data, w, rows, r, right_x - 1, +1)
            return strip_y + r + 1, strip_x + x1, strip_x + x2
    return None


def _column_has_edge(data, w, rows, r, c, fuzz=1):
    for row in range(r - fuzz, r + fuzz + 1):
        if 0 <= row < rows and data[row * w + c]:
            return True
    return False


def _walk_extent(data, w, rows, r, start, step):
    """Last column with edge material, walking from `start` in `step` direction."""
    last = start
    gap = 0
    c = start
    while 0 <= c < w:
        if _column_has_edge(data, w, rows, r, c):
            last = c
            gap = 0
        else:
            gap += 1
            if gap > GAP_TOLERANCE:
                break
        c += step
    return last
