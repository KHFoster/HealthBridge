#!/usr/bin/env python3
"""Unit tests for the HealthBridge Raspberry Pi server."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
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
from homelab_client import HomelabManager, parse_pihole_v6_summary, parse_ping_latency_ms
from server import APP_VERSION, HealthBridgeServer, HealthDatabase
from weather_client import WeatherClient, parse_open_meteo_forecast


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
        self.server = HealthBridgeServer(
            ("127.0.0.1", 0),
            db=self.db,
            api_token="secret-token",
            calendar_client=self.calendar_client,
            weather_client=self.weather_client,
            bambu_manager=self.bambu_manager,
            homelab_manager=self.homelab_manager,
        )
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        """Shut down the test HTTP server, close SQLite, and delete the temp directory."""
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


if __name__ == "__main__":
    unittest.main()
