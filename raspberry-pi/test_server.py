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

from calendar_ics import CalendarClient, parse_ics_to_window
from server import HealthBridgeServer, HealthDatabase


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
        self.server = HealthBridgeServer(
            ("127.0.0.1", 0),
            db=self.db,
            api_token="secret-token",
            calendar_client=self.calendar_client,
        )
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        """Shut down the test HTTP server, close SQLite, and delete the temp directory."""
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
        """Verify `/healthz` reports status metadata and `/` returns the dashboard HTML."""
        with urlopen(f"{self.base_url}/healthz") as resp:
            self.assertEqual(resp.status, 200)
            body = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(body["status"], "ok")
            self.assertTrue(body["authRequired"])

        with urlopen(f"{self.base_url}/") as resp:
            self.assertEqual(resp.status, 200)
            html = resp.read().decode("utf-8")
            self.assertIn("HealthBridge", html)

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


if __name__ == "__main__":
    unittest.main()
