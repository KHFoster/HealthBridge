#!/usr/bin/env python3
"""Zero-dependency local traffic map, traffic/construction incidents, NWS alerts, and AQI client.

Automatically reuses the location configured for Weather (`weather_location.json` via the
Android app Settings tab):
- Dark Base Map: Esri Dark Gray Canvas tiles (free, zero API key) rendered in the browser
- Live Traffic Slowdowns & Construction Map Overlay + Live Incidents (optional free TomTom key):
  - Raster Flow tiles (`relative0-dark`) and Incident tiles (`s0-dark`) proxied & RAM-cached by Pi
  - TomTom Traffic Incidents v5 JSON (`incidentDetails`) for real closures, construction, and delays
  - Falls back automatically to zero-key location-scoped Major Traffic RSS if no TomTom key is set
- Weather & Public Safety Alerts: official National Weather Service (`api.weather.gov`)
- Air Quality Index (US AQI): Open-Meteo Air Quality API
"""

from __future__ import annotations

import email.utils
import html
import json
import math
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

DEFAULT_LOCAL_BRIEF_REFRESH_SEC = 600
DEFAULT_TILE_CACHE_TTL_SEC = 300
DEFAULT_MAP_ZOOM = 11
USER_AGENT = "HealthBridge-Pi/0.9.3 (local-kiosk)"

NWS_ALERTS_URL = "https://api.weather.gov/alerts/active"
OPEN_METEO_AQI_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
TOMTOM_FLOW_TILE_URL = "https://api.tomtom.com/traffic/map/4/tile/flow/relative0-dark/{z}/{x}/{y}.png"
TOMTOM_INCIDENTS_TILE_URL = "https://api.tomtom.com/traffic/map/4/tile/incidents/s0-dark/{z}/{x}/{y}.png"
TOMTOM_INCIDENTS_DETAILS_URL = "https://api.tomtom.com/traffic/services/5/incidentDetails"

US_STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California",
    "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
    "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri",
    "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey",
    "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
    "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
    "DC": "Washington DC",
}

# TomTom Incident iconCategory codes -> (tag, default_severity)
TOMTOM_ICON_CATEGORIES: dict[int, tuple[str, str]] = {
    1: ("INCIDENT", "high"),   # Accident
    2: ("HAZARD", "med"),      # Fog
    3: ("HAZARD", "med"),      # Dangerous Conditions
    4: ("HAZARD", "med"),      # Rain
    5: ("HAZARD", "high"),     # Ice
    6: ("JAM", "med"),         # Jam / Slowdown
    7: ("CLOSURE", "high"),    # Lane Closed
    8: ("CLOSURE", "high"),    # Road Closed
    9: ("ROADWORK", "med"),    # Road Works / Construction
    10: ("HAZARD", "med"),     # Wind
    11: ("CLOSURE", "high"),   # Flooding
    14: ("INCIDENT", "med"),   # Broken Down Vehicle
}

_TRAFFIC_KEYWORDS_RE = re.compile(
    r"\b("
    r"traffic|highway|interstate|freeway|expressway|turnpike|parkway|bridge|ramp|"
    r"road\s+clos\w*|lanes?\s+clos\w*|lane\s+block\w*|detour|pileup|wreck|"
    r"crash\w*|collision|overturned|semi|tractor[\s-]trailer|construction|odot|dot|"
    r"commute|gridlock|shut\s+down|reopen\w*|i-\d{1,3}|us-\d{1,3}|sr-\d{1,3}|route\s+\d+"
    r")\b",
    re.IGNORECASE,
)

_HIGH_SEVERITY_TRAFFIC_RE = re.compile(
    r"\b(fatal|deadly|killed|closed|closure|shut\s+down|blocked|pileup|overturned|fiery|emergency)\b",
    re.IGNORECASE,
)

_NON_ROAD_EXCLUDE_RE = re.compile(
    r"\b(plane\s+crash|aircraft|helicopter|stock\s+market|crypto|bitcoin|nfl|nba|mlb|nhl|traffic\s+stop)\b",
    re.IGNORECASE,
)

_CLOSURE_TAG_RE = re.compile(r"\b(closed|closure|shut\s+down|blocked|detour)\b", re.IGNORECASE)
_INCIDENT_TAG_RE = re.compile(r"\b(crash\w*|wreck|collision|pileup|overturned|fatal|deadly)\b", re.IGNORECASE)
_ROADWORK_TAG_RE = re.compile(r"\b(construction|odot|dot|bridge|repair|project|paving|resurfac\w*)\b", re.IGNORECASE)
_TRANSIT_TAG_RE = re.compile(r"\b(bus|buses|transit|rail|train|subway|light\s+rail)\b", re.IGNORECASE)

_INTERSTATE_RE = re.compile(r"\b(i[\s-]?\d{1,3}|interstate\s+\d{1,3})\b", re.IGNORECASE)
_HIGHWAY_RE = re.compile(
    r"\b(us[\s-]?\d{1,3}|sr[\s-]?\d{1,3}|oh[\s-]?\d{1,3}|st[\s.-]*rt[\s.-]*\d{1,3}|"
    r"state\s+route\s+\d{1,3}|route\s+\d{1,3}|hwy\s+\d{1,3}|highway\s+\d{1,3}|"
    r"freeway|expressway|outerbelt|turnpike|parkway)\b",
    re.IGNORECASE,
)


def _road_priority_tier(road_label: str, text: str, delay_min: int | None = None) -> int:
    """Rank Interstates (0) -> US/State Highways (1) -> Active Delays (2) -> Local Streets (3)."""
    combined = f"{road_label} {text}"
    if _INTERSTATE_RE.search(combined):
        return 0
    if _HIGHWAY_RE.search(combined):
        return 1
    if delay_min and delay_min > 0:
        return 2
    return 3


def _utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string ending in 'Z'."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _clean_text(text: str | None) -> str:
    """Unescape HTML entities and collapse redundant whitespace."""
    if not text:
        return ""
    cleaned = html.unescape(text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _split_city_state(location_name: str) -> tuple[str, str]:
    """Split 'Columbus, OH' or 'Lakewood, Ohio' into `(city, full_state_name)`."""
    parts = [p.strip() for p in (location_name or "").split(",") if p.strip()]
    if not parts:
        return "", ""
    city = parts[0]
    state_raw = parts[1] if len(parts) >= 2 else ""
    state_upper = state_raw.upper()
    state_full = US_STATE_NAMES.get(state_upper, state_raw)
    return city, state_full


def describe_us_aqi(aqi: int | None) -> tuple[str, str]:
    """Return `(category_label, level_key)` for a US EPA AQI value."""
    if aqi is None:
        return "Unknown", "unknown"
    if aqi <= 50:
        return "Good", "good"
    if aqi <= 100:
        return "Moderate", "moderate"
    if aqi <= 150:
        return "Sensitive", "sensitive"
    if aqi <= 200:
        return "Unhealthy", "unhealthy"
    return "Hazardous", "hazardous"


def parse_nws_alerts(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Normalize National Weather Service GeoJSON active alerts into compact UI records."""
    features = raw.get("features") if isinstance(raw, dict) else None
    if not isinstance(features, list):
        return []

    severity_rank = {"Extreme": 0, "Severe": 1, "Moderate": 2, "Minor": 3, "Unknown": 4}
    alerts: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()

    for feat in features:
        if not isinstance(feat, dict):
            continue
        props = feat.get("properties")
        if not isinstance(props, dict):
            continue
        status = str(props.get("status") or "").strip().lower()
        if status and status not in ("actual",):
            continue

        event = _clean_text(props.get("event")) or "Weather / Safety Alert"
        severity = _clean_text(props.get("severity")) or "Moderate"
        urgency = _clean_text(props.get("urgency")) or ""
        headline = _clean_text(props.get("headline"))
        area = _clean_text(props.get("areaDesc"))
        sender = _clean_text(props.get("senderName"))
        expires = str(props.get("ends") or props.get("expires") or "").strip() or None

        dedupe_key = (event.lower(), expires or "")
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)

        sev_low = severity.lower()
        ev_low = event.lower()
        if sev_low in ("extreme", "severe") or "warning" in ev_low or "emergency" in ev_low:
            level = "severe"
        elif sev_low == "moderate" or "watch" in ev_low:
            level = "moderate"
        else:
            level = "advisory"

        alerts.append(
            {
                "event": event,
                "severity": severity,
                "level": level,
                "urgency": urgency,
                "headline": headline or f"{event} in effect",
                "area": area,
                "sender": sender,
                "expiresAt": expires,
            }
        )

    alerts.sort(key=lambda a: (severity_rank.get(a["severity"], 4), a["event"]))
    return alerts[:4]


def _parse_pubdate_iso(raw_date: str | None) -> tuple[str | None, float]:
    """Parse RFC-2822 RSS `<pubDate>` into `(iso_utc_string, epoch_seconds)`."""
    if not raw_date:
        return None, 0.0
    try:
        dt = email.utils.parsedate_to_datetime(raw_date.strip())
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc.isoformat().replace("+00:00", "Z"), dt_utc.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None, 0.0


def parse_rss_items(xml_bytes: bytes, max_items: int = 20) -> list[dict[str, Any]]:
    """Parse standard RSS 2.0 XML into cleaned, newest-first headline dictionaries."""
    root = ET.fromstring(xml_bytes)
    items: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    for node in root.findall("./channel/item"):
        raw_title = _clean_text(node.findtext("title"))
        if not raw_title:
            continue

        source = _clean_text(node.findtext("source"))
        title = raw_title
        if " - " in title:
            head, tail = title.rsplit(" - ", 1)
            if head.strip() and (not source or tail.strip().lower() == source.lower() or len(tail.strip()) <= 36):
                title = head.strip()
                if not source:
                    source = tail.strip()

        norm_key = re.sub(r"[^a-z0-9]+", "", title.lower())[:70]
        if not norm_key or norm_key in seen_titles:
            continue
        seen_titles.add(norm_key)

        pub_iso, pub_ts = _parse_pubdate_iso(node.findtext("pubDate"))
        items.append(
            {
                "title": title,
                "source": source or "Local Traffic",
                "publishedAt": pub_iso,
                "_ts": pub_ts,
                "_normKey": norm_key,
            }
        )

    items.sort(key=lambda it: it["_ts"], reverse=True)
    return items[:max_items]


def classify_traffic_item(title: str) -> tuple[str, str]:
    """Classify a traffic headline into `(tag, severity)` -> e.g. `('CLOSURE', 'high')`."""
    if _CLOSURE_TAG_RE.search(title):
        return "CLOSURE", "high"
    if _INCIDENT_TAG_RE.search(title):
        return "INCIDENT", "high" if _HIGH_SEVERITY_TRAFFIC_RE.search(title) else "med"
    if _ROADWORK_TAG_RE.search(title):
        return "ROADWORK", "med"
    if _TRANSIT_TAG_RE.search(title):
        return "TRANSIT", "med"
    return "TRAFFIC", "med"


def filter_traffic_items(items: list[dict[str, Any]], max_items: int = 10) -> list[dict[str, Any]]:
    """Keep only genuine road/highway/transit traffic items and attach category + severity tags."""
    out: list[dict[str, Any]] = []
    for it in items:
        title = it["title"]
        if _NON_ROAD_EXCLUDE_RE.search(title):
            continue
        if not _TRAFFIC_KEYWORDS_RE.search(title):
            continue
        tag, severity = classify_traffic_item(title)
        out.append(
            {
                "title": title,
                "source": it["source"],
                "publishedAt": it["publishedAt"],
                "tag": tag,
                "severity": severity,
                "delayMinutes": None,
                "road": None,
                "lat": None,
                "lon": None,
                "_normKey": it["_normKey"],
                "_tier": _road_priority_tier("", title, None),
                "_ts": it.get("_ts", 0.0),
            }
        )
    out.sort(key=lambda item: (item["_tier"], -item["_ts"]))
    return out[:max_items]


def parse_tomtom_incidents(raw: dict[str, Any], max_items: int = 12) -> list[dict[str, Any]]:
    """Normalize TomTom Traffic Incidents v5 GeoJSON, prioritizing interstates, highways, and active delays."""
    raw_incidents = raw.get("incidents") if isinstance(raw, dict) else None
    if not isinstance(raw_incidents, list):
        return []

    now_ts = time.time()
    parsed: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for feat in raw_incidents:
        if not isinstance(feat, dict):
            continue
        props = feat.get("properties")
        if not isinstance(props, dict):
            continue
        if str(props.get("timeValidity") or "present").lower() == "future":
            continue

        cat_code = int(props.get("iconCategory") or 0)
        tag, default_sev = TOMTOM_ICON_CATEGORIES.get(cat_code, ("TRAFFIC", "med"))
        mag = int(props.get("magnitudeOfDelay") or 0) if isinstance(props.get("magnitudeOfDelay"), int) else 0
        severity = "high" if (default_sev == "high" or mag >= 3 or tag == "CLOSURE") else "med"

        road_nums = props.get("roadNumbers") if isinstance(props.get("roadNumbers"), list) else []
        road_label = ", ".join(str(r).strip() for r in road_nums[:2] if str(r).strip())

        events = props.get("events") if isinstance(props.get("events"), list) else []
        desc = ""
        for ev in events:
            if isinstance(ev, dict) and ev.get("description"):
                desc = _clean_text(str(ev["description"]))
                break

        frm = _clean_text(str(props.get("from") or ""))
        to = _clean_text(str(props.get("to") or ""))
        stretch = f"{frm} → {to}" if (frm and to and frm.lower() != to.lower()) else (frm or to)

        delay_sec = props.get("delay")
        delay_min = int(round(float(delay_sec) / 60.0)) if isinstance(delay_sec, (int, float)) and delay_sec >= 60 else None

        # Build concise headline
        parts: list[str] = []
        if road_label:
            parts.append(road_label)
        if desc:
            parts.append(desc)
        elif stretch:
            parts.append(stretch)
        title = ": ".join(parts[:2]) if len(parts) >= 2 else (parts[0] if parts else "Traffic incident")
        if stretch and stretch not in title:
            title = f"{title} ({stretch})"

        # Extract midpoint coordinate from Point or LineString
        lat: float | None = None
        lon: float | None = None
        geom = feat.get("geometry")
        if isinstance(geom, dict):
            gtype = geom.get("type")
            coords = geom.get("coordinates")
            if gtype == "Point" and isinstance(coords, list) and len(coords) >= 2:
                lon, lat = float(coords[0]), float(coords[1])
            elif gtype == "LineString" and isinstance(coords, list) and coords:
                mid = coords[len(coords) // 2]
                if isinstance(mid, list) and len(mid) >= 2:
                    lon, lat = float(mid[0]), float(mid[1])

        dedupe_key = re.sub(r"[^a-z0-9]+", "", f"{tag}{road_label}{desc}{frm}".lower())[:64]
        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)

        start_iso = props.get("startTime") or _utc_now_iso()
        start_ts = now_ts
        try:
            start_ts = datetime.fromisoformat(str(start_iso).replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
        is_long_term = (now_ts - start_ts) > (14 * 86400)

        tier = _road_priority_tier(road_label, f"{title} {stretch}", delay_min)
        sev_rank = 0 if severity == "high" else 1
        # Priority: Interstate -> US/State Highway -> Active Delay -> Local Streets,
        # preferring active delays and recent incidents over multi-month local closures.
        rank = (
            tier,
            0 if (delay_min or 0) > 0 else 1,
            1 if is_long_term else 0,
            -(delay_min or 0),
            sev_rank,
            -start_ts,
        )
        parsed.append(
            {
                "title": title,
                "source": f"+{delay_min}m delay" if delay_min else (road_label or "TomTom Live"),
                "publishedAt": start_iso,
                "tag": tag,
                "severity": severity,
                "delayMinutes": delay_min,
                "road": road_label or None,
                "lat": round(lat, 5) if lat is not None else None,
                "lon": round(lon, 5) if lon is not None else None,
                "_rank": rank,
            }
        )

    parsed.sort(key=lambda item: item["_rank"])
    return [{k: v for k, v in item.items() if not k.startswith("_")} for item in parsed[:max_items]]


def build_demo_local_brief() -> dict[str, Any]:
    """Return realistic demo alerts, AQI, live-style traffic map pins/slowdowns, and condensed events."""
    now = datetime.now(timezone.utc)

    def ago(minutes: int) -> str:
        return (now - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")

    expires = (now + timedelta(hours=6)).isoformat().replace("+00:00", "Z")
    center_lat, center_lon = 39.9612, -82.9988

    return {
        "configured": True,
        "demo": True,
        "location": {"name": "Columbus, OH", "latitude": center_lat, "longitude": center_lon},
        "lastFetchedAt": _utc_now_iso(),
        "error": None,
        "aqi": {"usAqi": 31, "pm25": 4.2, "category": "Good", "level": "good"},
        "map": {
            "provider": "demo",
            "liveOverlay": False,
            "zoom": DEFAULT_MAP_ZOOM,
            "lat": center_lat,
            "lon": center_lon,
            "demoFlowSegments": [
                # I-270 East / Airport slowdown (heavy burgundy)
                {"level": "heavy", "points": [[39.998, -82.878], [39.985, -82.873], [39.965, -82.874], [39.946, -82.880]]},
                # I-71 North approaching downtown split (slow amber)
                {"level": "slow", "points": [[39.920, -83.005], [39.942, -82.998], [39.958, -82.991], [39.974, -82.990]]},
                # I-70 Eastbound near I-71 split (slow amber)
                {"level": "slow", "points": [[39.954, -83.045], [39.954, -83.012], [39.956, -82.982], [39.954, -82.942]]},
                # I-670 Westbound free flowing (green)
                {"level": "free", "points": [[39.996, -82.920], [39.981, -82.956], [39.976, -82.994], [39.972, -83.028]]},
                # SR-315 Northbound free flowing (green)
                {"level": "free", "points": [[39.965, -83.024], [39.994, -83.026], [40.025, -83.030], [40.056, -83.035]]},
                # I-270 North outerbelt (green)
                {"level": "free", "points": [[40.095, -83.085], [40.106, -83.015], [40.104, -82.945], [40.072, -82.895]]},
            ],
        },
        "alerts": [
            {
                "event": "Winter Weather Advisory",
                "severity": "Moderate",
                "level": "moderate",
                "urgency": "Expected",
                "headline": "Lake-effect snow showers & slick bridges expected overnight; 1–3 inches possible",
                "area": "Central Ohio Metro",
                "sender": "NWS Ohio",
                "expiresAt": expires,
            },
        ],
        "traffic": [
            {
                "tag": "CLOSURE",
                "severity": "high",
                "title": "I-270 SB near Airport: right 2 lanes blocked after crash",
                "source": "+18m delay",
                "delayMinutes": 18,
                "road": "I-270",
                "lat": 39.979,
                "lon": -82.874,
                "publishedAt": ago(14),
            },
            {
                "tag": "INCIDENT",
                "severity": "high",
                "title": "I-71 NB at Downtown Split: overturned box truck",
                "source": "+14m delay",
                "delayMinutes": 14,
                "road": "I-71",
                "lat": 39.957,
                "lon": -82.991,
                "publishedAt": ago(32),
            },
            {
                "tag": "ROADWORK",
                "severity": "med",
                "title": "I-70 EB Ramp: ODOT overnight bridge deck repair",
                "source": "+6m delay",
                "delayMinutes": 6,
                "road": "I-70",
                "lat": 39.955,
                "lon": -82.952,
                "publishedAt": ago(75),
            },
            {
                "tag": "CLOSURE",
                "severity": "high",
                "title": "High St Corridor: utility detour through Friday",
                "source": "Closure",
                "delayMinutes": None,
                "road": "High St",
                "lat": 39.988,
                "lon": -83.005,
                "publishedAt": ago(120),
            },
            {
                "tag": "ROADWORK",
                "severity": "med",
                "title": "SR-315 NB near Lane Ave: right shoulder work zone",
                "source": "Work zone",
                "delayMinutes": None,
                "road": "SR-315",
                "lat": 40.008,
                "lon": -83.028,
                "publishedAt": ago(160),
            },
            {
                "tag": "JAM",
                "severity": "med",
                "title": "I-670 WB near Neil Ave: heavy merge congestion",
                "source": "+9m delay",
                "delayMinutes": 9,
                "road": "I-670",
                "lat": 39.976,
                "lon": -83.012,
                "publishedAt": ago(210),
            },
        ],
        "news": [
            {
                "title": "City council approves 2027 greenway trail expansion linking downtown parks to west side",
                "source": "Columbus Dispatch",
                "publishedAt": ago(35),
            },
            {
                "title": "Regional transit authority outlines rapid bus corridor upgrades for spring rollout",
                "source": "NBC4 WCMH-TV",
                "publishedAt": ago(80),
            },
            {
                "title": "Ohio lawmakers push federal review to phase out regional vehicle emissions testing",
                "source": "FOX 8 News",
                "publishedAt": ago(140),
            },
            {
                "title": "Local hospital system breaks ground on outpatient sports medicine center",
                "source": "10TV WBNS",
                "publishedAt": ago(195),
            },
            {
                "title": "Winter farmers market returns indoors this Saturday with 45 regional vendors",
                "source": "Columbus Underground",
                "publishedAt": ago(260),
            },
        ],
    }


class LocalBriefClient:
    """Thread-safe RAM-cached client for dark traffic map tiles, incidents, NWS alerts, and AQI."""

    def __init__(
        self,
        weather_client: Any,
        config_file: Path | None = None,
        env_tomtom_key: str | None = None,
        refresh_seconds: int = DEFAULT_LOCAL_BRIEF_REFRESH_SEC,
        timeout_seconds: int = 8,
    ) -> None:
        """Initialize the local brief client backed by `weather_client` and optional `traffic_config.json`."""
        self.weather_client = weather_client
        self.config_file = config_file
        self.env_tomtom_key = (
            os.environ.get("HEALTHBRIDGE_TOMTOM_KEY", "") if env_tomtom_key is None else env_tomtom_key
        ).strip()
        self.refresh_seconds = max(120, refresh_seconds)
        self.timeout_seconds = timeout_seconds
        self._lock = threading.Lock()
        self._cached_payload: dict[str, Any] | None = None
        self._cached_loc_key: tuple[str, float, float, bool, int] | None = None
        self._cached_at_mono: float = 0.0
        # Small bounded RAM cache for proxied TomTom PNG tiles: (layer, z, x, y) -> (mono_ts, png_bytes)
        self._tile_cache: dict[tuple[str, int, int, int], tuple[float, bytes]] = {}

    def _load_traffic_config(self) -> tuple[str, int]:
        """Return `(tomtom_api_key, map_zoom)` from config file or environment."""
        zoom = DEFAULT_MAP_ZOOM
        key = self.env_tomtom_key
        if self.config_file and self.config_file.is_file():
            try:
                raw = json.loads(self.config_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    file_key = str(raw.get("tomtomApiKey") or "").strip()
                    if file_key:
                        key = file_key
                    if raw.get("zoom") is not None:
                        zoom = max(9, min(14, int(raw["zoom"])))
            except (OSError, ValueError, TypeError):
                pass
        return key, zoom

    def has_tomtom_key(self) -> bool:
        """Return True when a TomTom API key is available from file or environment."""
        key, _ = self._load_traffic_config()
        return bool(key)

    def get_traffic_config_redacted(self) -> dict[str, Any]:
        """Return map zoom and provider status with the TomTom API key redacted."""
        key, zoom = self._load_traffic_config()
        return {
            "configured": bool(key),
            "provider": "tomtom" if key else "esri-dark",
            "zoom": zoom,
            "keySet": bool(key),
            "keyHint": f"...{key[-4:]}" if len(key) >= 4 else "",
        }

    def save_traffic_config(self, tomtom_api_key: str | None = None, zoom: int | None = None) -> dict[str, Any]:
        """Persist zoom (`9..14`) and/or TomTom API key to gitignored `traffic_config.json`."""
        if self.config_file is None:
            raise ValueError("Traffic config file path is not configured")
        if tomtom_api_key is None and zoom is None:
            raise ValueError("Provide zoom and/or tomtomApiKey")

        cur_key, cur_zoom = self._load_traffic_config()
        if tomtom_api_key is not None:
            cleaned_key = str(tomtom_api_key).strip()
            new_key = cleaned_key if cleaned_key else cur_key
        else:
            new_key = cur_key
        new_zoom = cur_zoom if zoom is None else max(9, min(14, int(zoom)))

        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {"zoom": new_zoom}
        if new_key:
            payload["tomtomApiKey"] = new_key
        self.config_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        with self._lock:
            self._cached_payload = None
            self._tile_cache.clear()
        return self.get_traffic_config_redacted()

    def clear_traffic_config(self) -> dict[str, Any]:
        """Remove `traffic_config.json`, reset zoom to default, and clear tile/feed caches."""
        if self.config_file and self.config_file.is_file():
            self.config_file.unlink()
        with self._lock:
            self._cached_payload = None
            self._tile_cache.clear()
        return self.get_traffic_config_redacted()

    def is_configured(self) -> bool:
        """Return True when the shared Weather Forecast Location is configured."""
        return bool(self.weather_client and self.weather_client.is_configured())

    def _http_get(self, url: str, accept: str = "*/*") -> bytes:
        """Perform a GET request with HealthBridge User-Agent and timeout."""
        req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
        with urlopen(req, timeout=self.timeout_seconds) as resp:
            return resp.read()

    def get_traffic_tile(self, layer: str, z: int, x: int, y: int) -> tuple[bytes | None, int, str]:
        """Proxy & RAM-cache a TomTom dark traffic flow or incident PNG tile."""
        if layer not in ("flow", "incidents"):
            return None, 400, "Invalid traffic layer"
        if not (0 <= z <= 22):
            return None, 400, "Invalid zoom"
        max_coord = (1 << z) - 1
        if not (0 <= x <= max_coord and 0 <= y <= max_coord):
            return None, 400, "Invalid tile coordinates"

        api_key, _ = self._load_traffic_config()
        if not api_key:
            return None, 404, "TomTom API key not configured"

        cache_key = (layer, z, x, y)
        now_mono = time.monotonic()
        with self._lock:
            cached = self._tile_cache.get(cache_key)
            if cached and (now_mono - cached[0]) < DEFAULT_TILE_CACHE_TTL_SEC:
                return cached[1], 200, "ok"

        if layer == "flow":
            url = TOMTOM_FLOW_TILE_URL.format(z=z, x=x, y=y) + f"?key={quote(api_key)}"
        else:
            url = TOMTOM_INCIDENTS_TILE_URL.format(z=z, x=x, y=y) + f"?key={quote(api_key)}"

        try:
            png = self._http_get(url, accept="image/png")
        except HTTPError as exc:
            return None, exc.code, f"Upstream HTTP {exc.code}"
        except (URLError, OSError, TimeoutError) as exc:
            return None, 502, f"Upstream error ({type(exc).__name__})"

        with self._lock:
            if len(self._tile_cache) >= 64:
                # Evict oldest entry to keep Pi 3 RAM tightly bounded
                oldest_key = min(self._tile_cache, key=lambda k: self._tile_cache[k][0])
                self._tile_cache.pop(oldest_key, None)
            self._tile_cache[cache_key] = (now_mono, png)
        return png, 200, "ok"

    def _fetch_nws_alerts(self, lat: float, lon: float) -> tuple[list[dict[str, Any]], str | None]:
        """Fetch active National Weather Service alerts for `(lat, lon)`."""
        url = f"{NWS_ALERTS_URL}?point={lat:.4f},{lon:.4f}"
        try:
            raw = json.loads(self._http_get(url, accept="application/geo+json").decode("utf-8"))
            return parse_nws_alerts(raw), None
        except (URLError, HTTPError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            return [], f"NWS alerts unavailable ({type(exc).__name__})"

    def _fetch_aqi(self, lat: float, lon: float) -> dict[str, Any] | None:
        """Fetch current US AQI and PM2.5 from Open-Meteo Air Quality API."""
        url = f"{OPEN_METEO_AQI_URL}?latitude={lat:.4f}&longitude={lon:.4f}&current=us_aqi,pm2_5"
        try:
            raw = json.loads(self._http_get(url, accept="application/json").decode("utf-8"))
            cur = raw.get("current") if isinstance(raw, dict) else None
            if not isinstance(cur, dict) or cur.get("us_aqi") is None:
                return None
            us_aqi = int(round(float(cur["us_aqi"])))
            pm25 = round(float(cur["pm2_5"]), 1) if cur.get("pm2_5") is not None else None
            cat, lvl = describe_us_aqi(us_aqi)
            return {"usAqi": us_aqi, "pm25": pm25, "category": cat, "level": lvl}
        except (URLError, HTTPError, OSError, TimeoutError, json.JSONDecodeError, ValueError):
            return None

    def _fetch_tomtom_incidents(self, lat: float, lon: float, api_key: str) -> tuple[list[dict[str, Any]], str | None]:
        """Fetch live TomTom Traffic Incidents v5 within ~15 miles of `(lat, lon)`."""
        # ~15-mile radius around center (~0.20 deg lat, adjusted for longitude cosine)
        d_lat = 0.20
        d_lon = 0.20 / max(0.3, math.cos(math.radians(lat)))
        bbox = f"{lon - d_lon:.4f},{lat - d_lat:.4f},{lon + d_lon:.4f},{lat + d_lat:.4f}"
        fields = (
            "{incidents{type,geometry{type,coordinates},"
            "properties{iconCategory,magnitudeOfDelay,events{description},from,to,delay,roadNumbers,startTime,timeValidity}}}"
        )
        qs = urlencode(
            {
                "key": api_key,
                "bbox": bbox,
                "fields": fields,
                "language": "en-US",
                "timeValidityFilter": "present",
            }
        )
        url = f"{TOMTOM_INCIDENTS_DETAILS_URL}?{qs}"
        try:
            raw = json.loads(self._http_get(url, accept="application/json").decode("utf-8"))
            return parse_tomtom_incidents(raw, max_items=12), None
        except (URLError, HTTPError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            return [], f"TomTom incidents unavailable ({type(exc).__name__})"

    def _fetch_traffic_rss(self, location_name: str) -> tuple[list[dict[str, Any]], str | None]:
        """Fetch location-scoped road traffic RSS headlines as a zero-key fallback."""
        city, state_full = _split_city_state(location_name)
        if not city:
            return [], None
        loc_clause = f'"{city}" "{state_full}"' if state_full else f'"{city}"'
        query = (
            f'{loc_clause} '
            f'(traffic OR highway OR interstate OR freeway OR "road closed" OR "lanes closed" OR crash OR DOT) '
            f'when:2d'
        )
        url = f"https://news.google.com/rss/search?q={quote(query)}&hl=en-US&gl=US&ceid=US:en"
        try:
            items = parse_rss_items(self._http_get(url), max_items=24)
            return filter_traffic_items(items, max_items=10), None
        except (URLError, HTTPError, OSError, TimeoutError, ET.ParseError) as exc:
            return [], f"Traffic feed unavailable ({type(exc).__name__})"

    def _fetch_local_news(self, location_name: str) -> tuple[list[dict[str, Any]], str | None]:
        """Fetch geo-scoped local news headlines RSS for `location_name`."""
        if not location_name:
            return [], None
        url = f"https://news.google.com/rss/headlines/section/geo/{quote(location_name)}?hl=en-US&gl=US&ceid=US:en"
        try:
            items = parse_rss_items(self._http_get(url), max_items=14)
            return items, None
        except (URLError, HTTPError, OSError, TimeoutError, ET.ParseError) as exc:
            return [], f"Local news unavailable ({type(exc).__name__})"

    def get_local_brief(self, force_refresh: bool = False) -> dict[str, Any]:
        """Return NWS alerts, US AQI, map config, highway-prioritized traffic, and local news."""
        location = self.weather_client.get_location() if self.weather_client else None
        api_key, zoom = self._load_traffic_config()
        has_key = bool(api_key)

        if location is None:
            return {
                "configured": False,
                "demo": False,
                "location": None,
                "lastFetchedAt": None,
                "error": None,
                "aqi": None,
                "map": {"provider": "tomtom" if has_key else "esri-dark", "liveOverlay": has_key, "zoom": zoom, "lat": None, "lon": None},
                "alerts": [],
                "traffic": [],
                "news": [],
            }

        loc_name = str(location.get("name") or "")
        lat = float(location["latitude"])
        lon = float(location["longitude"])
        loc_key = (loc_name, round(lat, 4), round(lon, 4), has_key, zoom)

        with self._lock:
            now_mono = time.monotonic()
            if (
                not force_refresh
                and self._cached_payload is not None
                and self._cached_loc_key == loc_key
                and (now_mono - self._cached_at_mono) < self.refresh_seconds
            ):
                return self._cached_payload

        with ThreadPoolExecutor(max_workers=4) as pool:
            f_alerts = pool.submit(self._fetch_nws_alerts, lat, lon)
            f_aqi = pool.submit(self._fetch_aqi, lat, lon)
            f_traffic = (
                pool.submit(self._fetch_tomtom_incidents, lat, lon, api_key)
                if has_key
                else pool.submit(self._fetch_traffic_rss, loc_name)
            )
            f_news = pool.submit(self._fetch_local_news, loc_name)

            alerts, err_alerts = f_alerts.result()
            aqi = f_aqi.result()
            traffic_raw, err_traffic = f_traffic.result()
            news_raw, err_news = f_news.result()

        # If TomTom incidents failed, gracefully fall back to zero-key RSS traffic feed
        if has_key and err_traffic and not traffic_raw:
            rss_items, _ = self._fetch_traffic_rss(loc_name)
            if rss_items:
                traffic_raw = rss_items

        traffic_keys = {t.get("_normKey") for t in traffic_raw if t.get("_normKey")}
        traffic = [
            {k: v for k, v in t.items() if not k.startswith("_")}
            for t in traffic_raw
        ]
        news = [
            {k: v for k, v in n.items() if not k.startswith("_")}
            for n in news_raw
            if n.get("_normKey") not in traffic_keys
        ][:8]

        errors = [e for e in (err_alerts, err_traffic, err_news) if e]
        all_failed = len(errors) == 3 and not alerts and not traffic and not news

        with self._lock:
            if all_failed and self._cached_payload is not None and self._cached_loc_key == loc_key:
                stale = dict(self._cached_payload)
                stale["error"] = errors[0]
                return stale

            payload = {
                "configured": True,
                "demo": False,
                "location": {"name": loc_name, "latitude": lat, "longitude": lon},
                "lastFetchedAt": _utc_now_iso(),
                "error": "; ".join(errors) if errors else None,
                "aqi": aqi,
                "map": {
                    "provider": "tomtom" if has_key else "esri-dark",
                    "liveOverlay": has_key,
                    "zoom": zoom,
                    "lat": lat,
                    "lon": lon,
                },
                "alerts": alerts,
                "traffic": traffic,
                "news": news,
            }
            self._cached_payload = payload
            self._cached_loc_key = loc_key
            self._cached_at_mono = time.monotonic()
            return payload
