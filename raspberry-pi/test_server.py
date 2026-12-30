#!/usr/bin/env python3
"""Unit tests for the HealthBridge Raspberry Pi server."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bambu_client import (
    BambuManager,
    build_mqtt_connect_packet,
    build_mqtt_subscribe_packet,
    merge_bambu_delta,
    normalize_bambu_state,
)
from calendar_ics import CalendarClient, parse_ics_to_window
from gpio_buttons import ButtonEventBroker
from homelab_client import HomelabManager, parse_pihole_v6_summary, parse_ping_latency_ms
from local_brief_client import (
    LocalBriefClient,
    describe_us_aqi,
    filter_traffic_items,
    parse_nws_alerts,
    parse_rss_items,
    parse_tomtom_incidents,
)
from server import APP_VERSION, HealthBridgeServer, HealthDatabase
from weather_client import WeatherClient, parse_open_meteo_forecast
from workout_client import (
    WorkoutClient,
    normalize_google_sheets_csv_url,
    parse_workout_csv,
    select_workout_window,
)


class HealthBridgeServerTest(unittest.TestCase):
    """End-to-end HTTP and SQLite tests exercising an ephemeral local HealthBridgeServer."""

    def setUp(self) -> None:
        """Start a fresh server bound to an OS-assigned localhost port with a temporary SQLite DB."""
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test.db"
        self.db = HealthDatabase(self.db_path, max_syncs=10)
        self.calendar_client = CalendarClient(
            config_file=Path(self._tmp.name) / "missing_calendar_urls.txt",
            env_value="",
        )
        self.weather_client = WeatherClient(
            config_file=Path(self._tmp.name) / "weather_location.json",
            env_value="",
        )
        self.bambu_manager = BambuManager(
            config_file=Path(self._tmp.name) / "bambu_printers.json",
            start_workers=False,
        )
        self.homelab_manager = HomelabManager(
            config_file=Path(self._tmp.name) / "homelab_config.json",
            start_prober=False,
        )
        self.workout_client = WorkoutClient(
            config_file=Path(self._tmp.name) / "workout_config.json",
            env_url="",
        )
        self.local_brief_client = LocalBriefClient(
            weather_client=self.weather_client,
            config_file=Path(self._tmp.name) / "traffic_config.json",
            env_tomtom_key="",
        )
        self.server = HealthBridgeServer(
            ("127.0.0.1", 0),
            db=self.db,
            api_token="secret-token",
            calendar_client=self.calendar_client,
            weather_client=self.weather_client,
            bambu_manager=self.bambu_manager,
            homelab_manager=self.homelab_manager,
            workout_client=self.workout_client,
            local_brief_client=self.local_brief_client,
            gpio_enabled=False,
        )
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        """Shut down the test HTTP server, close SQLite, and delete the temp directory."""
        self.server.gpio_listener.close()
        self.server.button_broker.close()
        self.server.homelab_manager.close()
        self.server.bambu_manager.close()
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self._tmp.cleanup()

    def _sample_payload(self, steps: int = 8420) -> dict:
        """Build a realistic schema v1 HealthPayload dict matching Android's wire format."""
        return {
            "schemaVersion": 1,
            "deviceModel": "Samsung SM-S928U",
            "exportedAt": "2026-12-24T19:00:00Z",
            "windowStart": "2026-12-23T19:00:00Z",
            "windowEnd": "2026-12-24T19:00:00Z",
            "summary": {
                "steps": steps,
                "distanceMeters": 6350.0,
                "activeCaloriesKcal": 412.0,
                "totalCaloriesKcal": 2180.0,
                "latestHeartRateBpm": 68,
                "latestRestingHeartRateBpm": 58,
                "latestSpo2Percent": 98.0,
                "lastSleepMinutes": 452,
                "latestWeightKg": 76.4,
                "latestBodyFatPercent": 17.8,
                "workoutCount": 1,
                "yearToDateSteps": 3418620,
                "monthToDateSteps": 248910,
                "dailyAverageSteps": 9523.0,
                "yearlyStepGoal": 4000000,
            },
            "heartRate": [
                {"time": "2026-12-24T18:00:00Z", "bpm": 66, "source": "shealth"},
                {"time": "2026-12-24T18:30:00Z", "bpm": 68, "source": "shealth"},
            ],
            "sleep": [],
            "exercises": [],
        }

    def test_healthz_and_dashboard_serve_ok(self) -> None:
        """Verify `/healthz` reports status & version metadata and `/` returns matching dashboard HTML."""
        with urlopen(f"{self.base_url}/healthz") as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(body["status"], "ok")
            self.assertEqual(body["version"], APP_VERSION)
            self.assertTrue(body["authRequired"])

        with urlopen(f"{self.base_url}/") as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("HealthBridge", html)
            self.assertIn(f"v{APP_VERSION}", html)

    def test_post_requires_valid_bearer_token(self) -> None:
        """Verify unauthenticated POSTs to `/api/health` are rejected with HTTP 401."""
        data = json.dumps(self._sample_payload()).encode("utf-8")
        req = Request(
            f"{self.base_url}/api/health",
            data=data,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with self.assertRaises(HTTPError) as ctx:
            urlopen(req)
        self.assertEqual(ctx.exception.code, 401)

    def test_ingest_then_read_latest_and_history(self) -> None:
        """Verify an authorized POST persists and round-trips through `/latest` and `/history`."""
        data = json.dumps(self._sample_payload(steps=9100)).encode("utf-8")
        req = Request(
            f"{self.base_url}/api/health",
            data=data,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Authorization": "Bearer secret-token",
            },
        )
        with urlopen(req) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body["ok"])

        with urlopen(f"{self.base_url}/api/health/latest") as resp:
            latest = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(latest["hasData"])
            summary = latest["latest"]["payload"]["summary"]
            self.assertEqual(summary["steps"], 9100)
            self.assertEqual(summary["yearToDateSteps"], 3418620)
            self.assertEqual(summary["monthToDateSteps"], 248910)
            self.assertEqual(summary["yearlyStepGoal"], 4000000)

        with urlopen(f"{self.base_url}/api/health/history?limit=10") as resp:
            history = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(history["history"]), 1)
            self.assertEqual(history["history"][0]["steps"], 9100)

    def test_pruning_respects_max_syncs(self) -> None:
        """Verify oldest sync rows are pruned once stored rows exceed `max_syncs`."""
        for i in range(15):
            self.db.store_payload(self._sample_payload(steps=i * 100))
        self.assertEqual(self.db.get_sync_count(), 10)
        history = self.db.get_history(limit=20)
        self.assertEqual(len(history), 10)
        self.assertEqual(history[-1]["steps"], 1400)

    def test_calendar_unconfigured_and_demo_endpoints(self) -> None:
        """Verify `/api/calendar` returns unconfigured status by default and 7 days in demo mode."""
        with urlopen(f"{self.base_url}/api/calendar") as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(body["configured"])
            self.assertEqual(body["today"], [])
            self.assertEqual(body["week"], [])

        with urlopen(f"{self.base_url}/api/calendar?demo=1") as resp:
            self.assertEqual(resp.status, 200)
            demo = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(demo["configured"])
            self.assertTrue(demo["demo"])
            self.assertEqual(len(demo["week"]), 7)
            self.assertGreater(len(demo["today"]), 0)


class CalendarIcsParserTest(unittest.TestCase):
    """Unit tests for the zero-dependency Google Calendar iCal (.ics) parser."""

    def test_parses_all_day_timed_recurring_exdate_cancelled_and_valarm(self) -> None:
        """Verify all-day spans, WEEKLY BYDAY expansion, EXDATE, CANCELLED, folded lines, and VALARM."""
        ics = "\r\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "BEGIN:VEVENT",
                "UID:allday-1",
                "DTSTART;VALUE=DATE:20261227",
                "DTEND;VALUE=DATE:20261229",
                "SUMMARY:Holiday\\, Family",
                " END",
                "END:VEVENT",
                "BEGIN:VEVENT",
                "UID:standup-1",
                "DTSTART:20261221T140000Z",
                "DTEND:20261221T143000Z",
                "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR",
                "EXDATE:20261230T140000Z",
                "SUMMARY:Morning Standup",
                "LOCATION:Meet",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "SUMMARY:Alarm Should Be Ignored",
                "END:VALARM",
                "END:VEVENT",
                "BEGIN:VEVENT",
                "UID:cancelled-1",
                "DTSTART:20261227T180000Z",
                "DTEND:20261227T190000Z",
                "STATUS:CANCELLED",
                "SUMMARY:Cancelled Event",
                "END:VEVENT",
                "END:VCALENDAR",
            ]
        )
        now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
        result = parse_ics_to_window([("Personal", ics)], now=now, days=7)

        self.assertEqual(result["todayDate"], "2026-12-27")
        self.assertEqual(len(result["week"]), 7)

        # Dec 27 (Sun): only the multi-day all-day event (cancelled event omitted, line unfolded)
        day0_titles = [e["title"] for e in result["week"][0]["events"]]
        self.assertEqual(day0_titles, ["Holiday, FamilyEND"])
        self.assertTrue(result["week"][0]["events"][0]["allDay"])

        # Dec 28 (Mon): multi-day all-day event continues + Monday Standup (VALARM summary ignored)
        day1_titles = [e["title"] for e in result["week"][1]["events"]]
        self.assertEqual(day1_titles, ["Holiday, FamilyEND", "Morning Standup"])

        # Dec 30 (Wed): excluded by EXDATE
        day3_titles = [e["title"] for e in result["week"][3]["events"]]
        self.assertEqual(day3_titles, [])

        # Jan 1 (Fri): recurring Standup appears
        day5_titles = [e["title"] for e in result["week"][5]["events"]]
        self.assertEqual(day5_titles, ["Morning Standup"])

    def test_outlook_all_day_and_monthly_byday_ordinal(self) -> None:
        """Verify Outlook X-MICROSOFT-CDO-ALLDAYEVENT and MONTHLY ordinal BYDAY rules."""
        ics = "\r\n".join(
            [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "BEGIN:VEVENT",
                "UID:outlook-allday",
                "DTSTART;TZID=Eastern Standard Time:20261228T000000",
                "DTEND;TZID=Eastern Standard Time:20261229T000000",
                "X-MICROSOFT-CDO-ALLDAYEVENT:TRUE",
                "SUMMARY:Company Holiday",
                "END:VEVENT",
                "BEGIN:VEVENT",
                "UID:outlook-monthly",
                "DTSTART:20261030T150000Z",
                "DTEND:20261030T160000Z",
                "RRULE:FREQ=MONTHLY;BYDAY=-1FR",
                "SUMMARY:Last Friday Sync",
                "END:VEVENT",
                "END:VCALENDAR",
            ]
        )
        # Window Dec 25..Dec 31 2026 includes Dec 25 (last Friday of Dec 2026) and Dec 28
        now = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
        result = parse_ics_to_window([("Work Outlook", ics)], now=now, days=7)

        day0_titles = [e["title"] for e in result["week"][0]["events"]]
        self.assertIn("Last Friday Sync", day0_titles)

        day3_events = result["week"][3]["events"]
        self.assertEqual([e["title"] for e in day3_events], ["Company Holiday"])
        self.assertTrue(day3_events[0]["allDay"])


class CalendarSourcesApiTest(HealthBridgeServerTest):
    """HTTP CRUD tests for `/api/calendar/sources` used by the HealthBridge Android app."""

    def test_calendar_sources_add_list_delete_and_auth(self) -> None:
        """Verify adding Google + Outlook webcal feeds, masking URLs, auth, and deletion."""
        # Unauthorized GET should fail with 401
        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/calendar/sources")
        self.assertEqual(ctx.exception.code, 401)

        auth_headers = {
            "Authorization": "Bearer secret-token",
            "Content-Type": "application/json",
        }

        # Add Google Calendar
        add_google = Request(
            f"{self.base_url}/api/calendar/sources",
            data=json.dumps(
                {
                    "label": "Personal",
                    "url": "https://calendar.google.com/calendar/ical/abc123/private-secret/basic.ics",
                }
            ).encode("utf-8"),
            method="POST",
            headers=auth_headers,
        )
        with urlopen(add_google) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body["ok"])
            self.assertEqual(len(body["calendars"]), 1)
            self.assertEqual(body["calendars"][0]["provider"], "Google Calendar")
            self.assertNotIn("private-secret", body["calendars"][0]["urlPreview"])

        # Add Outlook Calendar using webcal:// scheme (normalized to https://)
        add_outlook = Request(
            f"{self.base_url}/api/calendar/sources",
            data=json.dumps(
                {
                    "label": "Work Outlook",
                    "url": "webcal://outlook.office365.com/owa/calendar/xyz/calendar.ics",
                }
            ).encode("utf-8"),
            method="POST",
            headers=auth_headers,
        )
        with urlopen(add_outlook) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(body["calendars"]), 2)
            outlook = body["calendars"][1]
            self.assertEqual(outlook["label"], "Work Outlook")
            self.assertEqual(outlook["provider"], "Outlook / Microsoft 365")
            self.assertTrue(outlook["removable"])
            outlook_id = outlook["id"]

        # Delete Outlook calendar by ID
        del_req = Request(
            f"{self.base_url}/api/calendar/sources/{outlook_id}",
            method="DELETE",
            headers={"Authorization": "Bearer secret-token"},
        )
        with urlopen(del_req) as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(body["ok"])
            self.assertEqual(len(body["calendars"]), 1)
            self.assertEqual(body["calendars"][0]["label"], "Personal")

    def test_weather_demo_and_location_crud(self) -> None:
        """Verify `/api/weather`, `/api/weather?demo=1`, and auth-gated location save/delete."""
        with urlopen(f"{self.base_url}/api/weather") as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(body["configured"])

        with urlopen(f"{self.base_url}/api/weather?demo=1") as resp:
            self.assertEqual(resp.status, 200)
            demo = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(demo["configured"])
            self.assertTrue(demo["demo"])
            self.assertEqual(len(demo["daily"]), 7)
            self.assertIsNotNone(demo["current"]["tempF"])

        # Unauthorized location GET should fail with 401
        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/weather/location")
        self.assertEqual(ctx.exception.code, 401)

        auth_headers = {
            "Authorization": "Bearer secret-token",
            "Content-Type": "application/json",
        }
        # Save location by coordinates (no network geocoding needed in unit test)
        save_req = Request(
            f"{self.base_url}/api/weather/location",
            data=json.dumps({"name": "Columbus, OH", "latitude": 39.9612, "longitude": -82.9988}).encode("utf-8"),
            method="POST",
            headers=auth_headers,
        )
        with urlopen(save_req) as resp:
            self.assertEqual(resp.status, 200)
            saved = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(saved["configured"])
            self.assertEqual(saved["location"]["name"], "Columbus, OH")

        # Read back saved location
        get_req = Request(
            f"{self.base_url}/api/weather/location",
            headers={"Authorization": "Bearer secret-token"},
        )
        with urlopen(get_req) as resp:
            self.assertEqual(resp.status, 200)
            got = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(got["location"]["latitude"], 39.9612)

        # Delete saved location
        del_req = Request(
            f"{self.base_url}/api/weather/location",
            method="DELETE",
            headers={"Authorization": "Bearer secret-token"},
        )
        with urlopen(del_req) as resp:
            self.assertEqual(resp.status, 200)
            cleared = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(cleared["configured"])


class WeatherParserTest(unittest.TestCase):
    """Unit tests for Open-Meteo response normalization."""

    def test_parse_open_meteo_forecast(self) -> None:
        raw = {
            "current": {
                "temperature_2m": 37.6,
                "apparent_temperature": 31.4,
                "relative_humidity_2m": 64,
                "is_day": 0,
                "weather_code": 2,
                "wind_speed_10m": 9.3,
            },
            "hourly": {
                "time": [
                    "2026-12-28T07:00",
                    "2026-12-28T09:00",
                    "2026-12-28T14:00",
                    "2026-12-28T18:00",
                    "2026-12-28T22:00",
                    "2026-12-29T09:00",
                ],
                "temperature_2m": [32.1, 35.9, 43.4, 38.8, 30.2, 40.0],
                "weather_code": [0, 1, 2, 61, 3, 0],
                "precipitation_probability": [5, 10, 15, 65, 20, 0],
                "is_day": [1, 1, 1, 0, 0, 1],
            },
            "daily": {
                "time": ["2026-12-28", "2026-12-29"],
                "weather_code": [2, 61],
                "temperature_2m_max": [44.2, 41.8],
                "temperature_2m_min": [28.6, 26.9],
                "precipitation_probability_max": [15, 70],
                "sunrise": ["2026-12-28T07:51", "2026-12-29T07:52"],
                "sunset": ["2026-12-28T17:17", "2026-12-29T17:18"],
            },
        }
        parsed = parse_open_meteo_forecast(
            raw,
            {"name": "Columbus, OH", "latitude": 39.9612, "longitude": -82.9988},
        )
        self.assertEqual(parsed["current"]["tempF"], 38)
        self.assertEqual(parsed["current"]["feelsLikeF"], 31)
        self.assertEqual(parsed["current"]["icon"], "partly_cloudy_night")
        self.assertEqual(parsed["current"]["highF"], 44)
        self.assertEqual(parsed["current"]["lowF"], 29)
        self.assertEqual(parsed["current"]["sunrise"], "7:51 AM")
        self.assertEqual(parsed["current"]["sunset"], "5:17 PM")
        self.assertEqual(parsed["daily"]["2026-12-29"]["condition"], "Rain")
        self.assertEqual(parsed["daily"]["2026-12-29"]["precipProbPct"], 70)
        self.assertEqual(parsed["daily"]["2026-12-29"]["sunrise"], "7:52 AM")
        self.assertEqual(parsed["daily"]["2026-12-29"]["sunset"], "5:18 PM")
        # Hourly map should contain only today's hours and drive the 4 dayparts
        self.assertEqual(parsed["todayHourly"]["7"]["tempF"], 32)
        self.assertEqual(parsed["todayHourly"]["18"]["icon"], "rain")
        self.assertEqual(parsed["todayHourly"]["18"]["precipProbPct"], 65)
        self.assertEqual(len(parsed["todayDayparts"]), 4)
        by_key = {dp["key"]: dp for dp in parsed["todayDayparts"]}
        self.assertEqual(by_key["morning"]["tempF"], 34)
        self.assertEqual(by_key["midday"]["tempF"], 43)
        self.assertEqual(by_key["evening"]["icon"], "rain")
        self.assertEqual(by_key["evening"]["precipProbPct"], 65)
        self.assertEqual(by_key["night"]["tempF"], 30)


class BambuClientTest(HealthBridgeServerTest):
    """Unit & HTTP tests for Bambu X1C MQTT delta merging, AMS normalization, and printer config API."""

    def test_mqtt_packet_builders_and_delta_merge(self) -> None:
        connect_pkt = build_mqtt_connect_packet("hb-test", "bblp", "12345678")
        self.assertEqual(connect_pkt[0], 0x10)
        self.assertIn(b"MQTT", connect_pkt)
        self.assertIn(b"bblp", connect_pkt)
        sub_pkt = build_mqtt_subscribe_packet(1, "device/00M09A123/report")
        self.assertEqual(sub_pkt[0], 0x82)
        self.assertIn(b"device/00M09A123/report", sub_pkt)

        state: dict = {}
        merge_bambu_delta(
            state,
            {
                "print": {
                    "gcode_state": "RUNNING",
                    "subtask_name": "HealthBridge_Case.gcode.3mf",
                    "mc_percent": 45,
                    "mc_remaining_time": 80,
                    "layer_num": 90,
                    "total_layer_num": 200,
                    "nozzle_temper": 220.4,
                    "nozzle_target_temper": 220,
                    "bed_temper": 59.8,
                    "bed_target_temper": 60,
                    "chamber_temper": 38.2,
                    "ams": {
                        "tray_now": "1",
                        "ams": [
                            {
                                "id": "0",
                                "temp": "45.1",
                                "humidity_raw": "16",
                                "humidity": "5",
                                "tray": [
                                    {"id": "0", "tray_type": "PLA", "tray_color": "2A2A2DFF", "remain": 80},
                                    {"id": "1", "tray_type": "PLA-CF", "tray_color": "8C2232FF", "remain": 55},
                                ],
                            }
                        ],
                    },
                }
            },
        )
        # Incremental delta that only updates temps & finishes job should preserve subtask_name and AMS trays
        merge_bambu_delta(state, {"print": {"gcode_state": "FINISH", "mc_percent": 100, "nozzle_temper": 42.0}})

        cfg = {
            "id": "celebrimbor",
            "name": "Celebrimbor",
            "model": "X1C",
            "amsModel": "AMS 2 Pro",
            "ip": "192.168.1.141",
        }
        norm = normalize_bambu_state(
            cfg, state, connected=True, last_update_at="2026-12-29T05:00:00Z", error=None, camera_available=True
        )
        self.assertEqual(norm["state"], "FINISHED")
        self.assertEqual(norm["taskLabel"], "LAST TASK")
        self.assertEqual(norm["taskName"], "HealthBridge_Case")
        self.assertEqual(norm["temps"]["nozzle"], 42)
        self.assertEqual(norm["temps"]["chamber"], 38)
        self.assertEqual(norm["ams"]["tempC"], 45)
        self.assertEqual(norm["ams"]["humidityPct"], 16)
        self.assertEqual(norm["ams"]["activeTray"], "A2")
        self.assertTrue(norm["ams"]["trays"][1]["loaded"])
        self.assertEqual(norm["ams"]["trays"][1]["colorHex"], "#8C2232")
        self.assertEqual(norm["ams"]["trays"][1]["remainPct"], 55)

    def test_printers_demo_and_config_crud(self) -> None:
        with urlopen(f"{self.base_url}/api/printers") as resp:
            body = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(body["configured"])

        with urlopen(f"{self.base_url}/api/printers?demo=1") as resp:
            demo = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(demo["configured"])
            self.assertEqual([p["name"] for p in demo["printers"]], ["Celebrimbor", "Daedalus"])

        # Unauthorized config access rejected
        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/printers/config")
        self.assertEqual(ctx.exception.code, 401)

        auth_headers = {
            "Authorization": "Bearer secret-token",
            "Content-Type": "application/json",
        }
        add_req = Request(
            f"{self.base_url}/api/printers/config",
            data=json.dumps(
                {
                    "name": "Celebrimbor",
                    "model": "X1C",
                    "amsModel": "AMS 2 Pro",
                    "ip": "192.168.1.141",
                    "serial": "00M09A123456789",
                    "accessCode": "87654321",
                }
            ).encode("utf-8"),
            method="POST",
            headers=auth_headers,
        )
        with urlopen(add_req) as resp:
            saved = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(saved["ok"])
            self.assertEqual(len(saved["printers"]), 1)
            self.assertNotIn("accessCode", saved["printers"][0])
            self.assertEqual(saved["printers"][0]["amsModel"], "AMS 2 Pro")

        del_req = Request(
            f"{self.base_url}/api/printers/config/celebrimbor",
            method="DELETE",
            headers={"Authorization": "Bearer secret-token"},
        )
        with urlopen(del_req) as resp:
            removed = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(removed["ok"])
            self.assertEqual(len(removed["printers"]), 0)

    def test_homelab_parsers_and_config_api(self) -> None:
        """Verify Linux/Windows ping parsing, Pi-hole v6 summary normalization, and `/api/homelab` CRUD."""
        self.assertEqual(parse_ping_latency_ms("64 bytes from 192.168.1.1: icmp_seq=1 ttl=64 time=1.42 ms"), 1.4)
        self.assertEqual(parse_ping_latency_ms("Reply from 1.1.1.1: bytes=32 time=11ms TTL=56"), 11.0)
        self.assertEqual(parse_ping_latency_ms("Reply from 192.168.1.1: bytes=32 time<1ms TTL=64"), 1.0)

        pihole = parse_pihole_v6_summary(
            {
                "queries": {"total": 10000, "blocked": 2750, "percent_blocked": 27.54},
                "clients": {"active": 18, "total": 25},
                "gravity": {"domains_being_blocked": 152000},
                "blocking": True,
            }
        )
        self.assertEqual(pihole["queriesTotal"], 10000)
        self.assertEqual(pihole["percentBlocked"], 27.5)
        self.assertEqual(pihole["activeClients"], 18)
        self.assertTrue(pihole["blockingEnabled"])

        with urlopen(f"{self.base_url}/api/homelab?demo=1") as resp:
            demo = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(demo["configured"])
            self.assertEqual(demo["server"]["docker"]["running"], 8)
            self.assertEqual(len(demo["hosts"]), 5)

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/homelab/config")
        self.assertEqual(ctx.exception.code, 401)

        save_req = Request(
            f"{self.base_url}/api/homelab/config",
            data=json.dumps(
                {
                    "serverName": "Ubuntu Homelab",
                    "agentUrl": "http://192.168.1.50:8787",
                    "piholeUrl": "http://192.168.1.50",
                    "piholePassword": "super-secret-app-password",
                    "hosts": [
                        {"name": "Gateway", "address": "192.168.1.254", "role": "LAN"},
                        {"name": "Cloudflare", "address": "1.1.1.1", "role": "WAN"},
                    ],
                }
            ).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer secret-token", "Content-Type": "application/json"},
        )
        with urlopen(save_req) as resp:
            saved = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(saved["ok"])
            self.assertTrue(saved["piholePasswordSet"])
            self.assertNotIn("piholePassword", saved)
            self.assertEqual(len(saved["hosts"]), 2)

    def test_workout_url_normalization_csv_parser_and_api(self) -> None:
        """Verify Google Sheets URL normalization, calendar-grid CSV parsing, window selection, and `/api/workout`."""
        self.assertEqual(
            normalize_google_sheets_csv_url(
                "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOp/edit?usp=sharing#gid=42"
            ),
            "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKlMnOp/export?format=csv&gid=42",
        )
        self.assertEqual(
            normalize_google_sheets_csv_url(
                "https://docs.google.com/spreadsheets/d/e/2PACX-1vTest/pubhtml?gid=0&single=true"
            ),
            "https://docs.google.com/spreadsheets/d/e/2PACX-1vTest/pub?gid=0&single=true&output=csv",
        )
        with self.assertRaises(ValueError):
            normalize_google_sheets_csv_url("ftp://example.com/sheet.csv")

        # Recreate the Compound Progression and Cardio horizontal 7-day grid (including Thursday's 5-col N..R block)
        import csv as _csv
        import io as _io

        grid = [[""] * 30 for _ in range(28)]
        # Rows 0-5: Frozen Big Three header
        grid[0][1], grid[0][4], grid[0][8] = "The Big Three - Lifetime", "The Big Three - Current", "The Big Three - Goals"
        grid[1][4:8] = ["Lift", "Weight", "BW", "Strength Ratio"]
        grid[1][8:12] = ["Lift", "Weight", "BW", "Strength Ratio"]
        grid[2][4:8] = ["Bench", "292.5", "220", "1.33"]
        grid[2][8:12] = ["Bench", "300", "190", "1.58"]
        grid[3][4:8] = ["Squat", "445", "220", "2.02"]
        grid[3][8:12] = ["Squat", "455", "190", "2.39"]
        grid[4][4:8] = ["Deadlift", "525", "220", "2.39"]
        grid[4][8:12] = ["Deadlift", "545", "190", "2.87"]
        grid[5][4:6] = ["Raw Total", "1262.5"]
        grid[5][8:10] = ["Raw Total", "1300"]

        # Week 1 (Row 7): Mon=1(B..E), Tue=5(F..I), Wed=9(J..M), Thu=13(N..R 5 cols!), Fri=18(S..V), Sat=22(W..Z), Sun=26(AA..AD)
        day_specs = [
            (1, "Monday", "12/7/2026", "Lakewood", 4),
            (5, "Tuesday", "12/8/2026", "121 Fitness", 4),
            (9, "Wednesday", "12/9/2026", "Steris Gym", 4),
            (13, "Thursday", "12/10/2026", "Lakewood", 5),
            (18, "Friday", "12/11/2026", "", 4),
            (22, "Saturday", "12/12/2026", "Lakewood", 4),
            (26, "Sunday", "12/13/2026", "", 4),
        ]
        for col, name, dt_str, loc, width in day_specs:
            vol_col = col + width - 1
            grid[7][col] = name
            grid[7][col + 1] = dt_str
            grid[7][vol_col] = loc
            grid[8][col + 1], grid[8][col + 2], grid[8][vol_col] = "Exercise", "Time", "Cals"
            grid[9][col] = "Cardio"
            grid[10][col + 1], grid[10][col + 2], grid[10][vol_col] = "Lift", "Details", "Volume\nComplete"
            grid[17][col] = "Weight"

        # Thursday (col=13, vol_col=17 with spacer at 16)
        thu_lifts = [
            ("Squat", "4*10", "185, 205, 225x2"),
            ("Goodmorning", "3*8", "135"),
            ("Hip Thrust", "4*8", "45s"),
            ("Calf Raise", "4*12-15", "50, 70"),
            ("Ab/Adductor", "3*12/12", ""),
            ("Back Extension", "4*12", "25"),
        ]
        for idx, (nm, det, vol) in enumerate(thu_lifts):
            grid[11 + idx][14], grid[11 + idx][15], grid[11 + idx][17] = nm, det, vol

        # Saturday (col=22, vol_col=25) with Swim cardio + 7th lift sharing the Weight row (row 17)
        grid[9][23], grid[9][24] = "Swim", "12 Laps"
        sat_lifts = [
            ("Deadlift", "4*10 @ 225+", "225, 245, 265"),
            ("Lat Pull", "3*12", "130, 150x2"),
            ("Preacher Curl", "3*12", ""),
            ("Side Raises", "4*12 @ 25+", ""),
            ("Front Raises", "4*12 @ 15", ""),
            ("Cable Curls", "4-5*12", "50, 40x4"),
            ("Back Extension", "4*12 @ 25+", ""),
        ]
        for idx, (nm, det, vol) in enumerate(sat_lifts):
            grid[11 + idx][23], grid[11 + idx][24], grid[11 + idx][25] = nm, det, vol

        # Week 2 (Row 19): Mon 12/14/2026 & Tue 12/15/2026 with notes
        for col, name, dt_str, loc in [(1, "Monday", "12/14/2026", "Lakewood"), (5, "Tuesday", "12/15/2026", "Lakewood")]:
            grid[19][col], grid[19][col + 1], grid[19][col + 3] = name, dt_str, loc
            grid[20][col + 1], grid[20][col + 2], grid[20][col + 3] = "Exercise", "Time", "Cals"
            grid[21][col] = "Cardio"
            grid[22][col + 1], grid[22][col + 2], grid[22][col + 3] = "Lift", "Details", "Volume Complete"
            grid[24][col] = "Weight"
        grid[21][2], grid[21][3] = "Swim", "14 Laps"
        grid[23][2] = "*Additional @ Castlewood"
        grid[23][6], grid[23][7], grid[23][8] = "Bench", "4*8", "205, 225"
        grid[25][5] = "completed 12/16"

        buf = _io.StringIO()
        _csv.writer(buf).writerows(grid)
        sample_csv = buf.getvalue()

        parsed = parse_workout_csv(sample_csv)
        self.assertIsNotNone(parsed["bigThree"])
        self.assertEqual(parsed["bigThree"]["currentTotal"], 1262.5)
        self.assertEqual(parsed["bigThree"]["goalTotal"], 1300.0)
        self.assertEqual(len(parsed["bigThree"]["lifts"]), 3)

        # Thursday 12/10/2026 is a training day; Friday 12/11 is rest -> Next Workout must be Saturday 12/12
        win_thu = select_workout_window(parsed, today=date(2026, 12, 10))
        self.assertTrue(win_thu["today"]["hasWorkout"])
        self.assertEqual(win_thu["today"]["location"], "Lakewood")
        self.assertEqual(win_thu["today"]["liftCount"], 6)
        self.assertEqual(win_thu["today"]["completedLiftCount"], 5)
        self.assertEqual(win_thu["today"]["status"], "in_progress")

        next_sat = win_thu["nextWorkout"]
        self.assertIsNotNone(next_sat)
        self.assertEqual(next_sat["date"], "2026-12-12")
        self.assertEqual(next_sat["relativeLabel"], "In 2 days")
        self.assertEqual(next_sat["cardio"][0]["exercise"], "Swim")
        self.assertEqual(next_sat["cardio"][0]["time"], "12 Laps")
        # Verifies 7th lift ("Back Extension") sharing the "Weight" row is captured
        self.assertEqual(next_sat["liftCount"], 7)
        self.assertEqual(next_sat["lifts"][-1]["name"], "Back Extension")
        self.assertEqual(next_sat["lifts"][-1]["details"], "4*12 @ 25+")

        # Friday 12/11/2026 is a Rest Day -> Today = rest, Last = Thu, Next = Tomorrow (Sat)
        win_fri = select_workout_window(parsed, today=date(2026, 12, 11))
        self.assertFalse(win_fri["today"]["hasWorkout"])
        self.assertEqual(win_fri["today"]["status"], "rest")
        self.assertEqual(win_fri["lastWorkout"]["date"], "2026-12-10")
        self.assertEqual(win_fri["nextWorkout"]["relativeLabel"], "Tomorrow")

        # Monday 12/14/2026 captures Swim cardio + "*Additional @ Castlewood" note; Tuesday 12/15 captures "completed 12/16"
        mon = parsed["days"][date(2026, 12, 14)]
        self.assertEqual(mon["cardio"][0]["time"], "14 Laps")
        self.assertIn("Additional @ Castlewood", mon["notes"])
        tue = parsed["days"][date(2026, 12, 15)]
        self.assertIn("completed 12/16", tue["notes"])

        # API tests: demo mode, auth protection, save & clear config
        with urlopen(f"{self.base_url}/api/workout?demo=1") as resp:
            demo = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(demo["configured"])
            self.assertTrue(demo["demo"])
            self.assertTrue(demo["today"]["hasWorkout"])
            self.assertIsNotNone(demo["nextWorkout"])
            self.assertEqual(len(demo["weekDays"]), 7)

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/workout/config")
        self.assertEqual(ctx.exception.code, 401)

        save_req = Request(
            f"{self.base_url}/api/workout/config",
            data=json.dumps(
                {
                    "url": "https://docs.google.com/spreadsheets/d/1TestSheetId123/edit#gid=0",
                    "sheetName": "Compound Progression and Cardio",
                    "refreshSeconds": 600,
                }
            ).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer secret-token", "Content-Type": "application/json"},
        )
        with urlopen(save_req) as resp:
            saved = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(saved["ok"])
            self.assertTrue(saved["configured"])
            self.assertTrue(saved["urlSet"])
            self.assertNotIn("url", saved)
            self.assertEqual(saved["urlHost"], "docs.google.com")

        del_req = Request(
            f"{self.base_url}/api/workout/config",
            method="DELETE",
            headers={"Authorization": "Bearer secret-token"},
        )
        with urlopen(del_req) as resp:
            cleared = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(cleared["ok"])
            self.assertFalse(cleared["configured"])

    def test_local_brief_parsers_and_api(self) -> None:
        """NWS alerts, US AQI, RSS traffic/news filtering, and /api/local-brief work cleanly."""
        # 1. NWS alert normalization, severity sorting, and deduplication
        nws_raw = {
            "features": [
                {
                    "properties": {
                        "status": "Actual",
                        "event": "Wind Advisory",
                        "severity": "Minor",
                        "urgency": "Expected",
                        "headline": "Wind Advisory issued until 8 PM EST",
                        "areaDesc": "Cuyahoga County",
                        "senderName": "NWS Cleveland OH",
                        "ends": "2026-12-30T01:00:00Z",
                    }
                },
                {
                    "properties": {
                        "status": "Actual",
                        "event": "Tornado Warning",
                        "severity": "Extreme",
                        "urgency": "Immediate",
                        "headline": "Tornado Warning in effect",
                        "areaDesc": "Cuyahoga County",
                        "senderName": "NWS Cleveland OH",
                        "ends": "2026-12-30T00:30:00Z",
                    }
                },
                {
                    # Duplicate event + ends should be deduplicated
                    "properties": {
                        "status": "Actual",
                        "event": "Wind Advisory",
                        "severity": "Minor",
                        "headline": "Wind Advisory duplicate",
                        "ends": "2026-12-30T01:00:00Z",
                    }
                },
                {
                    # Test/Exercise alerts must be ignored
                    "properties": {
                        "status": "Test",
                        "event": "Required Weekly Test",
                        "severity": "Minor",
                    }
                },
            ]
        }
        alerts = parse_nws_alerts(nws_raw)
        self.assertEqual(len(alerts), 2)
        self.assertEqual(alerts[0]["event"], "Tornado Warning")
        self.assertEqual(alerts[0]["level"], "severe")
        self.assertEqual(alerts[1]["event"], "Wind Advisory")
        self.assertEqual(alerts[1]["level"], "advisory")

        # 2. US AQI categories
        self.assertEqual(describe_us_aqi(28), ("Good", "good"))
        self.assertEqual(describe_us_aqi(75), ("Moderate", "moderate"))
        self.assertEqual(describe_us_aqi(130), ("Sensitive", "sensitive"))
        self.assertEqual(describe_us_aqi(175), ("Unhealthy", "unhealthy"))
        self.assertEqual(describe_us_aqi(260), ("Hazardous", "hazardous"))
        self.assertEqual(describe_us_aqi(None), ("Unknown", "unknown"))

        # 3. RSS parsing + Google News publisher stripping + road-traffic filtering
        sample_rss = b"""<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>I-90 eastbound lanes closed after overturned semi - News 5 Cleveland</title>
            <source>News 5 Cleveland</source>
            <pubDate>Tue, 29 Dec 2026 18:00:00 GMT</pubDate>
          </item>
          <item>
            <title>Small plane crash investigated near regional airport - Fox 8</title>
            <source>Fox 8</source>
            <pubDate>Tue, 29 Dec 2026 19:00:00 GMT</pubDate>
          </item>
          <item>
            <title>Local elementary school closes early for winter break - Cleveland.com</title>
            <source>Cleveland.com</source>
            <pubDate>Tue, 29 Dec 2026 17:00:00 GMT</pubDate>
          </item>
          <item>
            <title>ODOT schedules overnight bridge construction on I-480 - WKYC</title>
            <source>WKYC</source>
            <pubDate>Tue, 29 Dec 2026 16:00:00 GMT</pubDate>
          </item>
          <item>
            <title>Traffic stop on I-71 near Morse Road, Columbus OH - NewsBreak</title>
            <source>NewsBreak</source>
            <pubDate>Tue, 29 Dec 2026 15:30:00 GMT</pubDate>
          </item>
          <item>
            <title>Heavy traffic delays reported along I-270 in Columbus - 10TV</title>
            <source>10TV</source>
            <pubDate>Tue, 29 Dec 2026 15:00:00 GMT</pubDate>
          </item>
        </channel></rss>"""
        parsed_items = parse_rss_items(sample_rss)
        self.assertEqual(len(parsed_items), 6)
        self.assertEqual(parsed_items[0]["source"], "Fox 8")  # newest first
        self.assertNotIn(" - News 5 Cleveland", parsed_items[1]["title"])

        traffic = filter_traffic_items(parsed_items)
        self.assertEqual(len(traffic), 3)
        self.assertEqual(traffic[0]["tag"], "CLOSURE")
        self.assertEqual(traffic[0]["severity"], "high")
        self.assertEqual(traffic[1]["tag"], "ROADWORK")
        self.assertEqual(traffic[1]["severity"], "med")
        # "Columbus" must not trigger "bus" -> TRANSIT, and routine "Traffic stop" is excluded
        self.assertEqual(traffic[2]["tag"], "TRAFFIC")

        # 4. /healthz exposes localBriefConfigured and /api/local-brief handles unconfigured + demo
        with urlopen(f"{self.base_url}/healthz") as resp:
            hz = json.loads(resp.read().decode("utf-8"))
            self.assertIn("localBriefConfigured", hz)
            self.assertFalse(hz["localBriefConfigured"])

        with urlopen(f"{self.base_url}/api/local-brief") as resp:
            unconfigured = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(unconfigured["configured"])
            self.assertEqual(unconfigured["alerts"], [])

        with urlopen(f"{self.base_url}/api/local-brief?demo=1") as resp:
            demo = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(demo["configured"])
            self.assertTrue(demo["demo"])
            self.assertGreaterEqual(len(demo["alerts"]), 1)
            self.assertGreaterEqual(len(demo["traffic"]), 1)
            self.assertGreaterEqual(len(demo["news"]), 1)
            self.assertIsNotNone(demo["aqi"])
            self.assertIsNotNone(demo["map"])
            self.assertGreaterEqual(len(demo["map"]["demoFlowSegments"]), 1)

        # 5. TomTom Incidents v5 parser (interstate/highway priority) + /api/traffic/config CRUD
        tomtom_raw = {
            "incidents": [
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [-83.01, 39.99]},
                    "properties": {
                        "iconCategory": 8,
                        "magnitudeOfDelay": 0,
                        "events": [{"description": "Closed"}],
                        "from": "Vassar Pl",
                        "to": "N Star Rd",
                        "roadNumbers": [],
                        "startTime": "2026-05-01T12:00:00Z",
                        "timeValidity": "present",
                    },
                },
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [-83.028, 40.008]},
                    "properties": {
                        "iconCategory": 9,
                        "magnitudeOfDelay": 1,
                        "events": [{"description": "Roadworks"}],
                        "from": "Lane Ave",
                        "to": "Lane Ave",
                        "delay": 180,
                        "roadNumbers": ["SR-315"],
                        "timeValidity": "present",
                    },
                },
                {
                    "type": "Feature",
                    "geometry": {"type": "LineString", "coordinates": [[-82.875, 39.98], [-82.873, 39.96]]},
                    "properties": {
                        "iconCategory": 8,
                        "magnitudeOfDelay": 3,
                        "events": [{"description": "Road closed"}],
                        "from": "Airport Rd",
                        "to": "Broad St",
                        "delay": 840,
                        "roadNumbers": ["I-270"],
                        "timeValidity": "present",
                    },
                },
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": [-83.0, 40.0]},
                    "properties": {
                        "iconCategory": 9,
                        "events": [{"description": "Future paving"}],
                        "timeValidity": "future",
                    },
                },
            ]
        }
        tt_items = parse_tomtom_incidents(tomtom_raw)
        self.assertEqual(len(tt_items), 3)
        # Interstate I-270 ranks #1, State Route SR-315 ranks #2, old residential side street ranks #3
        self.assertEqual(tt_items[0]["road"], "I-270")
        self.assertEqual(tt_items[0]["tag"], "CLOSURE")
        self.assertEqual(tt_items[0]["delayMinutes"], 14)
        self.assertEqual(tt_items[1]["road"], "SR-315")
        self.assertEqual(tt_items[1]["tag"], "ROADWORK")
        self.assertIn("Vassar Pl", tt_items[2]["title"])

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/traffic/config")
        self.assertEqual(ctx.exception.code, 401)

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{self.base_url}/api/traffic/tile/flow/11/551/778.png")
        self.assertEqual(ctx.exception.code, 404)

        # Zoom-only update works even before a TomTom key is saved
        zoom_only = Request(
            f"{self.base_url}/api/traffic/config",
            data=json.dumps({"zoom": 13}).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer secret-token", "Content-Type": "application/json"},
        )
        with urlopen(zoom_only) as resp:
            z_saved = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(z_saved["ok"])
            self.assertFalse(z_saved["configured"])
            self.assertEqual(z_saved["zoom"], 13)

        save_tt = Request(
            f"{self.base_url}/api/traffic/config",
            data=json.dumps({"tomtomApiKey": "demo-secret-key-9876", "zoom": 12}).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer secret-token", "Content-Type": "application/json"},
        )
        with urlopen(save_tt) as resp:
            saved = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(saved["ok"])
            self.assertTrue(saved["configured"])
            self.assertEqual(saved["zoom"], 12)
            self.assertEqual(saved["keyHint"], "...9876")
            self.assertNotIn("tomtomApiKey", saved)

        # Updating zoom afterwards must preserve the saved TomTom key
        zoom_keep_key = Request(
            f"{self.base_url}/api/traffic/config",
            data=json.dumps({"zoom": 10}).encode("utf-8"),
            method="POST",
            headers={"Authorization": "Bearer secret-token", "Content-Type": "application/json"},
        )
        with urlopen(zoom_keep_key) as resp:
            kept = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(kept["ok"])
            self.assertTrue(kept["configured"])
            self.assertEqual(kept["zoom"], 10)
            self.assertEqual(kept["keyHint"], "...9876")

        del_tt = Request(
            f"{self.base_url}/api/traffic/config",
            method="DELETE",
            headers={"Authorization": "Bearer secret-token"},
        )
        with urlopen(del_tt) as resp:
            cleared = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(cleared["ok"])
            self.assertFalse(cleared["configured"])

    def test_buttons_sse_and_debounce(self) -> None:
        """Verify ButtonEventBroker debounce, /api/buttons status, POST /api/buttons/<n>, and /api/events SSE."""
        # 1. Per-button debounce suppresses rapid bounce within 180ms, allows other buttons or later press
        broker = ButtonEventBroker(debounce_seconds=0.18)
        self.assertIsNotNone(broker.emit(3, source="gpio", now_mono=10.00))
        self.assertIsNone(broker.emit(3, source="gpio", now_mono=10.05))  # bounced
        self.assertIsNotNone(broker.emit(4, source="gpio", now_mono=10.06))  # different button ok
        self.assertIsNotNone(broker.emit(3, source="gpio", now_mono=10.25))  # past debounce window
        self.assertEqual(broker.stats()["pressCount"], 3)
        broker.close()

        # 2. /api/buttons & /healthz report pin map and safe disabled state in test mode
        with urlopen(f"{self.base_url}/api/buttons") as resp:
            btn_status = json.loads(resp.read().decode("utf-8"))
            self.assertFalse(btn_status["gpioActive"])
            self.assertEqual(btn_status["pins"], {"1": 17, "2": 27, "3": 22, "4": 23, "5": 24})

        # 3. Auth-gated POST /api/buttons/<1-5>
        with self.assertRaises(HTTPError) as ctx:
            urlopen(Request(f"{self.base_url}/api/buttons/4", method="POST"))
        self.assertEqual(ctx.exception.code, 401)

        with self.assertRaises(HTTPError) as ctx:
            urlopen(
                Request(
                    f"{self.base_url}/api/buttons/9",
                    method="POST",
                    headers={"Authorization": "Bearer secret-token"},
                )
            )
        self.assertEqual(ctx.exception.code, 400)

        # 4. Real SSE stream receives `ready` and live `button` events pushed via POST /api/buttons/4
        ready_seen = threading.Event()
        received: list[dict] = []

        def _consume_sse() -> None:
            with urlopen(f"{self.base_url}/api/events", timeout=5) as stream:
                event_type = ""
                for raw_line in stream:
                    line = raw_line.decode("utf-8").strip()
                    if line.startswith("event:"):
                        event_type = line.split(":", 1)[1].strip()
                    elif line.startswith("data:"):
                        payload = json.loads(line.split(":", 1)[1].strip())
                        if event_type == "ready":
                            ready_seen.set()
                        elif event_type == "button":
                            received.append(payload)
                            return

        sse_thread = threading.Thread(target=_consume_sse, daemon=True)
        sse_thread.start()
        self.assertTrue(ready_seen.wait(timeout=3.0), "SSE stream did not emit ready frame")

        trigger_req = Request(
            f"{self.base_url}/api/buttons/4",
            method="POST",
            headers={"Authorization": "Bearer secret-token"},
        )
        with urlopen(trigger_req) as resp:
            res = json.loads(resp.read().decode("utf-8"))
            self.assertTrue(res["ok"])
            self.assertEqual(res["event"]["button"], 4)
            self.assertGreaterEqual(res["subscribers"], 1)

        sse_thread.join(timeout=3.0)
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["button"], 4)
        self.assertEqual(received[0]["source"], "api")


if __name__ == "__main__":
    unittest.main()
