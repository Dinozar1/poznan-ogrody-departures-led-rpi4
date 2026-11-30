"""Pixel art for the morning and night screens.

Sprites are small text bitmaps: each character maps to a colour in the
sprite's palette, "." is transparent. To add an icon, draw it below and add
it to SMALL_ICONS (board header, max 6 px tall) or BIG_ICONS (morning clock
screen). Night scenes are functions registered in NIGHT_SCENES.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Callable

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

    def draw(self, img: Image.Image, x: int, y: int) -> Box:
        px = img.load()
        w, h = img.size
        for j, row in enumerate(self.rows):
            for i, ch in enumerate(row):
                color = self.palette.get(ch)
                if color and 0 <= x + i < w and 0 <= y + j < h:
                    px[x + i, y + j] = color
        return (x, y, x + self.width - 1, y + self.height - 1)


def _put(img: Image.Image, x: int, y: int, color: Color) -> None:
    if 0 <= x < img.width and 0 <= y < img.height:
        img.putpixel((x, y), color)


def _rect(img: Image.Image, x0: int, y0: int, x1: int, y1: int, color: Color) -> None:
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            _put(img, x, y, color)


# --- colours -------------------------------------------------------------------

YELLOW = (255, 210, 0)
SUN_RAY = (255, 220, 60)
SUN_CORE = (255, 160, 0)
RED = (230, 30, 60)
PINK = (255, 90, 160)
GREEN = (40, 170, 60)
CUP = (210, 210, 210)
COFFEE = (150, 80, 20)
STEAM = (110, 110, 110)
MOON = (255, 220, 130)
STAR = (200, 200, 255)
STAR_DIM = (60, 60, 90)
ZZZ = (140, 140, 230)


# --- morning icons ---------------------------------------------------------------

# small ones (max 6 px tall) for the board header, next to the greeting
SMALL_ICONS = (
    Sprite(("Y.Y.Y", ".OOO.", "YOOOY", ".OOO.", "Y.Y.Y"), {"Y": SUN_RAY, "O": SUN_CORE}),
    Sprite((".YYYY.", "Y.YY.Y", "YYYYYY", "Y.YY.Y", "YY..YY", ".YYYY."), {"Y": YELLOW}),
    Sprite(("RR.RR", "RRRRR", "RRRRR", ".RRR.", "..R.."), {"R": RED}),
    Sprite((".S.S..", "WWWW..", "WBBWW.", "WBBW.W", "WBBWW.", ".WW..."),
           {"S": STEAM, "W": CUP, "B": COFFEE}),
    Sprite((".PPP.", "PPYPP", ".PPP.", "..G..", "GGG..", "..G.."),
           {"P": PINK, "Y": YELLOW, "G": GREEN}),
)

# bigger ones for the morning clock screen (before the first departure)
BIG_ICONS = (
    Sprite(("...Y...", ".Y...Y.", "..OOO..", "Y.OOO.Y", "..OOO..", ".Y...Y.", "...Y..."),
           {"Y": SUN_RAY, "O": SUN_CORE}),
    Sprite(("..YYYY..", ".Y....Y.", "Y.Y..Y.Y", "Y......Y", "Y.Y..Y.Y", "Y..YY..Y", ".Y....Y.", "..YYYY.."),
           {"Y": YELLOW}),
    Sprite((".S..S...", "..S..S..", ".S..S...", "WWWWWW..", "WBBBBWWW", "WBBBBW.W", "WBBBBWWW", ".WWWW..."),
           {"S": STEAM, "W": CUP, "B": COFFEE}),
    Sprite((".RR.RR.", "RRRRRRR", "RRRRRRR", ".RRRRR.", "..RRR..", "...R..."), {"R": RED}),
    Sprite(("..PPP..", ".PPPPP.", "PPPYPPP", ".PPPPP.", "..PPP..", "...G...", ".GGG...", "...G..."),
           {"P": PINK, "Y": YELLOW, "G": GREEN}),
)


# --- weather icons (header, max 6 px tall) ----------------------------------------

CLOUD = (200, 200, 215)
DARK_CLOUD = (130, 130, 150)
DROP = (60, 140, 255)
FLAKE = (210, 235, 255)
BOLT = (255, 220, 0)

_SUN = {"Y": SUN_RAY, "O": SUN_CORE}
WEATHER_ICONS = {
    "clear": Sprite(("Y.Y.Y", ".OOO.", "YOOOY", ".OOO.", "Y.Y.Y"), _SUN),
    "moon": Sprite(("..MM.", ".MM..", "MM...", "MM...", ".MM..", "..MM."), {"M": MOON}),
    "partly": Sprite(("Y.Y....", ".OOO...", "YOOCC..", ".OCCCCC", ".CCCCCC"), {**_SUN, "C": CLOUD}),
    "cloud": Sprite(("..CC...", ".CCCCC.", "CCCCCCC", "CCCCCCC", ".CCCCC."), {"C": CLOUD}),
    "fog": Sprite(("CCCCCC.", ".......", ".CCCCCC", ".......", "CCCCCC."), {"C": DARK_CLOUD}),
    "rain": Sprite(("..CC...", ".CCCCC.", "CCCCCCC", ".......", ".D.D.D.", "D.D.D.."),
                   {"C": DARK_CLOUD, "D": DROP}),
    "snow": Sprite(("..F..", "F.F.F", ".FFF.", "F.F.F", "..F.."), {"F": FLAKE}),
    "storm": Sprite(("..CC...", ".CCCCC.", "CCCCCCC", "...B...", "..B....", ".B....."),
                    {"C": DARK_CLOUD, "B": BOLT}),
    "wind": Sprite(("CCCCC..", ".....C.", "CCCCCC.", "......C", "CCCC.C.", "....C.."), {"C": CLOUD}),
}


@dataclass(frozen=True)
class MorningPick:
    greeting: str
    icon: Sprite
    big_icons: tuple[Sprite, Sprite]


def morning_pick(local: datetime, greetings: list[str], slot_minutes: int = 15) -> MorningPick:
    """Random greeting and icons, changing every `slot_minutes`."""
    slot = (local.hour * 60 + local.minute) // slot_minutes
    rng = random.Random(f"morning-{local.date().isoformat()}-{slot}")
    return MorningPick(
        greeting=rng.choice(greetings),
        icon=rng.choice(SMALL_ICONS),
        big_icons=tuple(rng.sample(BIG_ICONS, 2)),
    )


# --- night scenes ------------------------------------------------------------------
# Each scene draws around the clock and greeting (the `avoid` boxes) and may
# animate using `second`. The clock sits in the middle, so scenes use the
# top band (y < ~16) and the bottom band (y > ~47).

def night_of(local: datetime) -> date:
    """A night lasts from noon to noon, so scenes do not change at midnight."""
    return (local - timedelta(hours=12)).date()


def draw_moon(img: Image.Image, cx: int, cy: int, r: int) -> Box:
    """Crescent: a disc with an offset disc cut out. Returns its bounding box."""
    cut_x, cut_y, cut_r = cx + r * 0.5, cy - r * 0.35, r * 0.85
    for y in range(cy - r, cy + r + 1):
        for x in range(cx - r, cx + r + 1):
            inside = (x - cx) ** 2 + (y - cy) ** 2 <= r * r + r * 0.6
            cut = (x - cut_x) ** 2 + (y - cut_y) ** 2 <= cut_r * cut_r
            if inside and not cut:
                _put(img, x, y, MOON)
    return (cx - r, cy - r, cx + r, cy + r)


def draw_stars(img: Image.Image, seed: str, second: int, avoid: list[Box], count: int,
               region: Box | None = None) -> None:
    """Randomly placed stars (fixed per seed), away from `avoid`; each one
    dims for a second now and then, on its own rhythm."""
    rng = random.Random(seed)
    x0, y0, x1, y1 = region or (0, 0, img.width - 1, img.height - 1)
    stars: list[tuple[int, int, bool, int, int]] = []
    for _ in range(500):
        if len(stars) >= count:
            break
        x, y = rng.randint(x0, x1), rng.randint(y0, y1)
        big = rng.random() < 0.2
        m = 2 if big else 1
        if any(bx0 - m <= x <= bx1 + m and by0 - m <= y <= by1 + m for bx0, by0, bx1, by1 in avoid):
            continue
        if any(abs(x - sx) < 4 and abs(y - sy) < 4 for sx, sy, *_ in stars):
            continue
        stars.append((x, y, big, rng.randrange(9), rng.randrange(4, 10)))

    for x, y, big, phase, period in stars:
        dim = (second + phase) % period == 0
        _put(img, x, y, STAR_DIM if dim else STAR)
        if big and not dim:
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                _put(img, x + dx, y + dy, STAR_DIM)


def scene_moon(img: Image.Image, night: date, second: int, avoid: list[Box]) -> None:
    """Crescent moon and a sky full of twinkling stars."""
    moon = draw_moon(img, img.width - 9, 8, 6)
    draw_stars(img, f"moon-{night}", second, avoid + [moon], count=22)


BUILDING = (50, 50, 90)
ROOF = (80, 80, 130)
WINDOW = (255, 190, 70)


def scene_city(img: Image.Image, night: date, second: int, avoid: list[Box]) -> None:
    """Sleeping city: skyline at the bottom, windows going dark and lighting
    up one by one, a small moon and a few stars above."""
    rng = random.Random(f"city-{night}")
    w, h = img.size
    x = 0
    windows = []
    while x < w:
        bw, bh = rng.randint(6, 10), rng.randint(6, 14)
        top = h - bh
        _rect(img, x, top, min(x + bw - 2, w - 1), h - 1, BUILDING)
        _rect(img, x, top, min(x + bw - 2, w - 1), top, ROOF)
        for wy in range(top + 2, h - 2, 3):
            for wx in range(x + 1, x + bw - 3, 2):
                windows.append((wx, wy, rng.random() < 0.3, rng.randrange(40), rng.randrange(20, 60)))
        x += bw
    for i, (wx, wy, lit, phase, period) in enumerate(windows):
        # every window flips its state once per its own period
        if lit != ((second + phase) // period % 2 == 1 and i % 3 == 0):
            _put(img, wx, wy, WINDOW)
    moon = draw_moon(img, w - 8, 7, 4)
    draw_stars(img, f"city-{night}", second, avoid + [moon], count=8, region=(0, 0, w - 1, 15))


TRAM = Sprite((
    "...............PPPPP.............",
    "................P.P..............",
    "..BBBBBBBBBBBBBBBBBBBBBBBBBBBBBB.",
    ".BBWWWBWWWBWWWBWWWBWWWBWWWBWWWBBB",
    ".BBWWWBWWWBWWWBWWWBWWWBWWWBWWWBWWB",
    ".BBWWWBWWWBWWWBWWWBWWWBWWWBWWWBWWB",
    ".BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
    ".BOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOOB",
    ".BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB",
    "...KK..KK..............KK..KK.....",
), {"P": (120, 120, 120), "B": (200, 200, 200), "W": (35, 45, 100), "O": (255, 140, 0),
    "K": (90, 90, 90)})
RAIL = (90, 90, 90)
ZS = (
    Sprite(("ZZZ", ".Z.", "ZZZ"), {"Z": ZZZ}),
    Sprite(("ZZZZ", "..Z.", ".Z..", "ZZZZ"), {"Z": ZZZ}),
    Sprite(("ZZZZZ", "...Z.", "..Z..", ".Z...", "ZZZZZ"), {"Z": ZZZ}),
)


def scene_tram(img: Image.Image, night: date, second: int, avoid: list[Box]) -> None:
    """A tram asleep at the loop, with z's floating up one by one."""
    w, h = img.size
    _rect(img, 0, h - 1, w - 1, h - 1, RAIL)
    x, y = 1, h - 1 - TRAM.height
    TRAM.draw(img, x, y)
    # 0..3 z's rising from the tram's front, one more each second
    spots = [(x + 37, y + 3), (x + 43, y), (x + 50, y - 4)]  # stay below the greeting
    for sprite, (zx, zy) in list(zip(ZS, spots))[: second % 4]:
        sprite.draw(img, zx, zy)
    draw_stars(img, f"tram-{night}", second, avoid, count=12, region=(0, 0, w - 1, 15))


OWL_COLORS = {"O": (185, 115, 50), "D": (120, 70, 30), "L": (235, 195, 130), "W": (240, 235, 200),
              "Y": (255, 150, 0), "F": (255, 150, 0), "B": (110, 70, 30), "G": (40, 120, 40)}
OWL_OPEN = Sprite((
    ".D.........D.",
    ".DO.......OD.",
    ".OOOOOOOOOOO.",
    "OOWWWOOOWWWOO",
    "OWW.WWOWW.WWO",
    "OOWWWOOOWWWOO",
    ".OOOOOYOOOOO.",
    ".OOLLLYLLLOO.",
    ".ODLDLLLDLDO.",
    "..OLLDLDLLO..",
    "..OOLLLLLOO..",
    "...OOOOOOO...",
    "BBBBFBBBFBBBBBBBBG",
    "..............GG.",
), OWL_COLORS)
OWL_BLINK = Sprite(OWL_OPEN.rows[:3] + ("OOOOOOOOOOOOO", "ODDDDOOODDDDO", "OOOOOOOOOOOOO") + OWL_OPEN.rows[6:],
                   OWL_COLORS)


def scene_owl(img: Image.Image, night: date, second: int, avoid: list[Box]) -> None:
    """An owl on a branch keeping watch, blinking now and then."""
    w, _ = img.size
    blink = second % 7 == 0 or second % 11 == 0
    owl = (OWL_BLINK if blink else OWL_OPEN).draw(img, 1, 1)
    moon = draw_moon(img, w - 9, 8, 5)
    draw_stars(img, f"owl-{night}", second, avoid + [owl, moon], count=14)


NIGHT_SCENES: dict[str, Callable[[Image.Image, date, int, list[Box]], None]] = {
    "moon": scene_moon,
    "city": scene_city,
    "tram": scene_tram,
    "owl": scene_owl,
}


def _scene_round(round_no: int) -> list[str]:
    names = sorted(NIGHT_SCENES)
    order = random.Random(f"night-round-{round_no}").sample(names, len(names))
    previous_last = random.Random(f"night-round-{round_no - 1}").sample(names, len(names))[-1]
    if order[0] == previous_last:  # no repeat across the round boundary
        order[0], order[1] = order[1], order[0]
    return order


def night_scene(night: date) -> str:
    """Scene for a night: every scene once per round, in a shuffled order."""
    round_no, index = divmod(night.toordinal(), len(NIGHT_SCENES))
    return _scene_round(round_no)[index]
