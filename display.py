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
MUTED = (90, 90, 90)

ROW_GAP = 1  # blank pixel rows between text rows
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


@dataclass
class Frame:
    title: str
    sections: list[Section]
    error: bool  # last poll failed; data shown may be old


def plain(text: str) -> str:
    """Strip Polish diacritics (the board shows ASCII only)."""
    return text.translate(_PL)


def short_direction(direction: str, abbreviations: dict[str, str]) -> str:
    return plain(abbreviations.get(direction, direction))


def when_label(dep: Departure, now: datetime, section: Section) -> tuple[str, tuple[int, int, int]]:
    """Time column: "3 min", below one minute a blinking "<1 min".

    Live predictions are green. Timetable-only departures (the API gives a
    clock time: a tram not yet at the loop, or a "ghost" bus that may never
    come) use the section's scheduled colour, and its format ("min" or the
    clock time).
    """
    if not dep.realtime and section.scheduled_format == "clock":
        return dep.departure.astimezone(WARSAW).strftime("%H:%M"), section.scheduled_color
    color = LIVE if dep.realtime else section.scheduled_color
    minutes = dep.minutes_left(now)
    if minutes > 0:
        return f"{minutes} min", color
    blink_on = int(now.timestamp()) % 2 == 0
    return ("<1 min" if blink_on else ""), color


# --- rendering ---------------------------------------------------------------

def render(frame: Frame, now: datetime, font: BdfFont, abbreviations: dict[str, str],
           size: tuple[int, int] = (64, 64)) -> Image.Image:
    img = Image.new("RGB", size)
    width, height = size
    pitch = font.height + ROW_GAP

    # header: title left, PEKA clock right
    clock = now.astimezone(WARSAW).strftime("%H:%M:%S")
    font.draw(img, 0, 0, frame.title, TITLE_ERROR if frame.error else TITLE)
    font.draw(img, width - font.width(clock), 0, clock, CLOCK)
    y = pitch

    for section in frame.sections:
        _hline(img, y, SEPARATOR)
        y += 2
        y = _draw_section(img, y, section, now, font, abbreviations, pitch, width)
        if y > height:
            print(f"warning: layout overflows {height}px (y={y})", file=sys.stderr)
    return img


def _upcoming(section: Section, now: datetime) -> list[Departure]:
    return sorted(
        (d for d in section.departures or [] if d.departure >= now - DROP_AFTER),
        key=lambda d: d.departure,
    )[: section.rows]


def render_text(frame: Frame, now: datetime, abbreviations: dict[str, str]) -> list[str]:
    """Plain-text version of the board (dry-run log, copy-pasteable)."""
    out = [f"{frame.title}  {now.astimezone(WARSAW):%H:%M:%S}" + ("  [BLAD POLACZENIA]" if frame.error else "")]
    for section in frame.sections:
        out.append("-" * 24)
        if section.departures is None:
            out.append("brak danych")
            continue
        upcoming = _upcoming(section, now)
        if not upcoming:
            out.append("brak odjazdow")
        for dep in upcoming:
            label, _ = when_label(dep, now, section)
            note = "" if dep.realtime else "  (rozklad)"
            out.append(f"{dep.line:>3} {short_direction(dep.direction, abbreviations):12} {label:>6}{note}")
    return out


def _draw_section(img, y, section: Section, now, font, abbreviations, pitch, width) -> int:
    end_y = y + section.rows * pitch
    if section.departures is None:
        font.draw(img, 0, y, "brak danych", MUTED)
        return end_y

    upcoming = _upcoming(section, now)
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
        options.brightness = max(1, min(int(cfg["brightness"]), 50))
        # Stay root: after the default drop to 'daemon' files under the
        # user's home (fonts, config) may become unreadable.
        options.drop_privileges = False
        self.matrix = RGBMatrix(options=options)
        self.canvas = self.matrix.CreateFrameCanvas()

    def show(self, img: Image.Image, text: list[str] | None = None) -> None:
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

    def show(self, img: Image.Image, text: list[str] | None = None) -> None:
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
