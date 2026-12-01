"""Offline timetable from the ZTM Poznan GTFS feed, used when PEKA is down.

The feed (~10 MB zip) is downloaded once a day and reduced to the departures
of the configured bollards, stored as a small JSON file. GTFS stop_code is
the PEKA bollard code, and GTFS trip_headsign matches PEKA direction names.

    python3 timetable.py update               download the feed, rebuild the cache
    python3 timetable.py show OGDY06 [193]    next departures from the cache
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sys
import tempfile
import tomllib
import zipfile
from bisect import bisect_left
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import requests

from peka import WARSAW, Departure

GTFS_URL = "https://www.ztm.poznan.pl/pl/dla-deweloperow/getGTFSFile"


class TimetableError(Exception):
    pass


# --- building the cache ------------------------------------------------------

def _rows(z: zipfile.ZipFile, name: str):
    with z.open(name) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig"))


def _seconds(hms: str) -> int:
    # GTFS times may exceed 24:00:00 (trips after midnight of the service day)
    h, m, s = (int(v) for v in hms.split(":"))
    return h * 3600 + m * 60 + s


def _ymd(value: str) -> date:
    return datetime.strptime(value, "%Y%m%d").date()


def build(zip_path: str | Path, codes: set[str]) -> dict:
    """Departures of the bollards `codes` from a GTFS zip, as a JSON-able dict."""
    with zipfile.ZipFile(zip_path) as z:
        stop_code = {r["stop_id"]: r["stop_code"] for r in _rows(z, "stops.txt") if r["stop_code"] in codes}

        times = []  # (trip_id, seconds, code); stop_times.txt is big, so stream it
        for r in _rows(z, "stop_times.txt"):
            code = stop_code.get(r["stop_id"])
            if code and r.get("pickup_type", "0") != "1":
                times.append((r["trip_id"], _seconds(r["departure_time"]), code))

        wanted = {t[0] for t in times}
        trips = {r["trip_id"]: r for r in _rows(z, "trips.txt") if r["trip_id"] in wanted}
        routes = {r["route_id"]: r["route_short_name"] for r in _rows(z, "routes.txt")}

        services: dict[str, set[date]] = {}
        for r in _rows(z, "calendar.txt"):
            day, end = _ymd(r["start_date"]), _ymd(r["end_date"])
            weekdays = [r[d] == "1" for d in
                        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")]
            days = services.setdefault(r["service_id"], set())
            while day <= end:
                if weekdays[day.weekday()]:
                    days.add(day)
                day += timedelta(days=1)
        if "calendar_dates.txt" in z.namelist():
            for r in _rows(z, "calendar_dates.txt"):
                days = services.setdefault(r["service_id"], set())
                (days.add if r["exception_type"] == "1" else days.discard)(_ymd(r["date"]))

    stops: dict[str, list] = {code: [] for code in codes}
    for trip_id, seconds, code in times:
        trip = trips[trip_id]
        stops[code].append([seconds, routes.get(trip["route_id"], trip["route_id"]),
                            trip["trip_headsign"], trip["service_id"]])
    for entries in stops.values():
        entries.sort()

    all_days = [d for days in services.values() for d in days]
    if not all_days:
        raise TimetableError("GTFS feed has no service days")
    return {
        "generated": datetime.now(timezone.utc).isoformat(),
        "first_day": min(all_days).isoformat(),
        "last_day": max(all_days).isoformat(),
        "services": {sid: sorted(d.isoformat() for d in days) for sid, days in services.items()},
        "stops": stops,
    }


def update(cache: Path, codes: set[str], url: str = GTFS_URL, timeout: float = 60) -> dict:
    """Download the feed and rewrite the cache atomically. Raises TimetableError."""
    cache.parent.mkdir(parents=True, exist_ok=True)
    fd, zip_path = tempfile.mkstemp(suffix=".zip", dir=cache.parent)
    try:
        with os.fdopen(fd, "wb") as f, requests.get(url, stream=True, timeout=timeout) as resp:
            resp.raise_for_status()
            for chunk in resp.iter_content(1 << 16):
                f.write(chunk)
        data = build(zip_path, codes)
        disposition = resp.headers.get("Content-Disposition", "")
        match = re.search(r'filename="?([^";]+)', disposition)
        data["feed"] = match.group(1) if match else ""
        tmp = cache.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, cache)
        return data
    except (requests.RequestException, OSError, zipfile.BadZipFile, KeyError, ValueError) as exc:
        raise TimetableError(f"timetable update: {exc}") from exc
    finally:
        Path(zip_path).unlink(missing_ok=True)


# --- using the cache ---------------------------------------------------------------

class Timetable:
    def __init__(self, data: dict):
        self.generated = datetime.fromisoformat(data["generated"])
        self.first_day = date.fromisoformat(data["first_day"])
        self.last_day = date.fromisoformat(data["last_day"])
        self.feed = data.get("feed", "")
        self._services = {sid: set(days) for sid, days in data["services"].items()}
        self._stops = data["stops"]
        self._by_day: dict[tuple[str, str], tuple[list[int], list]] = {}

    @classmethod
    def load(cls, path: Path) -> Timetable | None:
        try:
            return cls(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError):
            return None

    def has_stops(self, codes: set[str]) -> bool:
        return codes <= self._stops.keys()

    def covers(self, day: date) -> bool:
        return self.first_day <= day <= self.last_day

    def _day(self, code: str, day: date) -> tuple[list[int], list]:
        """(sorted seconds, entries) of one service day, memoised."""
        key = (code, day.isoformat())
        if key not in self._by_day:
            entries = [e for e in self._stops.get(code, []) if key[1] in self._services.get(e[3], ())]
            self._by_day = {k: v for k, v in self._by_day.items() if k[1] >= (day - timedelta(days=2)).isoformat()}
            self._by_day[key] = ([e[0] for e in entries], entries)
        return self._by_day[key]

    def departures(self, code: str, now: datetime, within: timedelta,
                   lines: set[str] | None = None) -> list[Departure] | None:
        """Scheduled departures between now and now + within.

        None means "unknown" rather than "no departures": the feed does not
        cover today, or has no trips at all from this bollard today (e.g. the
        ZTM feed sometimes lacks Sunday trips).
        """
        local = now.astimezone(WARSAW)
        if not self.covers(local.date()) or not self._day(code, local.date())[1]:
            return None
        out = []
        for offset in (-1, 0, 1):  # yesterday: times past 24:00; tomorrow: after midnight
            day = local.date() + timedelta(days=offset)
            midnight = datetime.combine(day, time(0), WARSAW)
            lo = int((now - midnight).total_seconds()) - 60
            secs, entries = self._day(code, day)
            for seconds, line, headsign, _ in entries[bisect_left(secs, lo):]:
                when = (midnight + timedelta(seconds=seconds)).astimezone(timezone.utc)
                if when > now + within:
                    break
                if lines and line not in lines:
                    continue
                minutes = max(0, int((when - now).total_seconds() // 60))
                out.append(Departure(line, headsign, when, minutes, realtime=False, on_stop=False))
        return sorted(out, key=lambda d: d.departure)


# --- CLI -----------------------------------------------------------------------------

def _config(path: Path) -> tuple[Path, set[str]]:
    with path.open("rb") as f:
        cfg = tomllib.load(f)
    cache = Path(cfg.get("timetable", {}).get("cache", "cache/timetable.json"))
    return (cache if cache.is_absolute() else path.parent / cache), {s["code"] for s in cfg["stops"]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline GTFS timetable")
    parser.add_argument("--config", type=Path, default=Path(__file__).with_name("config.toml"))
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("update", help="download the GTFS feed and rebuild the cache")
    p = sub.add_parser("show", help="next departures of a bollard from the cache")
    p.add_argument("code")
    p.add_argument("lines", nargs="*")
    args = parser.parse_args(argv)

    cache, codes = _config(args.config)
    if args.cmd == "update":
        try:
            data = update(cache, codes)
        except TimetableError as exc:
            print(exc, file=sys.stderr)
            return 2
        counts = ", ".join(f"{c}: {len(e)}" for c, e in data["stops"].items())
        print(f"{cache}: feed {data['feed']} {data['first_day']}..{data['last_day']} ({counts})")
        return 0

    tt = Timetable.load(cache)
    if tt is None:
        print(f"No timetable at {cache}, run: python3 timetable.py update", file=sys.stderr)
        return 1
    now = datetime.now(timezone.utc)
    deps = tt.departures(args.code, now, timedelta(hours=3), set(args.lines) or None)
    if deps is None:
        print(f"Timetable covers {tt.first_day}..{tt.last_day}, not today.")
        return 1
    for d in deps[:15]:
        print(f"{d.line:>4}  {d.direction:28} {d.minutes_left(now):>3} min  "
              f"{d.departure.astimezone(WARSAW):%H:%M}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
