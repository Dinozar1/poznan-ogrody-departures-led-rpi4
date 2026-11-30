"""Departure board main loop.

    sudo .venv/bin/python main.py      run on the LED matrix (rgbmatrix lives in .venv)
    python3 main.py --dry-run          draw in the terminal instead
    python3 main.py --png board.png    fetch once, save an enlarged preview, exit
"""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time
import tomllib
from pathlib import Path

import display
from peka import Departure, PekaClient, PekaError, ServerClock

log = logging.getLogger("departures")
MIN_POLL_INTERVAL = 30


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

    def run(self) -> None:
        while not self.stopped.is_set():
            self.step()
            self.stopped.wait(self.interval)

    def step(self) -> None:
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


def load_config(path: Path) -> dict:
    with path.open("rb") as f:
        cfg = tomllib.load(f)
    font = Path(cfg["display"]["font"])
    cfg["display"]["font"] = font if font.is_absolute() else path.parent / font
    for stop in cfg["stops"]:
        fmt = stop.setdefault("scheduled_format", "min")
        if fmt not in ("min", "clock"):
            raise SystemExit(f"{path}: stop {stop['code']}: scheduled_format must be 'min' or 'clock'")
        stop["scheduled_color"] = tuple(stop.get("scheduled_color", display.SCHEDULED))
    return cfg


def build_frame(cfg: dict, poller: Poller) -> display.Frame:
    data, error = poller.snapshot()
    sections = [
        display.Section(
            rows=s["rows"],
            departures=d,
            scheduled_format=s["scheduled_format"],
            scheduled_color=s["scheduled_color"],
        )
        for s, d in zip(cfg["stops"], data)
    ]
    return display.Frame(title=cfg["display"]["title"], sections=sections, error=error)


def main() -> int:
    parser = argparse.ArgumentParser(description="Poznan departures LED board")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.toml"))
    parser.add_argument("--dry-run", action="store_true", help="draw in the terminal, no matrix")
    parser.add_argument("--png", type=Path, help="fetch once, save a preview PNG and exit")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    cfg = load_config(args.config)
    font = display.BdfFont(cfg["display"]["font"])
    abbreviations = cfg.get("abbreviations", {})
    client = PekaClient(timeout=cfg["api"]["timeout"])
    clock = ServerClock(client)
    poller = Poller(client, clock, cfg["stops"], cfg["api"])

    def frame_image(with_text: bool = False):
        now = clock.now()
        frame = build_frame(cfg, poller)
        img = display.render(frame, now, font, abbreviations,
                             size=(cfg["matrix"]["cols"], cfg["matrix"]["rows"]))
        return img, (display.render_text(frame, now, abbreviations) if with_text else None)

    if args.png:
        poller.step()
        img, text = frame_image(with_text=True)
        display.save_preview(img, args.png)
        print("\n".join(text))
        print(f"saved {args.png}")
        return 0

    output = display.TerminalOutput() if args.dry_run else display.MatrixOutput(cfg["matrix"])
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    poller.start()
    try:
        while not stop.is_set():
            output.show(*frame_image(with_text=args.dry_run))
            # wake up right after the next full second of the PEKA clock
            stop.wait(1.0 - clock.timestamp() % 1.0 + 0.01)
    except KeyboardInterrupt:
        pass
    finally:
        poller.stopped.set()
        output.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
