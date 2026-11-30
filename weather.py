"""Current weather from Open-Meteo (free, no API key).

    python3 weather.py [latitude longitude]    print the current weather
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

import requests

API_URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather codes -> icon kind (see art.WEATHER_ICONS)
_KINDS = {
    0: "clear", 1: "clear", 2: "partly", 3: "cloud",
    45: "fog", 48: "fog",
    **{c: "rain" for c in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82)},
    **{c: "snow" for c in (71, 73, 75, 77, 85, 86)},
    **{c: "storm" for c in (95, 96, 99)},
}


class WeatherError(Exception):
    pass


@dataclass(frozen=True)
class Weather:
    temperature: float  # degrees Celsius
    code: int  # WMO weather code
    wind_kmh: float
    is_day: bool

    def kind(self, windy_kmh: float) -> str:
        """Icon kind: clear/moon/partly/cloud/fog/rain/snow/storm/wind.

        Strong wind wins over clear or cloudy skies, not over rain or snow.
        """
        kind = _KINDS.get(self.code, "cloud")
        if kind in ("clear", "partly", "cloud") and self.wind_kmh >= windy_kmh:
            return "wind"
        if kind == "clear" and not self.is_day:
            return "moon"
        return kind

    def label(self) -> str:
        t = round(self.temperature)
        return f"{0 if t == 0 else t}°C"  # no "-0"


def fetch(latitude: float, longitude: float, timeout: float = 10.0,
          session: requests.Session | None = None) -> Weather:
    try:
        resp = (session or requests).get(
            API_URL,
            params={
                "latitude": latitude,
                "longitude": longitude,
                "current": "temperature_2m,weather_code,wind_speed_10m,is_day",
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        cur = resp.json()["current"]
        return Weather(
            temperature=float(cur["temperature_2m"]),
            code=int(cur["weather_code"]),
            wind_kmh=float(cur["wind_speed_10m"]),
            is_day=bool(cur["is_day"]),
        )
    except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
        raise WeatherError(f"weather: {exc}") from exc


if __name__ == "__main__":
    lat, lon = (float(v) for v in sys.argv[1:3]) if len(sys.argv) >= 3 else (52.42, 16.88)
    try:
        w = fetch(lat, lon)
    except WeatherError as exc:
        print(exc, file=sys.stderr)
        sys.exit(2)
    print(f"{w.label()}  code {w.code}  wind {w.wind_kmh:.0f} km/h  "
          f"{'day' if w.is_day else 'night'}  -> {w.kind(30)}")
