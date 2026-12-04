"""Rendering of the departure board into a 64x64 RGB image, plus outputs.

The same image is sent either to the LED matrix (rgbmatrix) or, in dry-run
mode, drawn in the terminal with half-block characters, so layout can be
tested without the hardware.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image, ImageDraw

import art
from peka import WARSAW, Departure

# --- colours (keep large bright areas out: power supply limit) -------------
TITLE = (255, 140, 0)
TITLE_ERROR = (255, 0, 0)
CLOCK = (200, 200, 200)
SEPARATOR = (40, 40, 40)
LINE = (255, 190, 0)
DIRECTION = (170, 170, 170)
LIVE = (0, 220, 80)  # real-time prediction
SCHEDULED = (90, 150, 255)  # default for timetable-only departures
FALLBACK = (255, 100, 0)  # no PEKA data: minutes computed from the offline timetable
MUTED = (90, 90, 90)
BIG_CLOCK = (255, 140, 0)
TEMP_COLD = (120, 180, 255)  # <= 0 C
TEMP = (220, 220, 220)
TEMP_HOT = (255, 140, 0)  # >= 25 C
GREETING_MORNING = (255, 200, 60)
GREETING_NIGHT = (120, 90, 220)
DATE = (140, 140, 140)  # dimmer than the clock, neutral (not a departure colour)

ROW_GAP = 1  # blank pixel rows between text rows
# A separator line sits in the gap row above it and has this many blank rows
# below, so it is 1px from the text on both sides (the descender row above).
SEPARATOR_GAP = 1
COL_GAP = 2  # pixels between line / direction / time columns
DROP_AFTER = timedelta(seconds=60)  # hide departures this long in the past

_PL = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")


# --- BDF font ----------------------------------------------------------------

@dataclass(frozen=True)
class Glyph:
    dwidth: int
    width: int
    height: int
    xoff: int
    yoff: int
    rows: tuple[int, ...]
    nbits: int


class BdfFont:
    """Minimal BDF bitmap font reader (enough for the rpi-rgb-led-matrix fonts)."""

    def __init__(self, path: str | Path):
        self.glyphs: dict[int, Glyph] = {}
        self.ascent = self.descent = 0
        bbox = (0, 0, 0, 0)
        lines = iter(Path(path).read_text(encoding="latin-1").splitlines())
        for line in lines:
            key, _, rest = line.partition(" ")
            if key == "FONTBOUNDINGBOX":
                bbox = tuple(int(v) for v in rest.split())
            elif key == "FONT_ASCENT":
                self.ascent = int(rest)
            elif key == "FONT_DESCENT":
                self.descent = int(rest)
            elif key == "STARTCHAR":
                self._read_glyph(lines, bbox)
        if not self.ascent:
            self.ascent, self.descent = bbox[1] + bbox[3], -bbox[3]
        self.height = self.ascent + self.descent
        self.fallback = self.glyphs.get(ord("?"))

    def _read_glyph(self, lines, bbox) -> None:
        encoding, dwidth, bbx = -1, bbox[0], bbox
        for line in lines:
            key, _, rest = line.partition(" ")
            if key == "ENCODING":
                encoding = int(rest.split()[0])
            elif key == "DWIDTH":
                dwidth = int(rest.split()[0])
            elif key == "BBX":
                bbx = tuple(int(v) for v in rest.split())
            elif key == "BITMAP":
                hexrows = []
                for row in lines:
                    if row.startswith("ENDCHAR"):
                        break
                    hexrows.append(row.strip())
                if encoding >= 0:
                    nbits = len(hexrows[0]) * 4 if hexrows else 0
                    self.glyphs[encoding] = Glyph(
                        dwidth, bbx[0], bbx[1], bbx[2], bbx[3],
                        tuple(int(r, 16) for r in hexrows), nbits,
                    )
                return

    def glyph(self, ch: str) -> Glyph | None:
        return self.glyphs.get(ord(ch), self.fallback)

    def width(self, text: str) -> int:
        return sum(g.dwidth for g in map(self.glyph, text) if g)

    def draw(self, img: Image.Image, x: int, y: int, text: str, color) -> int:
        """Draw `text` with its top-left corner at (x, y); returns the end x."""
        px = img.load()
        w, h = img.size
        baseline = y + self.ascent
        for ch in text:
            g = self.glyph(ch)
            if g is None:
                continue
            top = baseline - g.yoff - g.height
            for j, bits in enumerate(g.rows):
                yy = top + j
                if not 0 <= yy < h:
                    continue
                for i in range(g.width):
                    if bits >> (g.nbits - 1 - i) & 1:
                        xx = x + g.xoff + i
                        if 0 <= xx < w:
                            px[xx, yy] = color
            x += g.dwidth
        return x

    def fit(self, text: str, max_width: int) -> str:
        """Cut `text` so it fits in `max_width` pixels."""
        while text and self.width(text) > max_width:
            text = text[:-1]
        return text.rstrip()


# --- board model -------------------------------------------------------------

@dataclass
class Section:
    rows: int
    departures: list[Departure] | None  # None = no (fresh) data
    # How to show timetable-only departures (realTime false): "min" or "clock"
    scheduled_format: str = "min"
    scheduled_color: tuple[int, int, int] = SCHEDULED
    fallback: bool = False  # PEKA is down: departures come from the offline timetable
    min_minutes: int = 0  # hide departures sooner than this (too late to catch them)

    def shown(self, dep: Departure, now: datetime) -> bool:
        return dep.departure >= now - DROP_AFTER and dep.minutes_left(now) >= self.min_minutes


@dataclass
class Frame:
    title: str
    sections: list[Section]
    error: bool  # last poll failed; data shown may be old
    title_color: tuple[int, int, int] = TITLE
    title_icon: art.Sprite | None = None  # small icon left of the title
    clock_screen: bool = False  # big clock + greeting instead of the board
    greeting: str | None = None  # text under the big clock
    greeting_color: tuple[int, int, int] = GREETING_MORNING
    big_icons: tuple[art.Sprite, ...] = ()  # above the big clock (morning)
    night_scene: str | None = None  # art.NIGHT_SCENES name around the big clock
    date_text: str | None = None  # bottom row of the board, e.g. "Pt 04/12/26"


@dataclass
class Fonts:
    board: BdfFont  # departures and header
    big: BdfFont  # clock on the clock screen
    text: BdfFont  # greeting on the clock screen


def departures_within(sections: list[Section], now: datetime, within: timedelta) -> bool:
    """True if any section shows a departure due between now and now + within."""
    return any(
        s.shown(d, now) and d.departure <= now + within
        for s in sections
        for d in s.departures or []
    )


def temperature_color(celsius: float) -> tuple[int, int, int]:
    t = round(celsius)
    return TEMP_COLD if t <= 0 else TEMP_HOT if t >= 25 else TEMP


def plain(text: str) -> str:
    """Strip Polish diacritics (the board shows ASCII only)."""
    return text.translate(_PL)


def short_direction(direction: str, abbreviations: dict[str, str]) -> str:
    return plain(abbreviations.get(direction, direction))


def when_label(dep: Departure, now: datetime, section: Section) -> tuple[str, tuple[int, int, int]]:
    """Time column: "3 min", below one minute a blinking "<1 min".

    Live predictions are green: at a loop that means the tram is already
    standing there (it logs on to its trip on arrival). Timetable-only
    departures (the API gives a clock time: a tram not yet at the loop, or a
    "ghost" bus that may never come) use the section's scheduled colour, and
    its format ("min" or the clock time).
    """
    if section.fallback:
        color = FALLBACK
    elif not dep.realtime and section.scheduled_format == "clock":
        return dep.departure.astimezone(WARSAW).strftime("%H:%M"), section.scheduled_color
    else:
        color = LIVE if dep.realtime else section.scheduled_color
    minutes = dep.minutes_left(now)
    if minutes > 0:
        return f"{minutes} min", color
    blink_on = int(now.timestamp()) % 2 == 0
    return ("<1 min" if blink_on else ""), color


# --- rendering ---------------------------------------------------------------

def render(frame: Frame, now: datetime, fonts: Fonts, abbreviations: dict[str, str],
           size: tuple[int, int] = (64, 64)) -> Image.Image:
    if frame.clock_screen:
        return _render_clock_screen(frame, now, fonts, size)

    img = Image.new("RGB", size)
    width, height = size
    font = fonts.board
    pitch = font.height + ROW_GAP

    # header: [icon] title left, PEKA clock right
    clock = now.astimezone(WARSAW).strftime("%H:%M:%S")
    clock_x = width - font.width(clock)
    x = 0
    if frame.title_icon:
        frame.title_icon.draw(img, 0, 0)
        x = frame.title_icon.width + 2
    title = font.fit(plain(frame.title), clock_x - 2 - x)
    font.draw(img, x, 0, title, frame.title_color)
    # the clock follows PEKA: red when PEKA cannot be reached
    font.draw(img, clock_x, 0, clock, TITLE_ERROR if frame.error else CLOCK)
    y = pitch

    rows = board_rows(frame, font, height)
    for section, n in zip(frame.sections, rows):
        _hline(img, y - ROW_GAP, SEPARATOR)
        y += SEPARATOR_GAP
        y = _draw_section(img, y, section, n, now, font, abbreviations, pitch, width)
    if frame.date_text:
        # bottom row (no descenders), with its own separator above
        date_y = height - font.ascent
        _hline(img, date_y - SEPARATOR_GAP - 1, SEPARATOR)
        _draw_centered(img, font, date_y, plain(frame.date_text), DATE)
    return img


def _render_clock_screen(frame: Frame, now: datetime, fonts: Fonts, size) -> Image.Image:
    """Night / early morning: big HH:MM, a greeting and a bit of pixel art."""
    img = Image.new("RGB", size)
    width, height = size
    local = now.astimezone(WARSAW)
    text = plain(frame.greeting or "")
    gap = 5
    top = (height - (fonts.big.height + gap + fonts.text.height)) // 2
    clock_box = _draw_centered(img, fonts.big, top, local.strftime("%H:%M"), BIG_CLOCK)
    text_box = _draw_centered(img, fonts.text, top + fonts.big.height + gap, text, frame.greeting_color)

    if frame.night_scene in art.NIGHT_SCENES:
        scene = art.NIGHT_SCENES[frame.night_scene]
        scene(img, art.night_of(local), int(now.timestamp()), [clock_box, text_box])
    if frame.big_icons:
        gap_x = 8
        x = (width - sum(i.width for i in frame.big_icons) - gap_x * (len(frame.big_icons) - 1)) // 2
        for icon in frame.big_icons:
            icon.draw(img, x, top - 5 - icon.height)
            x += icon.width + gap_x

    if frame.error:
        img.putpixel((width - 1, height - 1), TITLE_ERROR)
    return img


def _draw_centered(img: Image.Image, font: BdfFont, y: int, text: str, color) -> tuple[int, int, int, int]:
    """Draw text centred horizontally; returns its bounding box."""
    w = font.width(text)
    x = (img.width - w) // 2
    font.draw(img, x, y, text, color)
    return (x, y, x + w - 1, y + font.height - 1)


def board_rows(frame: Frame, font: BdfFont, height: int) -> list[int]:
    """Rows each section gets below the header (shrunk if they do not fit)."""
    pitch = font.height + ROW_GAP
    available = height - pitch
    if frame.date_text:
        # date text, the blank row and separator above it (the separator may
        # take the gap row of the last departure)
        available -= font.ascent + SEPARATOR_GAP + 1 - ROW_GAP
    return _fit_rows([s.rows for s in frame.sections], available, pitch)


def _fit_rows(rows: list[int], available: int, pitch: int) -> list[int]:
    """Shrink the largest sections until all fit (each costs a gap + rows*pitch)."""
    rows = list(rows)
    while sum(SEPARATOR_GAP + n * pitch for n in rows) > available and max(rows) > 1:
        rows[rows.index(max(rows))] -= 1
    return rows


def _upcoming(section: Section, now: datetime, limit: int | None = None) -> list[Departure]:
    return sorted(
        (d for d in section.departures or [] if section.shown(d, now)),
        key=lambda d: d.departure,
    )[: limit or section.rows]


def render_text(frame: Frame, now: datetime, fonts: Fonts, abbreviations: dict[str, str],
                size: tuple[int, int] = (64, 64)) -> list[str]:
    """Plain-text version of the board (dry-run log, copy-pasteable)."""
    if frame.clock_screen:
        scene = f"  [scena: {frame.night_scene}]" if frame.night_scene else ""
        return [f"[duzy zegar] {now.astimezone(WARSAW):%H:%M}{scene}", plain(frame.greeting or "")]
    out = [f"{plain(frame.title)}  {now.astimezone(WARSAW):%H:%M:%S}" + ("  [BLAD POLACZENIA]" if frame.error else "")]
    for section, rows in zip(frame.sections, board_rows(frame, fonts.board, size[1])):
        out.append("-" * 24)
        if section.departures is None:
            out.append("brak danych")
            continue
        upcoming = _upcoming(section, now, rows)
        if not upcoming:
            out.append("brak odjazdow")
        for dep in upcoming:
            label, _ = when_label(dep, now, section)
            note = "  (rozklad offline)" if section.fallback else "" if dep.realtime else "  (rozklad)"
            out.append(f"{dep.line:>3} {short_direction(dep.direction, abbreviations):12} {label:>6}{note}")
    if frame.date_text:
        out.append("-" * 24)
        out.append(plain(frame.date_text))
    return out


def _draw_section(img, y, section: Section, rows: int, now, font, abbreviations, pitch, width) -> int:
    end_y = y + rows * pitch
    if section.departures is None:
        font.draw(img, 0, y, "brak danych", MUTED)
        return end_y

    upcoming = _upcoming(section, now, rows)
    if not upcoming:
        font.draw(img, 0, y, "brak odjazdow", MUTED)
        return end_y

    line_w = max(font.width(d.line) for d in upcoming)
    dir_x = line_w + COL_GAP
    for dep in upcoming:
        label, color = when_label(dep, now, section)
        # keep room for the widest minutes label so the blink does not move text
        time_x = width - max(font.width(label), font.width("00 min"))
        font.draw(img, line_w - font.width(dep.line), y, dep.line, LINE)
        direction = font.fit(short_direction(dep.direction, abbreviations), time_x - COL_GAP - dir_x)
        font.draw(img, dir_x, y, direction, DIRECTION)
        font.draw(img, width - font.width(label), y, label, color)
        y += pitch
    return end_y


def _hline(img: Image.Image, y: int, color) -> None:
    if 0 <= y < img.height:
        ImageDraw.Draw(img).line([(0, y), (img.width - 1, y)], fill=color)


# --- outputs -----------------------------------------------------------------

MAX_BRIGHTNESS = 50  # power supply limit


def clamp_brightness(level) -> int:
    return max(1, min(int(level), MAX_BRIGHTNESS))


class MatrixOutput:
    """The real LED panel. Must be created as root."""

    def __init__(self, cfg: dict):
        try:
            from rgbmatrix import RGBMatrix, RGBMatrixOptions
        except ImportError as exc:
            raise SystemExit(
                f"Cannot import rgbmatrix in {sys.executable}: {exc}\n"
                "Install the bindings into the project venv and run with its python:\n"
                "  python3 -m venv --system-site-packages .venv\n"
                "  .venv/bin/pip install ~/rpi-rgb-led-matrix\n"
                "  sudo .venv/bin/python main.py\n"
                "Use --dry-run to test without the matrix."
            ) from exc

        options = RGBMatrixOptions()
        options.rows = cfg["rows"]
        options.cols = cfg["cols"]
        options.hardware_mapping = cfg["hardware_mapping"]
        options.gpio_slowdown = cfg["gpio_slowdown"]
        self.brightness = clamp_brightness(cfg["brightness"])
        options.brightness = self.brightness
        # Stay root: after the default drop to 'daemon' files under the
        # user's home (fonts, config) may become unreadable.
        options.drop_privileges = False
        self.matrix = RGBMatrix(options=options)
        self.canvas = self.matrix.CreateFrameCanvas()

    def set_brightness(self, level: int) -> None:
        self.brightness = clamp_brightness(level)

    def show(self, img: Image.Image, text: list[str] | None = None) -> None:
        # brightness is applied when pixels are written, per canvas
        self.canvas.brightness = self.brightness
        self.canvas.SetImage(img)
        self.canvas = self.matrix.SwapOnVSync(self.canvas)

    def close(self) -> None:
        self.matrix.Clear()


class TerminalOutput:
    """Dry-run: draws the image in the terminal, two pixels per character.

    Shapes come from the block characters alone, so the board is readable
    even without colour support (and survives copy-paste); 24-bit colour is
    added on top. The plain-text board is printed below.
    """

    BLOCKS = {(False, False): " ", (True, False): "▀", (False, True): "▄", (True, True): "█"}

    def __init__(self):
        self._started = False
        self.brightness = None

    def set_brightness(self, level: int) -> None:
        self.brightness = clamp_brightness(level)

    def show(self, img: Image.Image, text: list[str] | None = None) -> None:
        if self.brightness is not None:
            text = (text or []) + [f"jasnosc: {self.brightness}"]
        px = img.load()
        w, h = img.size
        out = [] if self._started else ["\x1b[2J\x1b[?25l"]
        self._started = True
        out.append("\x1b[H")
        for y in range(0, h, 2):
            color = None
            for x in range(w):
                top = px[x, y]
                bottom = px[x, y + 1] if y + 1 < h else (0, 0, 0)
                lit_top, lit_bottom = top != (0, 0, 0), bottom != (0, 0, 0)
                ch = self.BLOCKS[lit_top, lit_bottom]
                if ch != " ":
                    c = top if lit_top else bottom
                    if c != color:
                        out.append(f"\x1b[38;2;{c[0]};{c[1]};{c[2]}m")
                        color = c
                out.append(ch)
            out.append("\x1b[0m\x1b[K\n")
        for line in text or []:
            out.append(f"{line}\x1b[K\n")
        out.append("\x1b[J")
        sys.stdout.write("".join(out))
        sys.stdout.flush()

    def close(self) -> None:
        if self._started:
            sys.stdout.write("\x1b[0m\x1b[?25h\n")
            sys.stdout.flush()


def save_preview(img: Image.Image, path: str | Path, scale: int = 8) -> None:
    """Save an enlarged PNG that looks roughly like the LED panel."""
    w, h = img.size
    out = Image.new("RGB", (w * scale, h * scale), (8, 8, 8))
    draw = ImageDraw.Draw(out)
    px = img.load()
    pad = max(1, scale // 6)
    for y in range(h):
        for x in range(w):
            color = px[x, y]
            if color == (0, 0, 0):
                color = (22, 22, 22)
            draw.ellipse(
                [x * scale + pad, y * scale + pad, (x + 1) * scale - pad - 1, (y + 1) * scale - pad - 1],
                fill=color,
            )
    out.save(path)
