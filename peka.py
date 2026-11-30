"""Client for the unofficial PEKA Virtual Monitor API (Poznan public transport).

Verified behaviour (2026-11):
- Every call is a POST to /vm/method.vm with form fields `method` and `p0`
  (a JSON string). The `ts` query param is a cache buster.
- The Content-Type header MUST declare charset=UTF-8, otherwise any pattern
  containing Polish letters silently matches nothing.
- Success responses look like {"success": ...}, failures like
  {"failure": "brak"}, unknown methods return {}. HTTP status is always 200.
- getTimes "departure" carries a "Z" suffix but is Warsaw local time.
- Naming trap: getBollardsByStopPoint returns each bollard with `symbol` and
  `tag`. getTimes expects the bollard's `tag` value under the key "symbol"
  (and echoes the two fields swapped). In this module that value is called
  the bollard `code`.

CLI:
    python3 peka.py search <pattern>     find stops (case-insensitive substring)
    python3 peka.py bollards <stop>      list bollards (codes) of a stop
    python3 peka.py times <code>         upcoming departures from a bollard
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import requests

API_URL = "https://www.peka.poznan.pl/vm/method.vm"
HEADERS = {
    "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
    "User-Agent": "poznan-departures-led/0.1",
}
WARSAW = ZoneInfo("Europe/Warsaw")


class PekaError(Exception):
    """Network failure or an unexpected/failed API response."""


@dataclass(frozen=True)
class Stop:
    symbol: str
    name: str


@dataclass(frozen=True)
class Bollard:
    code: str  # value accepted by getTimes ("tag" in the bollards listing)
    symbol: str
    name: str
    routes: list[tuple[str, str]] = field(default_factory=list)  # (line, direction)


@dataclass(frozen=True)
class Departure:
    line: str
    direction: str
    departure: datetime  # timezone-aware, UTC
    minutes: int  # as reported by the server at fetch time
    realtime: bool  # False = timetable estimate only
    on_stop: bool  # vehicle is currently at the stop

    def minutes_left(self, now: datetime | None = None) -> int:
        """Minutes until departure, recomputed so cached data stays accurate."""
        now = now or datetime.now(timezone.utc)
        return max(0, int((self.departure - now).total_seconds() // 60))


class PekaClient:
    def __init__(self, timeout: float = 10.0, session: requests.Session | None = None):
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update(HEADERS)

    def _call(self, method: str, params: dict):
        try:
            resp = self.session.post(
                API_URL,
                params={"ts": int(time.time() * 1000)},
                data={"method": method, "p0": json.dumps(params, ensure_ascii=False)},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise PekaError(f"{method}: {exc}") from exc

        if not isinstance(payload, dict):
            raise PekaError(f"{method}: unexpected response {payload!r}")
        if "success" in payload:
            return payload["success"]
        if "failure" in payload:
            raise PekaError(f"{method}: API failure {payload['failure']!r}")
        raise PekaError(f"{method}: unexpected response {payload!r}")

    def find_stops(self, pattern: str) -> list[Stop]:
        result = self._call("getStopPoints", {"pattern": pattern})
        return [Stop(symbol=s["symbol"], name=s["name"]) for s in result]

    def get_bollards(self, stop_name: str) -> list[Bollard]:
        """Bollards of a stop; `stop_name` must be the exact name from find_stops."""
        result = self._call("getBollardsByStopPoint", {"name": stop_name})
        bollards = []
        for entry in result.get("bollards", []):
            b = entry["bollard"]
            routes = sorted(
                {(d["lineName"], d["direction"]) for d in entry.get("directions", [])},
                key=lambda r: (_line_sort_key(r[0]), r[1]),
            )
            bollards.append(Bollard(code=b["tag"], symbol=b["symbol"], name=b["name"], routes=routes))
        return bollards

    def get_departures(self, code: str) -> list[Departure]:
        result = self._call("getTimes", {"symbol": code})
        return [
            Departure(
                line=t["line"],
                direction=t["direction"],
                departure=_parse_departure(t["departure"]),
                minutes=int(t["minutes"]),
                realtime=bool(t.get("realTime")),
                on_stop=bool(t.get("onStopPoint")),
            )
            for t in result.get("times", [])
        ]


def _parse_departure(value: str) -> datetime:
    # e.g. "2026-11-30T22:23:00.000Z". Despite the "Z" suffix this is Warsaw
    # local time (verified against the server's "minutes" field), so drop the
    # suffix and attach the real zone.
    naive = datetime.fromisoformat(value.rstrip("Z").split("+")[0])
    return naive.replace(tzinfo=WARSAW).astimezone(timezone.utc)


def _line_sort_key(line: str):
    return (0, int(line), "") if line.isdigit() else (1, 0, line)


# --- CLI -------------------------------------------------------------------

def _cmd_search(client: PekaClient, args) -> int:
    stops = client.find_stops(args.pattern)
    if not stops:
        print("No stops found.")
        return 1
    for s in stops:
        print(f"{s.symbol:8} {s.name}")
    return 0


def _cmd_bollards(client: PekaClient, args) -> int:
    name = args.stop
    stops = client.find_stops(name)
    exact = [s for s in stops if s.name.lower() == name.lower()]
    if exact:
        name = exact[0].name
    elif len(stops) == 1:
        name = stops[0].name
    elif stops:
        print("Ambiguous stop name, pick one:")
        for s in stops:
            print(f"  {s.name}")
        return 1
    else:
        print("No stops found.")
        return 1

    bollards = client.get_bollards(name)
    print(f"{name}: {len(bollards)} bollards\n")
    for b in bollards:
        print(f"code {b.code}  (symbol {b.symbol})")
        by_line: dict[str, list[str]] = {}
        for line, direction in b.routes:
            by_line.setdefault(line, []).append(direction)
        for line, dirs in by_line.items():
            print(f"    {line:>4} -> {', '.join(dirs)}")
        print()
    return 0


def _cmd_times(client: PekaClient, args) -> int:
    deps = client.get_departures(args.code)
    if not deps:
        print("No departures.")
        return 1
    now = datetime.now(timezone.utc)
    for d in deps:
        local = d.departure.astimezone().strftime("%H:%M")
        flags = ("RT" if d.realtime else "  ") + (" @STOP" if d.on_stop else "")
        print(f"{d.line:>4}  {d.direction:28} {d.minutes_left(now):>3} min  {local}  {flags}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PEKA Virtual Monitor CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("search", help="find stops by name fragment")
    p.add_argument("pattern")
    p = sub.add_parser("bollards", help="list bollard codes of a stop")
    p.add_argument("stop")
    p = sub.add_parser("times", help="show departures for a bollard code")
    p.add_argument("code")
    args = parser.parse_args(argv)

    client = PekaClient()
    handler = {"search": _cmd_search, "bollards": _cmd_bollards, "times": _cmd_times}[args.cmd]
    try:
        return handler(client, args)
    except PekaError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
