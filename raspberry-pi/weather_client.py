#!/usr/bin/env python3
"""Zero-dependency Open-Meteo weather client for Raspberry Pi 3.

Fetches live current weather and 7-day daily forecast in imperial units (°F, mph)
using the free, no-API-key Open-Meteo API, caches responses in memory, and persists
the user's selected location in a local gitignored `weather_location.json` file.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# Two-letter US state abbreviations so queries like "Columbus, OH" match the exact state.
US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}

US_STATE_TO_ABBR = {name.lower(): abbr for abbr, name in US_STATES.items()}

LAT_LON_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def describe_wmo_code(code: int, is_day: bool = True) -> tuple[str, str]:
    """Map a WMO weather interpretation code to `(condition_label, icon_key)`."""
    if code == 0:
        return ("Clear", "clear_day" if is_day else "clear_night")
    if code == 1:
        return ("Mostly Clear", "clear_day" if is_day else "clear_night")
    if code == 2:
        return ("Partly Cloudy", "partly_cloudy_day" if is_day else "partly_cloudy_night")
    if code == 3:
        return ("Overcast", "cloudy")
    if code in (45, 48):
        return ("Foggy", "fog")
    if code in (51, 53, 55, 56, 57):
        return ("Drizzle", "rain")
    if code in (61, 63, 65, 66, 67):
        return ("Rain", "rain")
    if code in (71, 73, 75, 77, 85, 86):
        return ("Snow", "snow")
    if code in (80, 81, 82):
        return ("Showers", "rain")
    if code in (95, 96, 99):
        return ("Thunderstorm", "storm")
    return ("Cloudy", "cloudy")


def _format_location_name(item: dict[str, Any]) -> str:
    """Build a concise display label (e.g., 'Columbus, OH' or 'London, GB') from geocoding JSON."""
    city = str(item.get("name") or "").strip()
    admin1 = str(item.get("admin1") or "").strip()
    country_code = str(item.get("country_code") or "").strip().upper()
    if country_code == "US" and admin1:
        abbr = US_STATE_TO_ABBR.get(admin1.lower(), admin1)
        return f"{city}, {abbr}" if city else abbr
    if admin1 and city and admin1.lower() != city.lower():
        return f"{city}, {admin1}"
    if country_code and city:
        return f"{city}, {country_code}"
    return city or "Saved Location"


def geocode_location(query: str, timeout_seconds: int = 10) -> dict[str, Any]:
    """Resolve a city/state, ZIP code, or 'lat, lon' string into `{name, latitude, longitude}`."""
    cleaned = query.strip()
    if not cleaned:
        raise ValueError("Location cannot be empty.")

    # Direct 'lat, lon' entry support (e.g., "39.9612, -82.9988")
    m = LAT_LON_RE.match(cleaned)
    if m:
        lat = float(m.group(1))
        lon = float(m.group(2))
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError("Latitude must be -90..90 and longitude -180..180.")
        return {
            "name": f"{lat:.2f}, {lon:.2f}",
            "latitude": round(lat, 4),
            "longitude": round(lon, 4),
        }

    # Split optional "City, State" / "City, Country" hint for better disambiguation.
    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    search_name = parts[0]
    region_hint = parts[1] if len(parts) > 1 else ""
    expanded_state = US_STATES.get(region_hint.upper(), region_hint).lower() if region_hint else ""

    params = urlencode(
        {
            "name": search_name,
            "count": 10,
            "language": "en",
            "format": "json",
        }
    )
    req = Request(
        f"{OPEN_METEO_GEOCODE_URL}?{params}",
        headers={"User-Agent": "HealthBridge-Pi/1.0"},
    )
    try:
        with urlopen(req, timeout=timeout_seconds) as resp:
            payload = json.loads(resp.read(1024 * 1024).decode("utf-8"))
    except (URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not look up location ({type(exc).__name__}).") from exc

    results = payload.get("results") or []
    if not results:
        raise ValueError(f"No matching location found for \"{cleaned}\".")

    chosen = results[0]
    if expanded_state:
        for item in results:
            admin1 = str(item.get("admin1") or "").lower()
            country = str(item.get("country") or "").lower()
            cc = str(item.get("country_code") or "").lower()
            if (
                admin1 == expanded_state
                or expanded_state in admin1
                or country == expanded_state
                or cc == region_hint.lower()
            ):
                chosen = item
                break

    return {
        "name": _format_location_name(chosen),
        "latitude": round(float(chosen["latitude"]), 4),
        "longitude": round(float(chosen["longitude"]), 4),
    }


def _fmt_iso_clock(iso_str: str | None) -> str | None:
    """Format an Open-Meteo local ISO timestamp ('2026-12-28T07:51') as '7:51 AM'."""
    if not iso_str:
        return None
    raw = str(iso_str).strip()
    try:
        dt = datetime.fromisoformat(raw)
        hour12 = dt.hour % 12 or 12
        period = "PM" if dt.hour >= 12 else "AM"
        return f"{hour12}:{dt.minute:02d} {period}"
    except ValueError:
        return None


def _wmo_severity(code: int) -> int:
    """Rank WMO weather codes so daypart summaries highlight notable precipitation or storms."""
    if code >= 95:
        return 60  # Thunderstorm
    if code in (71, 73, 75, 77, 85, 86):
        return 50  # Snow
    if code in (56, 57, 66, 67):
        return 48  # Freezing rain / drizzle
    if code in (61, 63, 65, 80, 81, 82):
        return 40  # Rain / showers
    if code in (51, 53, 55):
        return 30  # Drizzle
    if code in (45, 48):
        return 20  # Fog
    if code == 3:
        return 10  # Overcast
    if code == 2:
        return 5   # Partly cloudy
    if code == 1:
        return 2   # Mostly clear
    return 0       # Clear


# Four intuitive parts of the day aligned to a daily schedule: (key, short label, range, startHr, endHr, repHr)
DAYPART_SPECS: tuple[tuple[str, str, str, int, int, int], ...] = (
    ("morning", "Morning", "6a–12p", 6, 11, 9),
    ("midday", "Midday", "12p–5p", 12, 16, 14),
    ("evening", "Evening", "5p–9p", 17, 20, 18),
    ("night", "Night", "9p–12a", 21, 23, 22),
)


def _build_today_hourly_and_dayparts(
    hourly_raw: dict[str, Any],
    today_key: str,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Extract today's 24-hour forecast map (`"0"`..`"23"`) and 4-block daypart summaries."""
    times = hourly_raw.get("time") or []
    temps = hourly_raw.get("temperature_2m") or []
    codes = hourly_raw.get("weather_code") or []
    pops = hourly_raw.get("precipitation_probability") or []
    is_days = hourly_raw.get("is_day") or []

    today_hourly: dict[str, dict[str, Any]] = {}
    raw_by_hour: dict[int, dict[str, Any]] = {}
    prefix = f"{today_key}T"

    for idx, ts in enumerate(times):
        ts_str = str(ts)
        if not ts_str.startswith(prefix):
            continue
        try:
            hour = int(ts_str.split("T", 1)[1].split(":", 1)[0])
        except (IndexError, ValueError):
            continue
        if not (0 <= hour <= 23):
            continue

        temp_val = round(float(temps[idx])) if idx < len(temps) and temps[idx] is not None else None
        wmo = int(codes[idx]) if idx < len(codes) and codes[idx] is not None else 0
        pop_val = (
            int(round(float(pops[idx])))
            if idx < len(pops) and pops[idx] is not None
            else 0
        )
        hour_is_day = (
            bool(is_days[idx])
            if idx < len(is_days) and is_days[idx] is not None
            else (6 <= hour < 19)
        )
        cond, icon = describe_wmo_code(wmo, is_day=hour_is_day)
        entry = {
            "hour": hour,
            "tempF": temp_val,
            "condition": cond,
            "icon": icon,
            "precipProbPct": pop_val,
        }
        today_hourly[str(hour)] = entry
        raw_by_hour[hour] = {**entry, "_wmo": wmo, "_isDay": hour_is_day}

    today_dayparts: list[dict[str, Any]] = []
    for key, label, range_label, start_h, end_h, rep_h in DAYPART_SPECS:
        block = [raw_by_hour[h] for h in range(start_h, end_h + 1) if h in raw_by_hour]
        if not block:
            continue
        valid_temps = [b["tempF"] for b in block if b["tempF"] is not None]
        avg_temp = round(sum(valid_temps) / len(valid_temps)) if valid_temps else None
        max_pop = max(b["precipProbPct"] for b in block)

        # Pick the most notable weather code in the block; tie-break by proximity to representative hour.
        rep = max(
            block,
            key=lambda b: (_wmo_severity(b["_wmo"]), -abs(b["hour"] - rep_h)),
        )
        block_is_day = key in ("morning", "midday") or (key == "evening" and rep["_isDay"])
        rep_cond, rep_icon = describe_wmo_code(rep["_wmo"], is_day=block_is_day)

        today_dayparts.append(
            {
                "key": key,
                "label": label,
                "range": range_label,
                "startHour": start_h,
                "endHour": end_h,
                "tempF": avg_temp,
                "condition": rep_cond,
                "icon": rep_icon,
                "precipProbPct": max_pop,
            }
        )

    return today_hourly, today_dayparts


def parse_open_meteo_forecast(
    raw: dict[str, Any],
    location: dict[str, Any],
    fetched_at: str | None = None,
) -> dict[str, Any]:
    """Normalize raw Open-Meteo `/v1/forecast` JSON into HealthBridge's compact weather payload."""
    cur_raw = raw.get("current") or {}
    daily_raw = raw.get("daily") or {}
    hourly_raw = raw.get("hourly") or {}

    dates = daily_raw.get("time") or []
    codes = daily_raw.get("weather_code") or []
    highs = daily_raw.get("temperature_2m_max") or []
    lows = daily_raw.get("temperature_2m_min") or []
    precips = daily_raw.get("precipitation_probability_max") or []
    sunrises = daily_raw.get("sunrise") or []
    sunsets = daily_raw.get("sunset") or []

    daily_by_date: dict[str, dict[str, Any]] = {}
    for idx, day_str in enumerate(dates):
        wmo = int(codes[idx]) if idx < len(codes) and codes[idx] is not None else 0
        cond, icon = describe_wmo_code(wmo, is_day=True)
        high_val = round(float(highs[idx])) if idx < len(highs) and highs[idx] is not None else None
        low_val = round(float(lows[idx])) if idx < len(lows) and lows[idx] is not None else None
        precip_val = (
            int(round(float(precips[idx])))
            if idx < len(precips) and precips[idx] is not None
            else 0
        )
        sunrise_val = _fmt_iso_clock(sunrises[idx]) if idx < len(sunrises) else None
        sunset_val = _fmt_iso_clock(sunsets[idx]) if idx < len(sunsets) else None
        daily_by_date[str(day_str)] = {
            "date": str(day_str),
            "highF": high_val,
            "lowF": low_val,
            "condition": cond,
            "icon": icon,
            "precipProbPct": precip_val,
            "sunrise": sunrise_val,
            "sunset": sunset_val,
        }

    today_key = dates[0] if dates else date.today().isoformat()
    today_daily = daily_by_date.get(today_key) or {}
    today_hourly, today_dayparts = _build_today_hourly_and_dayparts(hourly_raw, today_key)

    cur_code = int(cur_raw["weather_code"]) if cur_raw.get("weather_code") is not None else 0
    cur_is_day = bool(cur_raw.get("is_day", 1))
    cur_cond, cur_icon = describe_wmo_code(cur_code, is_day=cur_is_day)

    current = {
        "tempF": round(float(cur_raw["temperature_2m"]))
        if cur_raw.get("temperature_2m") is not None
        else None,
        "feelsLikeF": round(float(cur_raw["apparent_temperature"]))
        if cur_raw.get("apparent_temperature") is not None
        else None,
        "condition": cur_cond,
        "icon": cur_icon,
        "windMph": round(float(cur_raw["wind_speed_10m"]))
        if cur_raw.get("wind_speed_10m") is not None
        else None,
        "humidityPct": int(round(float(cur_raw["relative_humidity_2m"])))
        if cur_raw.get("relative_humidity_2m") is not None
        else None,
        "highF": today_daily.get("highF"),
        "lowF": today_daily.get("lowF"),
        "precipProbPct": today_daily.get("precipProbPct", 0),
        "sunrise": today_daily.get("sunrise"),
        "sunset": today_daily.get("sunset"),
    }

    return {
        "configured": True,
        "demo": False,
        "location": {
            "name": location["name"],
            "latitude": location["latitude"],
            "longitude": location["longitude"],
        },
        "lastFetchedAt": fetched_at
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "error": None,
        "current": current,
        "daily": daily_by_date,
        "todayHourly": today_hourly,
        "todayDayparts": today_dayparts,
    }


def build_demo_weather(now: datetime | None = None, days: int = 7) -> dict[str, Any]:
    """Generate realistic local preview weather for `?demo=1` testing on Clock & Calendar views."""
    current_dt = now if now is not None else datetime.now().astimezone()
    today = current_dt.date()
    sample_days = [
        (44, 29, "Partly Cloudy", "partly_cloudy_day", 15),
        (48, 32, "Clear", "clear_day", 5),
        (41, 27, "Showers", "rain", 65),
        (36, 24, "Snow", "snow", 50),
        (39, 25, "Mostly Clear", "clear_day", 10),
        (46, 31, "Partly Cloudy", "partly_cloudy_day", 20),
        (51, 35, "Clear", "clear_day", 0),
    ]
    daily: dict[str, dict[str, Any]] = {}
    for offset in range(days):
        d = today + timedelta(days=offset)
        hi, lo, cond, icon, pop = sample_days[offset % len(sample_days)]
        daily[d.isoformat()] = {
            "date": d.isoformat(),
            "highF": hi,
            "lowF": lo,
            "condition": cond,
            "icon": icon,
            "precipProbPct": pop,
            "sunrise": "7:51 AM",
            "sunset": "5:17 PM",
        }

    # Realistic hourly progression for Today so Calendar daypart + per-event chips show real contrast:
    # crisp clear morning -> mild partly-cloudy midday -> showery evening -> cool cloudy night.
    demo_hourly: dict[str, dict[str, Any]] = {}
    for hr in range(24):
        if hr < 6:
            temp, cond, icon, pop = 29 + (hr // 2), "Clear", "clear_night", 5
        elif hr <= 11:
            temp, cond, icon, pop = 31 + (hr - 6), "Clear", "clear_day", 5
        elif hr <= 16:
            temp, cond, icon, pop = 40 + min(4, hr - 11), "Partly Cloudy", "partly_cloudy_day", 15
        elif hr <= 20:
            temp, cond, icon, pop = 41 - (hr - 16), "Showers", "rain", 55
        else:
            temp, cond, icon, pop = 33 - (hr - 21), "Cloudy", "cloudy", 20
        demo_hourly[str(hr)] = {
            "hour": hr,
            "tempF": temp,
            "condition": cond,
            "icon": icon,
            "precipProbPct": pop,
        }

    demo_dayparts = [
        {
            "key": "morning",
            "label": "Morning",
            "range": "6a–12p",
            "startHour": 6,
            "endHour": 11,
            "tempF": 34,
            "condition": "Clear",
            "icon": "clear_day",
            "precipProbPct": 5,
        },
        {
            "key": "midday",
            "label": "Midday",
            "range": "12p–5p",
            "startHour": 12,
            "endHour": 16,
            "tempF": 43,
            "condition": "Partly Cloudy",
            "icon": "partly_cloudy_day",
            "precipProbPct": 15,
        },
        {
            "key": "evening",
            "label": "Evening",
            "range": "5p–9p",
            "startHour": 17,
            "endHour": 20,
            "tempF": 39,
            "condition": "Showers",
            "icon": "rain",
            "precipProbPct": 55,
        },
        {
            "key": "night",
            "label": "Night",
            "range": "9p–12a",
            "startHour": 21,
            "endHour": 23,
            "tempF": 32,
            "condition": "Cloudy",
            "icon": "cloudy",
            "precipProbPct": 20,
        },
    ]

    is_day = 6 <= current_dt.hour < 19
    return {
        "configured": True,
        "demo": True,
        "location": {"name": "Columbus, OH", "latitude": 39.9612, "longitude": -82.9988},
        "lastFetchedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "error": None,
        "current": {
            "tempF": 38,
            "feelsLikeF": 33,
            "condition": "Partly Cloudy",
            "icon": "partly_cloudy_day" if is_day else "partly_cloudy_night",
            "windMph": 8,
            "humidityPct": 58,
            "highF": 44,
            "lowF": 29,
            "precipProbPct": 55,
            "sunrise": "7:51 AM",
            "sunset": "5:17 PM",
        },
        "daily": daily,
        "todayHourly": demo_hourly,
        "todayDayparts": demo_dayparts,
    }


class WeatherClient:
    """Thread-safe caching Open-Meteo client with JSON location persistence."""

    def __init__(
        self,
        config_file: Path | None = None,
        env_value: str | None = None,
        refresh_seconds: int = 900,
        timeout_seconds: int = 10,
    ) -> None:
        """Initialize the Open-Meteo client with JSON config path, cache TTL, and HTTP timeout."""
        self.config_file = config_file
        self.env_value = env_value
        self.refresh_seconds = max(60, refresh_seconds)
        self.timeout_seconds = max(3, timeout_seconds)
        self._lock = threading.Lock()
        self._cached_payload: dict[str, Any] | None = None
        self._cached_at_monotonic: float = 0.0
        self._cached_day: date | None = None

    def _load_location_locked(self) -> dict[str, Any] | None:
        """Load saved `{name, latitude, longitude}` from `weather_location.json` or env var."""
        if self.config_file is not None and self.config_file.is_file():
            try:
                raw = json.loads(self.config_file.read_text(encoding="utf-8"))
                if (
                    isinstance(raw, dict)
                    and raw.get("latitude") is not None
                    and raw.get("longitude") is not None
                ):
                    return {
                        "name": str(raw.get("name") or "Saved Location"),
                        "latitude": float(raw["latitude"]),
                        "longitude": float(raw["longitude"]),
                    }
            except (OSError, ValueError, TypeError):
                pass

        env_str = (
            self.env_value
            if self.env_value is not None
            else os.environ.get("HEALTHBRIDGE_WEATHER_LOCATION", "")
        ).strip()
        if env_str:
            m = LAT_LON_RE.match(env_str)
            if m:
                return {
                    "name": f"{float(m.group(1)):.2f}, {float(m.group(2)):.2f}",
                    "latitude": float(m.group(1)),
                    "longitude": float(m.group(2)),
                }
        return None

    def get_location(self) -> dict[str, Any] | None:
        """Return the currently configured weather location metadata, or None."""
        with self._lock:
            return self._load_location_locked()

    def is_configured(self) -> bool:
        """Return True if a weather location is saved on disk or via environment variable."""
        return self.get_location() is not None

    def set_location(
        self,
        query: str = "",
        name: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> dict[str, Any]:
        """Resolve (if needed) and persist a weather location in `weather_location.json`."""
        if latitude is not None and longitude is not None:
            if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0):
                raise ValueError("Latitude must be -90..90 and longitude -180..180.")
            location = {
                "name": (name or "").strip() or f"{latitude:.2f}, {longitude:.2f}",
                "latitude": round(float(latitude), 4),
                "longitude": round(float(longitude), 4),
            }
        else:
            location = geocode_location(query, timeout_seconds=self.timeout_seconds)

        if self.config_file is None:
            raise ValueError("Weather config file is not configured on this server.")

        with self._lock:
            self.config_file.parent.mkdir(parents=True, exist_ok=True)
            self.config_file.write_text(json.dumps(location, indent=2) + "\n", encoding="utf-8")
            self._cached_payload = None
            self._cached_at_monotonic = 0.0
            self._cached_day = None
        return location

    def clear_location(self) -> None:
        """Delete the saved weather location file and clear cached forecast data."""
        with self._lock:
            if self.config_file is not None and self.config_file.is_file():
                try:
                    self.config_file.unlink()
                except OSError:
                    pass
            self._cached_payload = None
            self._cached_at_monotonic = 0.0
            self._cached_day = None

    def get_weather_data(self, force_refresh: bool = False) -> dict[str, Any]:
        """Return live current + 7-day daily weather, refreshing from Open-Meteo when stale."""
        location = self.get_location()
        today = datetime.now().astimezone().date()

        if location is None:
            return {
                "configured": False,
                "demo": False,
                "location": None,
                "lastFetchedAt": None,
                "error": None,
                "current": None,
                "daily": {},
                "todayHourly": {},
                "todayDayparts": [],
            }

        with self._lock:
            now_mono = time.monotonic()
            cache_valid = (
                not force_refresh
                and self._cached_payload is not None
                and self._cached_day == today
                and (now_mono - self._cached_at_monotonic) < self.refresh_seconds
            )
            if cache_valid and self._cached_payload is not None:
                return self._cached_payload

        params = urlencode(
            {
                "latitude": location["latitude"],
                "longitude": location["longitude"],
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,is_day,weather_code,wind_speed_10m",
                "hourly": "temperature_2m,weather_code,precipitation_probability,is_day",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
                "temperature_unit": "fahrenheit",
                "wind_speed_unit": "mph",
                "timezone": "auto",
                "forecast_days": 7,
            }
        )
        req = Request(
            f"{OPEN_METEO_FORECAST_URL}?{params}",
            headers={"User-Agent": "HealthBridge-Pi/1.0"},
        )
        try:
            with urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = json.loads(resp.read(1024 * 1024).decode("utf-8"))
        except (URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            with self._lock:
                if self._cached_payload is not None:
                    stale = dict(self._cached_payload)
                    stale["error"] = f"Weather refresh failed ({type(exc).__name__})"
                    return stale
            return {
                "configured": True,
                "demo": False,
                "location": location,
                "lastFetchedAt": None,
                "error": f"Could not fetch weather ({type(exc).__name__})",
                "current": None,
                "daily": {},
                "todayHourly": {},
                "todayDayparts": [],
            }

        parsed = parse_open_meteo_forecast(raw, location)
        with self._lock:
            self._cached_payload = parsed
            self._cached_at_monotonic = time.monotonic()
            self._cached_day = today
        return parsed
