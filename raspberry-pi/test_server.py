#!/usr/bin/env python3
"""Unit tests for the HealthBridge Raspberry Pi server."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from server import HealthBridgeServer, HealthDatabase


class HealthBridgeServerTest(unittest.TestCase):
    """End-to-end HTTP and SQLite tests exercising an ephemeral local HealthBridgeServer."""

    def setUp(self) -> None:
        """Start a fresh server bound to an OS-assigned localhost port with a temporary SQLite DB."""
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test.db"
        self.db = HealthDatabase(self.db_path, max_syncs=10)
        self.server = HealthBridgeServer(
            ("127.0.0.1", 0),
            db=self.db,
            api_token="secret-token",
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


if __name__ == "__main__":
    unittest.main()
