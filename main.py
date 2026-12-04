"""Departure board main loop.

    sudo .venv/bin/python main.py      run on the LED matrix (rgbmatrix lives in .venv)
    python3 main.py --dry-run          draw in the terminal instead
    python3 main.py --png board.png    fetch once, save an enlarged preview, exit
    python3 main.py --dry-run --time 23:45   preview the night screen
    python3 main.py --dry-run --offline      preview the offline timetable (orange)
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time
import tomllib
from datetime import datetime, time as dtime, timedelta
from pathlib import Path

import requests

import art
import display
import timetable
import weather
from peka import WARSAW, Departure, PekaClient, PekaError, ServerClock

log = logging.getLogger("departures")
MIN_POLL_INTERVAL = 30
MIN_WEATHER_INTERVAL = 300
WEATHER_STALE_AFTER = 3600  # seconds; older weather is not shown
HEADER_SWAP_SECONDS = 5  # morning: greeting and weather take turns in the header


class Poller(threading.Thread):
    """Fetches departures and syncs the clock in the background.

    Keeps the last good data per stop, so a network or API failure only
    raises the error flag instead of blanking the board.
    """

    def __init__(self, client: PekaClient, clock: ServerClock, stops: list[dict], api: dict):
        super().__init__(name="poller", daemon=True)
        self.client = client
        self.clock = clock
        self.stops = stops
        self.interval = max(MIN_POLL_INTERVAL, api["poll_interval"])
        self.resync = api["clock_resync"]
        self.stale_after = api["stale_after"]
        self.stopped = threading.Event()
        self._lock = threading.Lock()
        self._data: list[list[Departure] | None] = [None] * len(stops)
        self._fetched_at: list[float | None] = [None] * len(stops)
        self._error = False
        self._next_sync = 0.0
        self.simulate_down = False  # --offline: behave as if PEKA did not answer

    def run(self) -> None:
        while not self.stopped.is_set():
            self.step()
            self.stopped.wait(self.interval)

    def step(self) -> None:
        if self.simulate_down:
            with self._lock:
                self._error = True
            return
        if time.monotonic() >= self._next_sync:
            self.sync_clock()
        self.poll()

    def sync_clock(self) -> None:
        try:
            offset = self.clock.sync()
            log.info("clock synced with PEKA, system clock off by %+.0f ms", offset * 1000)
            self._next_sync = time.monotonic() + self.resync
        except PekaError as exc:
            log.warning("clock sync failed: %s", exc)
            self._next_sync = time.monotonic() + 60

    def poll(self) -> None:
        results: list[list[Departure] | None] = []
        for stop in self.stops:
            try:
                deps = self.client.get_departures(stop["code"])
            except PekaError as exc:
                log.warning("poll %s failed: %s", stop["code"], exc)
                results.append(None)
                continue
            lines = set(stop.get("lines") or [])
            results.append([d for d in deps if not lines or d.line in lines])

        now = time.monotonic()
        with self._lock:
            for i, deps in enumerate(results):
                if deps is not None:
                    self._data[i] = deps
                    self._fetched_at[i] = now
            self._error = any(r is None for r in results)

    def snapshot(self) -> tuple[list[list[Departure] | None], bool]:
        """Current data per stop (None when missing or older than stale_after)."""
        now = time.monotonic()
        with self._lock:
            data = [
                deps if at is not None and now - at <= self.stale_after else None
                for deps, at in zip(self._data, self._fetched_at)
            ]
            return data, self._error


class WeatherPoller(threading.Thread):
    """Fetches the current weather every `interval` seconds in the background."""

    def __init__(self, cfg: dict, timeout: float):
        super().__init__(name="weather", daemon=True)
        self.cfg = cfg
        self.timeout = timeout
        self.interval = max(MIN_WEATHER_INTERVAL, cfg["interval"])
        self.session = requests.Session()
        self.stopped = threading.Event()
        self._lock = threading.Lock()
        self._weather: weather.Weather | None = None
        self._fetched_at: float | None = None

    def run(self) -> None:
        while not self.stopped.is_set():
            self.step()
            self.stopped.wait(self.interval)

    def step(self) -> None:
        try:
            w = weather.fetch(self.cfg["latitude"], self.cfg["longitude"], self.timeout, self.session)
        except weather.WeatherError as exc:
            log.warning("%s", exc)
            return
        log.info("weather: %s, code %d, wind %.0f km/h", w.label(), w.code, w.wind_kmh)
        with self._lock:
            self._weather, self._fetched_at = w, time.monotonic()

    def snapshot(self) -> weather.Weather | None:
        with self._lock:
            if self._fetched_at is None or time.monotonic() - self._fetched_at > WEATHER_STALE_AFTER:
                return None
            return self._weather


class TimetableUpdater(threading.Thread):
    """Keeps the offline GTFS timetable fresh: downloads it when missing,
    when it is about to expire, and once every night at `update_hour`."""

    CHECK_EVERY = 1800  # seconds

    def __init__(self, cfg: dict, codes: set[str]):
        super().__init__(name="timetable", daemon=True)
        self.path = cfg["cache"]
        self.update_hour = cfg["update_hour"]
        self.codes = codes
        self.stopped = threading.Event()
        self._lock = threading.Lock()
        self._timetable = timetable.Timetable.load(self.path)

    def run(self) -> None:
        while not self.stopped.is_set():
            self.step()
            self.stopped.wait(self.CHECK_EVERY)

    def needs_update(self) -> bool:
        tt = self.current()
        if tt is None or not tt.has_stops(self.codes):
            return True
        now = datetime.now(WARSAW)
        if not tt.covers(now.date() + timedelta(days=1)):  # feed ends tomorrow
            return True
        return now - tt.generated > timedelta(hours=20) and now.hour == self.update_hour

    def step(self) -> None:
        if not self.needs_update():
            return
        try:
            data = timetable.update(self.path, self.codes)
        except timetable.TimetableError as exc:
            log.warning("%s", exc)
            return
        log.info("timetable updated: feed %s, %s..%s", data["feed"], data["first_day"], data["last_day"])
        with self._lock:
            self._timetable = timetable.Timetable(data)

    def current(self) -> timetable.Timetable | None:
        with self._lock:
            return self._timetable


DATE_FORMAT = "{weekday} %d/%m/%y"
TIMETABLE_DEFAULTS = {
    "enabled": True,
    "cache": "cache/timetable.json",
    "update_hour": 3,
}
FALLBACK_WINDOW = timedelta(minutes=99)  # offline departures shown up to this far ahead

WEATHER_DEFAULTS = {
    "enabled": True,
    "latitude": 52.42,
    "longitude": 16.88,
    "interval": 600,
    "windy_kmh": 30,
}

SCHEDULE_DEFAULTS = {
    "morning_start": "04:00",
    "day_start": "09:00",
    "night_start": "23:30",
    "morning_brightness": 20,
    "night_brightness": 10,
    "morning_text": "dzien dobry",
    "morning_greetings": ["Hej!", "Hejka", "Czesc", "Siema", "Witaj", "Halo!"],
    "night_text": "dobranoc",
}
# outside the day period, the clock screen replaces the board when nothing
# departs within this time
CLOCK_SCREEN_LOOKAHEAD = timedelta(minutes=60)


def load_config(path: Path) -> dict:
    with path.open("rb") as f:
        cfg = tomllib.load(f)
    cfg["display"].setdefault("date_format", DATE_FORMAT)
    for key in ("font", "big_font", "text_font"):
        font = Path(cfg["display"][key])
        cfg["display"][key] = font if font.is_absolute() else path.parent / font
    sched = {**SCHEDULE_DEFAULTS, **cfg.get("schedule", {})}
    for key in ("morning_start", "day_start", "night_start"):
        try:
            sched[key] = datetime.strptime(sched[key], "%H:%M").time()
        except ValueError:
            raise SystemExit(f"{path}: schedule.{key} must look like HH:MM") from None
    cfg["schedule"] = sched
    cfg["weather"] = {**WEATHER_DEFAULTS, **cfg.get("weather", {})}
    tt = {**TIMETABLE_DEFAULTS, **cfg.get("timetable", {})}
    cache = Path(tt["cache"])
    tt["cache"] = cache if cache.is_absolute() else path.parent / cache
    cfg["timetable"] = tt
    for stop in cfg["stops"]:
        fmt = stop.setdefault("scheduled_format", "min")
        if fmt not in ("min", "clock"):
            raise SystemExit(f"{path}: stop {stop['code']}: scheduled_format must be 'min' or 'clock'")
        stop["scheduled_color"] = tuple(stop.get("scheduled_color", display.SCHEDULED))
        if not isinstance(stop.setdefault("min_minutes", 0), int) or stop["min_minutes"] < 0:
            raise SystemExit(f"{path}: stop {stop['code']}: min_minutes must be a whole number >= 0")
    return cfg


def _in_window(t: dtime, start: dtime, end: dtime) -> bool:
    return start <= t < end if start <= end else (t >= start or t < end)


def period_at(t: dtime, sched: dict) -> str:
    """'morning', 'night' or 'day' for a Warsaw wall-clock time."""
    if _in_window(t, sched["morning_start"], sched["day_start"]):
        return "morning"
    if _in_window(t, sched["night_start"], sched["morning_start"]):
        return "night"
    return "day"


def _show_weather(frame: display.Frame, w: weather.Weather, windy_kmh: float) -> None:
    frame.title = w.label()
    frame.title_icon = art.WEATHER_ICONS[w.kind(windy_kmh)]
    frame.title_color = display.temperature_color(w.temperature)


WEEKDAYS = ("Pn", "Wt", "Sr", "Cz", "Pt", "Sb", "Nd")  # no descenders: fits the bottom row


def date_text(local: datetime, fmt: str) -> str:
    """strftime with {weekday} as a short Polish day name, e.g. "Pt 04/12/26"."""
    return local.strftime(fmt.replace("{weekday}", WEEKDAYS[local.weekday()]))


def build_frame(cfg: dict, poller: Poller, now: datetime,
                current_weather: weather.Weather | None = None,
                offline: timetable.Timetable | None = None) -> tuple[display.Frame, int]:
    """The frame to draw at `now` and the brightness to draw it with."""
    data, error = poller.snapshot()
    sections = []
    for s, deps in zip(cfg["stops"], data):
        fallback = False
        if deps is None and offline is not None:
            # no fresh PEKA data: count down from the offline timetable instead
            deps = offline.departures(s["code"], now, FALLBACK_WINDOW, set(s.get("lines") or []))
            fallback = deps is not None
        sections.append(display.Section(
            rows=s["rows"],
            departures=deps,
            scheduled_format=s["scheduled_format"],
            scheduled_color=s["scheduled_color"],
            min_minutes=s["min_minutes"],
            fallback=fallback,
        ))
    frame = display.Frame(title=cfg["display"]["title"], sections=sections, error=error)
    local = now.astimezone(WARSAW)
    if cfg["display"]["date_format"]:
        frame.date_text = date_text(local, cfg["display"]["date_format"])

    # the header shows the weather (icon + temperature) instead of the title
    windy = cfg["weather"]["windy_kmh"]
    if current_weather:
        _show_weather(frame, current_weather, windy)

    sched = cfg["schedule"]
    period = period_at(local.time(), sched)
    if period == "day":
        return frame, cfg["matrix"]["brightness"]

    if period == "morning":
        # small greeting + icon in the header, taking turns with the weather,
        # so all departure rows stay; greeting and icon change every 15 minutes
        pick = art.morning_pick(local, sched["morning_greetings"])
        greeting_turn = int(now.timestamp()) // HEADER_SWAP_SECONDS % 2 == 0
        if greeting_turn or not current_weather:
            frame.title, frame.title_icon = pick.greeting, pick.icon
            frame.title_color = display.GREETING_MORNING
        frame.greeting, frame.greeting_color = sched["morning_text"], display.GREETING_MORNING
        frame.big_icons = pick.big_icons
    else:
        frame.greeting, frame.greeting_color = sched["night_text"], display.GREETING_NIGHT
        frame.night_scene = art.night_scene(art.night_of(local))
    # nothing coming soon (before the first / after the last run): clock screen
    if not display.departures_within(sections, now, CLOCK_SCREEN_LOOKAHEAD):
        frame.clock_screen = True
    return frame, sched[f"{period}_brightness"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Poznan departures LED board")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.toml"))
    parser.add_argument("--dry-run", action="store_true", help="draw in the terminal, no matrix")
    parser.add_argument("--png", type=Path, help="fetch once, save a preview PNG and exit")
    parser.add_argument("--time", metavar="HH:MM",
                        help="pretend the clock shows this time (to preview night/morning mode)")
    parser.add_argument("--scene", choices=sorted(art.NIGHT_SCENES),
                        help="force this night scene (preview; use with --time 23:50)")
    parser.add_argument("--offline", action="store_true",
                        help="pretend PEKA is down (preview the offline timetable)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    cfg = load_config(args.config)
    fonts = display.Fonts(
        board=display.BdfFont(cfg["display"]["font"]),
        big=display.BdfFont(cfg["display"]["big_font"]),
        text=display.BdfFont(cfg["display"]["text_font"]),
    )
    abbreviations = cfg.get("abbreviations", {})
    client = PekaClient(timeout=cfg["api"]["timeout"])
    clock = ServerClock(client)
    poller = Poller(client, clock, cfg["stops"], cfg["api"])
    weather_poller = (WeatherPoller(cfg["weather"], cfg["api"]["timeout"])
                      if cfg["weather"]["enabled"] else None)
    updater = (TimetableUpdater(cfg["timetable"], {s["code"] for s in cfg["stops"]})
               if cfg["timetable"]["enabled"] else None)
    if args.offline:
        poller.simulate_down = True

    shift = timedelta(0)
    if args.time:
        target = datetime.strptime(args.time, "%H:%M").time()
        real = clock.now().astimezone(WARSAW)
        shift = datetime.combine(real.date(), target, WARSAW) - real

    def next_frame(with_text: bool = False):
        now = clock.now() + shift
        current_weather = weather_poller.snapshot() if weather_poller else None
        offline = updater.current() if updater else None
        frame, brightness = build_frame(cfg, poller, now, current_weather, offline)
        if args.scene and frame.night_scene:
            frame.night_scene = args.scene
        size = (cfg["matrix"]["cols"], cfg["matrix"]["rows"])
        img = display.render(frame, now, fonts, abbreviations, size)
        text = display.render_text(frame, now, fonts, abbreviations, size) if with_text else None
        return img, text, brightness

    if args.png:
        poller.step()
        if weather_poller:
            weather_poller.step()
        if updater:
            updater.step()
        img, text, brightness = next_frame(with_text=True)
        display.save_preview(img, args.png)
        print("\n".join(text + [f"jasnosc: {brightness}"]))
        print(f"saved {args.png}")
        return 0

    output = display.TerminalOutput() if args.dry_run else display.MatrixOutput(cfg["matrix"])
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    poller.start()
    if weather_poller:
        weather_poller.start()
    if updater:
        updater.start()
    try:
        while not stop.is_set():
            img, text, brightness = next_frame(with_text=args.dry_run)
            output.set_brightness(brightness)
            output.show(img, text)
            # wake up right after the next full second of the PEKA clock
            stop.wait(1.0 - clock.timestamp() % 1.0 + 0.01)
    except KeyboardInterrupt:
        pass
    finally:
        poller.stopped.set()
        if weather_poller:
            weather_poller.stopped.set()
        if updater:
            updater.stopped.set()
        output.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
