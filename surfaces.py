"""Walkable-surface model: the horizontal segments the pet can stand on.

A Surface is a span [x1, x2] at height y (screen coords): the screen floor,
the visible part of a window's top edge, or a contrast edge found in the
screen pixels. The pet is drawn with its bottom at y, so a window surface
puts its feet right on the titlebar's top line.
"""

from dataclasses import dataclass

FLOOR = "floor"
WINDOW = "window"
CONTRAST = "contrast"


@dataclass
class Surface:
    kind: str
    y: int
    x1: float
    x2: float
    window_id: str | None = None

    def contains(self, x):
        return self.x1 <= x <= self.x2


def window_surfaces(windows, screen_left, screen_right, floor_y, min_width):
    """Visible top-edge segments of `windows` (bottom -> top stacking order).

    Each window's top edge is clipped by every window above it in the
    stacking order -- the pet shouldn't stand mid-air on an edge that's
    covered by another window -- then intersected with the screen and
    dropped if shorter than min_width or at/below the floor line.
    """
    surfaces = []
    for i, win in enumerate(windows):
        top = win["y"]
        if top >= floor_y:
            continue
        segments = [(max(win["x"], screen_left), min(win["x"] + win["w"], screen_right))]
        for above in windows[i + 1 :]:
            if not (above["y"] <= top < above["y"] + above["h"]):
                continue
            segments = _subtract(segments, above["x"], above["x"] + above["w"])
            if not segments:
                break
        for x1, x2 in segments:
            if x2 - x1 >= min_width:
                surfaces.append(Surface(WINDOW, top, x1, x2, win["id"]))
    return surfaces


def _subtract(segments, cut1, cut2):
    out = []
    for x1, x2 in segments:
        if cut2 <= x1 or cut1 >= x2:
            out.append((x1, x2))
            continue
        if x1 < cut1:
            out.append((x1, cut1))
        if cut2 < x2:
            out.append((cut2, x2))
    return out


def find_landing(surfaces, center_x, feet_y, floor_surface, grace=2):
    """Highest surface whose span contains center_x, at or below feet_y.

    `grace` lets a surface slightly *above* the feet win, so dropping the pet
    just barely past an edge still snaps it up onto that edge instead of
    letting it plummet. The floor always qualifies as the fallback.
    """
    best = floor_surface
    for s in surfaces:
        if s.y >= feet_y - grace and s.y < best.y and s.contains(center_x):
            best = s
    return best
