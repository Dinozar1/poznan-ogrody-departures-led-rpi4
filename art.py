"""Pixel art for the morning and night screens.

Sprites are small text bitmaps: each character maps to a colour in the
sprite's palette, "." is transparent. To add an icon, draw it below and add
it to MORNING_ICONS.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date

from PIL import Image

Color = tuple[int, int, int]
Box = tuple[int, int, int, int]  # x0, y0, x1, y1 inclusive


@dataclass(frozen=True)
class Sprite:
    rows: tuple[str, ...]
    palette: dict[str, Color] = field(hash=False)

    @property
    def width(self) -> int:
        return max(len(r) for r in self.rows)

    @property
    def height(self) -> int:
        return len(self.rows)

    def draw(self, img: Image.Image, x: int, y: int) -> None:
        px = img.load()
        w, h = img.size
        for j, row in enumerate(self.rows):
            for i, ch in enumerate(row):
                color = self.palette.get(ch)
                if color and 0 <= x + i < w and 0 <= y + j < h:
                    px[x + i, y + j] = color


SUN = Sprite((
    "...Y...",
    ".Y...Y.",
    "..OOO..",
    "Y.OOO.Y",
    "..OOO..",
    ".Y...Y.",
    "...Y...",
), {"Y": (255, 220, 60), "O": (255, 160, 0)})

SMILEY = Sprite((
    "..YYYY..",
    ".Y....Y.",
    "Y.Y..Y.Y",
    "Y......Y",
    "Y.Y..Y.Y",
    "Y..YY..Y",
    ".Y....Y.",
    "..YYYY..",
), {"Y": (255, 210, 0)})

COFFEE = Sprite((
    ".S..S...",
    "..S..S..",
    ".S..S...",
    "WWWWWW..",
    "WBBBBWWW",
    "WBBBBW.W",
    "WBBBBWWW",
    ".WWWW...",
), {"S": (110, 110, 110), "W": (210, 210, 210), "B": (150, 80, 20)})

HEART = Sprite((
    ".RR.RR.",
    "RRRRRRR",
    "RRRRRRR",
    ".RRRRR.",
    "..RRR..",
    "...R...",
), {"R": (230, 30, 60)})

MORNING_ICONS = {"sun": SUN, "smiley": SMILEY, "coffee": COFFEE, "heart": HEART}

MOON = (255, 220, 130)
STAR = (200, 200, 255)
STAR_DIM = (60, 60, 90)


def morning_icons(day: date) -> tuple[Sprite, Sprite]:
    """Two different icons, the same all day, drawn anew every day."""
    rng = random.Random(f"morning-{day.isoformat()}")
    a, b = rng.sample(sorted(MORNING_ICONS), 2)
    return MORNING_ICONS[a], MORNING_ICONS[b]


def draw_moon(img: Image.Image, cx: int, cy: int, r: int) -> Box:
    """Crescent: a disc with an offset disc cut out. Returns its bounding box."""
    px = img.load()
    cut_x, cut_y, cut_r = cx + r * 0.5, cy - r * 0.35, r * 0.85
    for y in range(cy - r, cy + r + 1):
        for x in range(cx - r, cx + r + 1):
            inside = (x - cx) ** 2 + (y - cy) ** 2 <= r * r + r * 0.6
            cut = (x - cut_x) ** 2 + (y - cut_y) ** 2 <= cut_r * cut_r
            if inside and not cut and 0 <= x < img.width and 0 <= y < img.height:
                px[x, y] = MOON
    return (cx - r, cy - r, cx + r, cy + r)


def draw_stars(img: Image.Image, night: date, second: int, avoid: list[Box], count: int = 22) -> None:
    """Stars placed randomly per night, away from `avoid` boxes; each one
    dims for a second now and then, on its own rhythm."""
    rng = random.Random(f"night-{night.isoformat()}")
    w, h = img.size
    stars: list[tuple[int, int, bool, int, int]] = []
    for _ in range(400):
        if len(stars) >= count:
            break
        x, y = rng.randrange(w), rng.randrange(h)
        big = rng.random() < 0.2
        margin = 2 if big else 1
        if any(x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin
               for x0, y0, x1, y1 in avoid):
            continue
        if any(abs(x - sx) < 4 and abs(y - sy) < 4 for sx, sy, *_ in stars):
            continue
        stars.append((x, y, big, rng.randrange(9), rng.randrange(4, 10)))

    px = img.load()
    for x, y, big, phase, period in stars:
        dim = (second + phase) % period == 0
        px[x, y] = STAR_DIM if dim else STAR
        if big and not dim:
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if 0 <= x + dx < w and 0 <= y + dy < h:
                    px[x + dx, y + dy] = STAR_DIM
