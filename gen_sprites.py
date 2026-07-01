"""Generates a small pixel-art cat spritesheet as individual PNG frames.

Run once (or whenever art changes) to (re)populate pets/cat-pixel/sprites/,
an alternate procedural cat with no external art assets. To make it
selectable in the pet's right-click menu, also add a pets/cat-pixel/sound.wav
(see pets.py).
"""

import os

from PIL import Image

OUT_DIR = os.path.join(os.path.dirname(__file__), "pets", "cat-pixel", "sprites")
os.makedirs(OUT_DIR, exist_ok=True)

RGBA = tuple[int, int, int, int]

# 16x16 canvas, drawn with a tiny palette. (x, y) -> RGBA
BG: RGBA = (0, 0, 0, 0)
BODY: RGBA = (245, 170, 80, 255)
BODY_DARK: RGBA = (210, 130, 50, 255)
OUTLINE: RGBA = (60, 35, 20, 255)
EYE: RGBA = (30, 20, 15, 255)
WHITE: RGBA = (255, 255, 255, 255)
NOSE: RGBA = (230, 100, 110, 255)

W = H = 16

Pixels = list[list[RGBA]]


def blank() -> Pixels:
    return [[BG for _ in range(W)] for _ in range(H)]


def rect(px: Pixels, x0: int, y0: int, x1: int, y1: int, color: RGBA) -> None:
    for y in range(y0, y1):
        for x in range(x0, x1):
            if 0 <= x < W and 0 <= y < H:
                px[y][x] = color


def px_set(px: Pixels, x: int, y: int, color: RGBA) -> None:
    if 0 <= x < W and 0 <= y < H:
        px[y][x] = color


def base_cat(leg_offset=0, eyes_closed=False, mouth_open=False):
    px = blank()
    # ears
    rect(px, 3, 1, 6, 4, BODY)
    rect(px, 10, 1, 13, 4, BODY)
    rect(px, 3, 0, 4, 1, OUTLINE)
    rect(px, 12, 0, 13, 1, OUTLINE)
    # head
    rect(px, 3, 3, 13, 9, BODY)
    rect(px, 2, 4, 3, 8, BODY)
    rect(px, 13, 4, 14, 8, BODY)
    # body
    rect(px, 4, 9, 12, 14, BODY)
    rect(px, 3, 10, 4, 13, BODY_DARK)
    rect(px, 12, 10, 13, 13, BODY_DARK)

    # eyes
    if eyes_closed:
        rect(px, 5, 6, 7, 7, OUTLINE)
        rect(px, 9, 6, 11, 7, OUTLINE)
    else:
        rect(px, 5, 5, 7, 7, WHITE)
        rect(px, 9, 5, 11, 7, WHITE)
        px_set(px, 6, 6, EYE)
        px_set(px, 10, 6, EYE)

    # nose + mouth
    px_set(px, 7, 8, NOSE)
    px_set(px, 8, 8, NOSE)
    if mouth_open:
        rect(px, 7, 9, 9, 10, OUTLINE)

    # legs (feet) - offset creates a walk cycle
    foot_y = 14
    lo = leg_offset
    rect(px, 4, foot_y, 6, foot_y + 1 + lo, BODY_DARK)
    rect(px, 10, foot_y, 12, foot_y + 1 - lo, BODY_DARK)

    # tail
    rect(px, 12, 11, 14, 12, BODY)
    rect(px, 13, 9, 15, 11, BODY)

    # outline pass (cheap: outline any BG pixel adjacent to BODY-ish)
    body_colors = {BODY, BODY_DARK, WHITE}
    outline_px = [row[:] for row in px]
    for y in range(H):
        for x in range(W):
            if px[y][x] == BG:
                neighbours = [
                    px[y + dy][x + dx]
                    for dy in (-1, 0, 1)
                    for dx in (-1, 0, 1)
                    if 0 <= y + dy < H and 0 <= x + dx < W
                ]
                if any(n in body_colors for n in neighbours):
                    outline_px[y][x] = OUTLINE
    return outline_px


def save(px, name):
    img = Image.new("RGBA", (W, H), BG)
    for y in range(H):
        for x in range(W):
            img.putpixel((x, y), px[y][x])
    img.save(os.path.join(OUT_DIR, name))


def main():
    # idle: gentle blink
    save(base_cat(eyes_closed=False), "idle_0.png")
    save(base_cat(eyes_closed=True), "idle_1.png")

    # walk cycle: 4 frames alternating feet
    save(base_cat(leg_offset=1), "walk_0.png")
    save(base_cat(leg_offset=0), "walk_1.png")
    save(base_cat(leg_offset=-1), "walk_2.png")
    save(base_cat(leg_offset=0), "walk_3.png")

    # climb cycle: reuse walk-ish poses, mouth open (effort face)
    save(base_cat(leg_offset=1, mouth_open=True), "climb_0.png")
    save(base_cat(leg_offset=-1, mouth_open=True), "climb_1.png")

    # dragged: surprised open mouth, eyes open wide
    save(base_cat(mouth_open=True), "drag_0.png")

    # fall: same as drag pose but distinct file for clarity
    save(base_cat(mouth_open=True, eyes_closed=False), "fall_0.png")

    print(f"Wrote sprites to {OUT_DIR}")


if __name__ == "__main__":
    main()
