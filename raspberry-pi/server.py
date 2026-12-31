#!/usr/bin/env python3
"""HealthBridge receiver & dashboard server for Raspberry Pi 3.

Pure Python 3 standard library (no pip installs, ~15 MB RAM):
- ThreadingHTTPServer listening on 0.0.0.0:8000 (configurable via env vars)
- SQLite storage (WAL mode) with automatic pruning for small SD cards
- Optional Bearer token auth via HEALTHBRIDGE_TOKEN
- Serves an offline-friendly responsive HTML/SVG dashboard at /
"""

from __future__ import annotations

import hmac
import json
import os
import queue
import signal
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from bambu_client import BambuManager, build_demo_printers
from calendar_ics import CalendarClient, build_demo_calendar
from gpio_buttons import ButtonEventBroker, DEFAULT_GPIO_ENABLED, GpioButtonListener
from homelab_client import HomelabManager, build_demo_homelab
from local_brief_client import LocalBriefClient, build_demo_local_brief
from weather_client import WeatherClient, build_demo_weather
from workout_client import WorkoutClient, build_demo_workout

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

# Semantic pre-1.0 release identifier surfaced on /healthz and verified by the dashboard UI.
APP_VERSION = "0.9.4"

# Runtime configuration loaded from environment variables (see healthbridge.service).
DEFAULT_HOST = os.environ.get("HEALTHBRIDGE_HOST", "0.0.0.0")
DEFAULT_PORT = int(os.environ.get("HEALTHBRIDGE_PORT", "8000"))
DEFAULT_DB_PATH = Path(os.environ.get("HEALTHBRIDGE_DB", str(BASE_DIR / "healthbridge.db")))
DEFAULT_TOKEN = os.environ.get("HEALTHBRIDGE_TOKEN", "").strip()
DEFAULT_MAX_BODY_BYTES = int(os.environ.get("HEALTHBRIDGE_MAX_BODY_BYTES", str(10 * 1024 * 1024)))
DEFAULT_MAX_SYNC_HISTORY = int(os.environ.get("HEALTHBRIDGE_MAX_SYNCS", "200"))
DEFAULT_CALENDAR_URLS_FILE = Path(
    os.environ.get("HEALTHBRIDGE_CALENDAR_FILE", str(BASE_DIR / "calendar_urls.txt"))
)
DEFAULT_CALENDAR_REFRESH_SEC = int(os.environ.get("HEALTHBRIDGE_CALENDAR_REFRESH_SEC", "300"))
DEFAULT_WEATHER_LOCATION_FILE = Path(
    os.environ.get("HEALTHBRIDGE_WEATHER_FILE", str(BASE_DIR / "weather_location.json"))
)
DEFAULT_WEATHER_REFRESH_SEC = int(os.environ.get("HEALTHBRIDGE_WEATHER_REFRESH_SEC", "900"))
DEFAULT_PRINTERS_FILE = Path(
    os.environ.get("HEALTHBRIDGE_PRINTERS_FILE", str(BASE_DIR / "bambu_printers.json"))
)
DEFAULT_HOMELAB_FILE = Path(
    os.environ.get("HEALTHBRIDGE_HOMELAB_FILE", str(BASE_DIR / "homelab_config.json"))
)
DEFAULT_WORKOUT_FILE = Path(
    os.environ.get("HEALTHBRIDGE_WORKOUT_FILE", str(BASE_DIR / "workout_config.json"))
)
DEFAULT_WORKOUT_REFRESH_SEC = int(os.environ.get("HEALTHBRIDGE_WORKOUT_REFRESH_SEC", "600"))
DEFAULT_TRAFFIC_CONFIG_FILE = Path(
    os.environ.get("HEALTHBRIDGE_TRAFFIC_FILE", str(BASE_DIR / "traffic_config.json"))
)
DEFAULT_LOCAL_BRIEF_REFRESH_SEC = int(os.environ.get("HEALTHBRIDGE_LOCAL_BRIEF_REFRESH_SEC", "600"))


def utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string ending in 'Z'."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class HealthDatabase:
    """Thread-safe SQLite store optimized for Raspberry Pi 3 SD card longevity."""

    def __init__(self, db_path: Path, max_syncs: int = DEFAULT_MAX_SYNC_HISTORY) -> None:
        """Open (or create) the SQLite database and initialize the syncs table."""
        self.db_path = db_path
        self.max_syncs = max(10, max_syncs)
        self._lock = threading.Lock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False is safe here because every query is serialized via self._lock.
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        """Enable WAL mode for low SD-card write amplification and create the syncs table."""
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS syncs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    received_at TEXT NOT NULL,
                    exported_at TEXT,
                    window_start TEXT,
                    window_end TEXT,
                    device_model TEXT,
                    steps INTEGER,
                    distance_meters REAL,
                    active_calories_kcal REAL,
                    total_calories_kcal REAL,
                    latest_heart_rate_bpm INTEGER,
                    average_heart_rate_bpm REAL,
                    latest_resting_heart_rate_bpm INTEGER,
                    latest_spo2_percent REAL,
                    last_sleep_minutes INTEGER,
                    latest_weight_kg REAL,
                    latest_body_fat_percent REAL,
                    workout_count INTEGER,
                    payload_json TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def store_payload(self, payload: dict[str, Any]) -> int:
        """Persist an incoming HealthPayload JSON dict and prune rows beyond max_syncs."""
        summary = payload.get("summary") or {}
        if not isinstance(summary, dict):
            summary = {}

        received_at = utc_now_iso()
        serialized = json.dumps(payload, separators=(",", ":"))

        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO syncs (
                    received_at, exported_at, window_start, window_end, device_model,
                    steps, distance_meters, active_calories_kcal, total_calories_kcal,
                    latest_heart_rate_bpm, average_heart_rate_bpm,
                    latest_resting_heart_rate_bpm, latest_spo2_percent,
                    last_sleep_minutes, latest_weight_kg, latest_body_fat_percent,
                    workout_count, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    received_at,
                    payload.get("exportedAt"),
                    payload.get("windowStart"),
                    payload.get("windowEnd"),
                    payload.get("deviceModel"),
                    summary.get("steps"),
                    summary.get("distanceMeters"),
                    summary.get("activeCaloriesKcal"),
                    summary.get("totalCaloriesKcal"),
                    summary.get("latestHeartRateBpm"),
                    summary.get("averageHeartRateBpm"),
                    summary.get("latestRestingHeartRateBpm"),
                    summary.get("latestSpo2Percent"),
                    summary.get("lastSleepMinutes"),
                    summary.get("latestWeightKg"),
                    summary.get("latestBodyFatPercent"),
                    summary.get("workoutCount", 0),
                    serialized,
                ),
            )
            row_id = int(cur.lastrowid)
            # Keep DB compact on Raspberry Pi SD cards
            self._conn.execute(
                """
                DELETE FROM syncs
                WHERE id NOT IN (
                    SELECT id FROM syncs ORDER BY id DESC LIMIT ?
                )
                """,
                (self.max_syncs,),
            )
            self._conn.commit()
            return row_id

    def get_latest(self) -> dict[str, Any] | None:
        """Return the most recently ingested sync row with its full decoded JSON payload."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id, received_at, payload_json FROM syncs ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        return {
            "id": row["id"],
            "receivedAt": row["received_at"],
            "payload": json.loads(row["payload_json"]),
        }

    def get_history(self, limit: int = 30) -> list[dict[str, Any]]:
        """Return up to `limit` lightweight sync summaries in chronological (oldest-first) order."""
        safe_limit = max(1, min(limit, self.max_syncs))
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT
                    id, received_at, exported_at, device_model,
                    steps, distance_meters, active_calories_kcal, total_calories_kcal,
                    latest_heart_rate_bpm, average_heart_rate_bpm,
                    latest_resting_heart_rate_bpm, latest_spo2_percent,
                    last_sleep_minutes, latest_weight_kg, latest_body_fat_percent,
                    workout_count
                FROM syncs
                ORDER BY id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [
            {
                "id": r["id"],
                "receivedAt": r["received_at"],
                "exportedAt": r["exported_at"],
                "deviceModel": r["device_model"],
                "steps": r["steps"],
                "distanceMeters": r["distance_meters"],
                "activeCaloriesKcal": r["active_calories_kcal"],
                "totalCaloriesKcal": r["total_calories_kcal"],
                "latestHeartRateBpm": r["latest_heart_rate_bpm"],
                "averageHeartRateBpm": r["average_heart_rate_bpm"],
                "latestRestingHeartRateBpm": r["latest_resting_heart_rate_bpm"],
                "latestSpo2Percent": r["latest_spo2_percent"],
                "lastSleepMinutes": r["last_sleep_minutes"],
                "latestWeightKg": r["latest_weight_kg"],
                "latestBodyFatPercent": r["latest_body_fat_percent"],
                "workoutCount": r["workout_count"],
            }
            for r in reversed(rows)
        ]

    def get_sync_count(self) -> int:
        """Return the total number of stored sync snapshots currently in SQLite."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM syncs").fetchone()
        return int(row["cnt"]) if row else 0

    def close(self) -> None:
        """Safely close the underlying SQLite connection during server shutdown."""
        with self._lock:
            self._conn.close()


class HealthBridgeServer(ThreadingHTTPServer):
    """Multi-threaded HTTP server holding shared SQLite store and optional Bearer auth config."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        db: HealthDatabase,
        api_token: str = "",
        max_body_bytes: int = DEFAULT_MAX_BODY_BYTES,
        calendar_client: CalendarClient | None = None,
        weather_client: WeatherClient | None = None,
        bambu_manager: BambuManager | None = None,
        homelab_manager: HomelabManager | None = None,
        workout_client: WorkoutClient | None = None,
        local_brief_client: LocalBriefClient | None = None,
        button_broker: ButtonEventBroker | None = None,
        gpio_listener: GpioButtonListener | None = None,
        gpio_enabled: bool = DEFAULT_GPIO_ENABLED,
    ) -> None:
        """Initialize the HTTP server and wire all domain clients, SQLite DB, and GPIO/SSE broker."""
        self.db = db
        self.api_token = api_token
        self.max_body_bytes = max_body_bytes
        self.calendar_client = calendar_client or CalendarClient(
            config_file=DEFAULT_CALENDAR_URLS_FILE,
            refresh_seconds=DEFAULT_CALENDAR_REFRESH_SEC,
        )
        self.weather_client = weather_client or WeatherClient(
            config_file=DEFAULT_WEATHER_LOCATION_FILE,
            refresh_seconds=DEFAULT_WEATHER_REFRESH_SEC,
        )
        self.bambu_manager = bambu_manager or BambuManager(
            config_file=DEFAULT_PRINTERS_FILE,
        )
        self.homelab_manager = homelab_manager or HomelabManager(
            config_file=DEFAULT_HOMELAB_FILE,
        )
        self.workout_client = workout_client or WorkoutClient(
            config_file=DEFAULT_WORKOUT_FILE,
            refresh_seconds=DEFAULT_WORKOUT_REFRESH_SEC,
        )
        self.local_brief_client = local_brief_client or LocalBriefClient(
            weather_client=self.weather_client,
            config_file=DEFAULT_TRAFFIC_CONFIG_FILE,
            refresh_seconds=DEFAULT_LOCAL_BRIEF_REFRESH_SEC,
        )
        self.button_broker = button_broker or ButtonEventBroker()
        self.gpio_listener = gpio_listener or GpioButtonListener(
            broker=self.button_broker,
            enabled=gpio_enabled,
        )
        super().__init__(server_address, HealthBridgeHandler)


class HealthBridgeHandler(BaseHTTPRequestHandler):
    """HTTP request router serving the static dashboard and JSON health ingestion/read APIs."""

    server: HealthBridgeServer

    def log_message(self, format: str, *args: Any) -> None:
        """Write timestamped access logs to stdout so systemd/journalctl captures them cleanly."""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        sys.stdout.write(f"[{timestamp}] {self.address_string()} - {format % args}\n")
        sys.stdout.flush()

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        """Serialize `body` as UTF-8 JSON with `Cache-Control: no-store` for fresh dashboard polling."""
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path: Path, content_type: str) -> None:
        """Serve a static dashboard asset from disk or respond with HTTP 404 if missing."""
        if not path.is_file():
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "File not found"})
            return
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    def _is_authorized(self) -> bool:
        """Verify the Bearer token using constant-time comparison when HEALTHBRIDGE_TOKEN is set."""
        expected = self.server.api_token
        if not expected:
            return True
        auth_header = self.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return False
        provided = auth_header[7:].strip()
        return hmac.compare_digest(provided, expected)

    def _stream_button_events(self) -> None:
        """Keep-alive Server-Sent Events (SSE) stream pushing physical/API button presses to Chromium."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        q = self.server.button_broker.subscribe()
        try:
            ready = json.dumps(
                {
                    "version": APP_VERSION,
                    "gpioActive": self.server.gpio_listener.active,
                    "gpioBackend": self.server.gpio_listener.backend,
                }
            )
            self.wfile.write(f"event: ready\ndata: {ready}\n\n".encode("utf-8"))
            self.wfile.flush()

            while True:
                try:
                    event = q.get(timeout=20.0)
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    continue
                if event is None:
                    break
                payload = json.dumps(event)
                self.wfile.write(f"event: button\ndata: {payload}\n\n".encode("utf-8"))
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.server.button_broker.unsubscribe(q)

    def do_GET(self) -> None:
        """Handle GET routes: `/`, `/healthz`, `/api/health*`, and `/api/calendar`."""
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/") or "/"

        if route == "/" or route == "/index.html":
            self._send_file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
            return

        if route == "/healthz":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "version": APP_VERSION,
                    "syncCount": self.server.db.get_sync_count(),
                    "authRequired": bool(self.server.api_token),
                    "calendarConfigured": self.server.calendar_client.is_configured(),
                    "weatherConfigured": self.server.weather_client.is_configured(),
                    "printersConfigured": self.server.bambu_manager.is_configured(),
                    "homelabConfigured": self.server.homelab_manager.is_configured(),
                    "workoutConfigured": self.server.workout_client.is_configured(),
                    "localBriefConfigured": self.server.local_brief_client.is_configured(),
                    "trafficMapConfigured": self.server.local_brief_client.has_tomtom_key(),
                    "gpioActive": self.server.gpio_listener.active,
                    "gpioBackend": self.server.gpio_listener.backend,
                    "serverTime": utc_now_iso(),
                },
            )
            return

        if route == "/api/buttons":
            self._send_json(HTTPStatus.OK, self.server.gpio_listener.get_status())
            return

        if route == "/api/events":
            self._stream_button_events()
            return

        if route == "/api/local-brief":
            query = parse_qs(parsed.query)
            if query.get("demo", ["0"])[0] in ("1", "true", "yes"):
                self._send_json(HTTPStatus.OK, build_demo_local_brief())
                return
            force = query.get("refresh", ["0"])[0] in ("1", "true", "yes")
            self._send_json(HTTPStatus.OK, self.server.local_brief_client.get_local_brief(force_refresh=force))
            return

        if route == "/api/traffic/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            self._send_json(HTTPStatus.OK, self.server.local_brief_client.get_traffic_config_redacted())
            return

        if route.startswith("/api/traffic/tile/"):
            parts = route[len("/api/traffic/tile/") :].split("/")
            if len(parts) == 4 and parts[3].endswith(".png"):
                layer = parts[0]
                try:
                    z = int(parts[1])
                    x = int(parts[2])
                    y = int(parts[3][:-4])
                except ValueError:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid tile coordinates"})
                    return
                png_bytes, status_code, msg = self.server.local_brief_client.get_traffic_tile(layer, z, x, y)
                if png_bytes is None:
                    self._send_json(status_code, {"error": msg})
                    return
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(png_bytes)))
                self.send_header("Cache-Control", "public, max-age=300")
                self.end_headers()
                self.wfile.write(png_bytes)
                return
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected /api/traffic/tile/{flow|incidents}/{z}/{x}/{y}.png"})
            return

        if route == "/api/workout":
            query = parse_qs(parsed.query)
            if query.get("demo", ["0"])[0] in ("1", "true", "yes"):
                self._send_json(HTTPStatus.OK, build_demo_workout())
                return
            force = query.get("refresh", ["0"])[0] in ("1", "true", "yes")
            self._send_json(HTTPStatus.OK, self.server.workout_client.get_workout_data(force_refresh=force))
            return

        if route == "/api/traffic/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            cleared = self.server.local_brief_client.clear_traffic_config()
            self._send_json(HTTPStatus.OK, {"ok": True, **cleared})
            return

        if route == "/api/workout/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            self._send_json(HTTPStatus.OK, self.server.workout_client.get_config_redacted())
            return

        if route == "/api/homelab":
            query = parse_qs(parsed.query)
            if query.get("demo", ["0"])[0] in ("1", "true", "yes"):
                self._send_json(HTTPStatus.OK, build_demo_homelab())
                return
            force = query.get("refresh", ["0"])[0] in ("1", "true", "yes")
            self._send_json(HTTPStatus.OK, self.server.homelab_manager.get_homelab_data(force_refresh=force))
            return

        if route == "/api/traffic/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            body = self._read_json_object()
            if body is None:
                return
            raw_key = body.get("tomtomApiKey")
            raw_zoom = body.get("zoom")
            try:
                zoom_val = int(raw_zoom) if raw_zoom is not None else None
                saved = self.server.local_brief_client.save_traffic_config(
                    tomtom_api_key=str(raw_key) if raw_key is not None else None,
                    zoom=zoom_val,
                )
            except (ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not save traffic config: {exc}"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, **saved})
            return

        if route == "/api/homelab/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            self._send_json(HTTPStatus.OK, self.server.homelab_manager.get_config_redacted())
            return

        if route == "/api/printers":
            query = parse_qs(parsed.query)
            if query.get("demo", ["0"])[0] in ("1", "true", "yes"):
                self._send_json(HTTPStatus.OK, build_demo_printers())
                return
            self._send_json(HTTPStatus.OK, self.server.bambu_manager.get_printers_data())
            return

        if route == "/api/printers/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            self._send_json(
                HTTPStatus.OK,
                {"printers": self.server.bambu_manager.list_configs_redacted()},
            )
            return

        if route.startswith("/api/printers/") and route.endswith("/snapshot.jpg"):
            printer_id = route[len("/api/printers/") : -len("/snapshot.jpg")].strip("/")
            if not printer_id or "/" in printer_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid printer ID"})
                return
            jpg_bytes, err = self.server.bambu_manager.get_snapshot_jpeg(printer_id)
            if jpg_bytes is None:
                self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": err or "Snapshot unavailable"})
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(jpg_bytes)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(jpg_bytes)
            return

        if route == "/api/weather":
            query = parse_qs(parsed.query)
            if query.get("demo", ["0"])[0] in ("1", "true", "yes"):
                self._send_json(HTTPStatus.OK, build_demo_weather())
                return
            force = query.get("refresh", ["0"])[0] in ("1", "true", "yes")
            data = self.server.weather_client.get_weather_data(force_refresh=force)
            self._send_json(HTTPStatus.OK, data)
            return

        if route == "/api/weather/location":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            loc = self.server.weather_client.get_location()
            self._send_json(
                HTTPStatus.OK,
                {"ok": True, "configured": loc is not None, "location": loc},
            )
            return

        if route == "/api/calendar":
            query = parse_qs(parsed.query)
            if query.get("demo", ["0"])[0] in ("1", "true", "yes"):
                self._send_json(HTTPStatus.OK, build_demo_calendar())
                return
            force = query.get("refresh", ["0"])[0] in ("1", "true", "yes")
            data = self.server.calendar_client.get_calendar_data(force_refresh=force)
            self._send_json(HTTPStatus.OK, data)
            return

        if route == "/api/calendar/sources":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            self._send_json(
                HTTPStatus.OK,
                {"calendars": self.server.calendar_client.list_sources()},
            )
            return

        if route == "/api/health":
            # Also serves the HealthBridge Android app's "Test" button (GET /api/health)
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            latest = self.server.db.get_latest()
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "syncCount": self.server.db.get_sync_count(),
                    "latest": latest,
                },
            )
            return

        if route == "/api/health/latest":
            latest = self.server.db.get_latest()
            if latest is None:
                self._send_json(HTTPStatus.OK, {"hasData": False, "latest": None})
            else:
                self._send_json(HTTPStatus.OK, {"hasData": True, "latest": latest})
            return

        if route == "/api/health/history":
            query = parse_qs(parsed.query)
            raw_limit = query.get("limit", ["30"])[0]
            try:
                limit = int(raw_limit)
            except ValueError:
                limit = 30
            history = self.server.db.get_history(limit=limit)
            self._send_json(HTTPStatus.OK, {"history": history})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown path: {parsed.path}"})

    def _read_json_object(self) -> dict[str, Any] | None:
        """Read and validate a UTF-8 JSON object request body, sending an error response on failure."""
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._send_json(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length header required"})
            return None

        try:
            content_length = int(raw_length)
        except ValueError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
            return None

        if content_length <= 0:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty request body"})
            return None

        # Guard Raspberry Pi RAM against unexpectedly huge uploads.
        if content_length > self.server.max_body_bytes:
            self._send_json(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                {"error": f"Payload exceeds {self.server.max_body_bytes} bytes"},
            )
            return None

        raw_body = self.rfile.read(content_length)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
            return None

        if not isinstance(payload, dict):
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Expected a JSON object"})
            return None
        return payload

    def do_POST(self) -> None:
        """Handle POST routes: `/api/health` ingestion and `/api/calendar/sources` creation."""
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/")

        if route == "/api/calendar/sources":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            body = self._read_json_object()
            if body is None:
                return
            label = str(body.get("label") or "")
            url = str(body.get("url") or "")
            try:
                calendars = self.server.calendar_client.add_source(label=label, raw_url=url)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not save calendar: {exc}"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "calendars": calendars})
            return

        if route == "/api/weather/location":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            body = self._read_json_object()
            if body is None:
                return
            query_str = str(body.get("query") or "")
            raw_name = body.get("name")
            raw_lat = body.get("latitude")
            raw_lon = body.get("longitude")
            try:
                lat_val = float(raw_lat) if raw_lat is not None else None
                lon_val = float(raw_lon) if raw_lon is not None else None
                location = self.server.weather_client.set_location(
                    query=query_str,
                    name=str(raw_name) if raw_name is not None else None,
                    latitude=lat_val,
                    longitude=lon_val,
                )
            except (ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not save location: {exc}"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "configured": True, "location": location})
            return

        if route == "/api/workout/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            body = self._read_json_object()
            if body is None:
                return
            url = str(body.get("url") or "")
            raw_name = body.get("sheetName")
            raw_refresh = body.get("refreshSeconds")
            try:
                refresh_val = int(raw_refresh) if raw_refresh is not None else None
                saved = self.server.workout_client.save_config(
                    raw_url=url,
                    sheet_name=str(raw_name) if raw_name is not None else None,
                    refresh_seconds=refresh_val,
                )
            except (ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not save workout config: {exc}"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, **saved})
            return

        if route == "/api/traffic/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            body = self._read_json_object()
            if body is None:
                return
            raw_key = body.get("tomtomApiKey")
            raw_zoom = body.get("zoom")
            try:
                zoom_val = int(raw_zoom) if raw_zoom is not None else None
                saved = self.server.local_brief_client.save_traffic_config(
                    tomtom_api_key=str(raw_key) if raw_key is not None else None,
                    zoom=zoom_val,
                )
            except (ValueError, TypeError) as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not save traffic config: {exc}"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, **saved})
            return

        if route == "/api/homelab/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            body = self._read_json_object()
            if body is None:
                return
            try:
                saved = self.server.homelab_manager.save_config(body)
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not save homelab config: {exc}"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, **saved})
            return

        if route == "/api/printers/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            body = self._read_json_object()
            if body is None:
                return
            try:
                printers = self.server.bambu_manager.upsert_printer(
                    name=str(body.get("name") or ""),
                    ip=str(body.get("ip") or ""),
                    serial=str(body.get("serial") or ""),
                    access_code=str(body.get("accessCode") or body.get("access_code") or ""),
                    model=str(body.get("model") or "X1C"),
                    ams_model=str(body.get("amsModel") or body.get("ams_model") or "AMS"),
                )
            except ValueError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            except OSError as exc:
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"Could not save printer: {exc}"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "printers": printers})
            return

        button_prefix = "/api/buttons/"
        if route.startswith(button_prefix):
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            raw_num = route[len(button_prefix) :].strip()
            try:
                btn_num = int(raw_num)
                event = self.server.button_broker.emit(btn_num, source="api", bypass_debounce=True)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Button must be an integer 1..5"})
                return
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "event": event,
                    "subscribers": self.server.button_broker.subscriber_count(),
                },
            )
            return

        if route != "/api/health":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown path: {parsed.path}"})
            return

        if not self._is_authorized():
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
            return

        payload = self._read_json_object()
        if payload is None:
            return

        sync_id = self.server.db.store_payload(payload)
        self._send_json(
            HTTPStatus.OK,
            {
                "ok": True,
                "id": sync_id,
                "receivedAt": utc_now_iso(),
            },
        )

    def do_DELETE(self) -> None:
        """Handle DELETE routes for `/api/calendar/sources/<id>`, `/api/weather/location`, and `/api/printers/config/<id>`."""
        parsed = urlparse(self.path)
        route = parsed.path.rstrip("/")

        if route == "/api/traffic/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            cleared = self.server.local_brief_client.clear_traffic_config()
            self._send_json(HTTPStatus.OK, {"ok": True, **cleared})
            return

        if route == "/api/workout/config":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            cleared = self.server.workout_client.clear_config()
            self._send_json(HTTPStatus.OK, {"ok": True, **cleared})
            return

        if route == "/api/weather/location":
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            self.server.weather_client.clear_location()
            self._send_json(HTTPStatus.OK, {"ok": True, "configured": False, "location": None})
            return

        printer_prefix = "/api/printers/config/"
        if route.startswith(printer_prefix):
            if not self._is_authorized():
                self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
                return
            printer_id = route[len(printer_prefix) :].strip()
            if not printer_id or "/" in printer_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid printer ID"})
                return
            removed, printers = self.server.bambu_manager.remove_printer(printer_id)
            if not removed:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Printer not found"})
                return
            self._send_json(HTTPStatus.OK, {"ok": True, "printers": printers})
            return

        prefix = "/api/calendar/sources/"
        if not route.startswith(prefix):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown path: {parsed.path}"})
            return

        if not self._is_authorized():
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid or missing Bearer token"})
            return

        source_id = route[len(prefix) :].strip()
        if not source_id or "/" in source_id:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid calendar ID"})
            return

        removed, calendars = self.server.calendar_client.remove_source(source_id)
        if not removed:
            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": "Calendar not found (or managed via environment variable)"},
            )
            return
        self._send_json(HTTPStatus.OK, {"ok": True, "calendars": calendars})


def main() -> None:
    """Bootstrap SQLite, start the HTTP server, and wire graceful SIGINT/SIGTERM shutdown."""
    db = HealthDatabase(DEFAULT_DB_PATH)
    server = HealthBridgeServer(
        (DEFAULT_HOST, DEFAULT_PORT),
        db=db,
        api_token=DEFAULT_TOKEN,
    )

    def _shutdown(_signum: int, _frame: Any) -> None:
        # server.shutdown() must run off the signal-handling thread to avoid deadlocking serve_forever().
        sys.stdout.write("\nShutting down HealthBridge server...\n")
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    auth_mode = "Bearer token enabled" if DEFAULT_TOKEN else "Open LAN (no token)"
    gpio_mode = (
        f"{server.gpio_listener.backend} (pins 11,13,15,16,18)"
        if server.gpio_listener.active
        else f"inactive ({server.gpio_listener.backend})"
    )
    print(f"HealthBridge server listening on http://{DEFAULT_HOST}:{DEFAULT_PORT}")
    print(f"Dashboard: http://raspberrypi.local:{DEFAULT_PORT}/")
    print(f"Ingest:    POST http://raspberrypi.local:{DEFAULT_PORT}/api/health ({auth_mode})")
    print(f"Buttons:   GPIO {gpio_mode} • SSE /api/events")
    print(f"Database:  {DEFAULT_DB_PATH}")
    try:
        server.serve_forever()
    finally:
        server.gpio_listener.close()
        server.button_broker.close()
        server.homelab_manager.close()
        server.bambu_manager.close()
        server.server_close()
        db.close()


if __name__ == "__main__":
    main()
