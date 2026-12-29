# HealthBridge Roadmap & Multi-Device Handoff

Current pre-1.0 versions:
- **Android App:** `v0.9.2` (`app/build.gradle.kts`, version callout in **Settings**, includes Workout Plan Google Sheets control)
- **Raspberry Pi Server & Dashboard:** `v0.9.2` (`raspberry-pi/server.py`, `raspberry-pi/static/index.html`, `/healthz`)

---

## 5-Button View Map (`BUTTON_MAP` in `raspberry-pi/static/index.html`)

Repeated presses on buttons with multiple views cycle cleanly between sub-views (indicated by `● ○` / `○ ●` dots in the header).

| Button | Physical Keycap | Primary View (Implemented) | Secondary Toggle View |
| :--- | :--- | :--- | :--- |
| **1** (`GPIO17`, Pin 11) | CF Burgundy | Screen On / Off blackout overlay | — |
| **2** (`GPIO27`, Pin 13) | Iridium Gold | Clock Face + Live Current Weather | *(Optional future weather radar)* |
| **3** (`GPIO22`, Pin 15) | Iridium Gold | Health Dashboard (Today + YTD Steps, `mi`/`lbs`, Sleep/Wake times) | **Implemented (`v0.9.2`):** Workout Plan *(Google Sheets Today + Next Workout + Week & Big Three)* |
| **4** (`GPIO23`, Pin 16) | Iridium Gold | Calendar + 4-Part Daypart & Per-Event Hourly Forecast + Sunrise/Sunset + Auto-Scroll | **Planned:** Traffic / Local News / Local Alerts |
| **5** (`GPIO24`, Pin 18) | Iridium Gold | 3D Printers *(2× Bambu Lab X1C LAN MQTT + AMS / AMS 2 Pro + RTSPS snapshots)* | **Implemented (`v0.9.1`):** Home Server & Network *(Ubuntu agent + Docker + LAN/WAN uptime & latency + Pi-hole v6 HTTPS)* |

---

## Next Tasks (In Priority Order)

### 1. Button 3 Toggle — Upcoming Workout View (`v0.9.2`) — Completed
- [x] Confirmed Google Sheets calendar-grid format (*Compound Progression and Cardio*) with Today's Plan + Next Workout preview.
- [x] Added zero-dependency Python parser module (`raspberry-pi/workout_client.py`) with RAM caching and gitignored config file (`workout_config.json`), plus `/api/workout` (`?demo=1`, `?refresh=1`), `/api/workout/config`, and unit tests.
- [x] Converted `BUTTON_MAP[3]` to `action: "cycle"` (`["health", "workout"]`) with `● ○ 3` / `○ ● 3` header dots and slow auto-scroll for long sessions.

### 2. Button 4 Toggle — Traffic, Local News & Alerts (`v0.9.3`)
- [ ] Confirm commute corridors/routes, preferred local news RSS feeds, and local alert/incident sources.
- [ ] Add a zero-dependency feed/aggregator module with RAM caching and `/api/local-info` (`?demo=1`, `?refresh=1`).
- [ ] Convert `BUTTON_MAP[4]` to `action: "cycle"` (`["calendar", "local_info"]`) with `● ○ 4` / `○ ● 4` header dots.

### 3. Hardware & Physical Switch Integration (`v1.0.0` Prep)
- [ ] Complete enclosure assembly & internal wiring per [`docs/images/switch-wiring-diagram.png`](docs/images/switch-wiring-diagram.png) and [`docs/images/power-wiring-diagram.png`](docs/images/power-wiring-diagram.png).
- [ ] Wire physical Cherry MX GPIO button listener (active-LOW on Pins 11, 13, 15, 16, 18 with Pin 14 common GND) → Server-Sent Events (`/api/events`) calling `window.healthBridgeControls.pressButton(n)` in `index.html`.
- [ ] Optional: Enable `LAN Only Liveview` on both X1C printers and install `ffmpeg` on the Raspberry Pi for static camera snapshots on Button 5.
- [ ] Optional: Verify overnight Android background sync (`SyncAlarmReceiver` Doze watchdog + `HealthSyncWorker` OS `stopReason` logging) over several days.

---

## Project Conventions & Guardrails

- **Display Target:** JRP7002 7" non-touch HDMI display at fixed **`1024×600`**, zero scrollbars, dark **Matte Charcoal + CF Burgundy (`#c93b4b`) + Iridium Gold (`#c8b097`)** theme.
- **Pi 3 Performance Budget:** Keep the backend pure Python 3 standard library (`~20–30 MB` RAM), cache external feeds in RAM (minimize microSD writes), keep the UI in a single Chromium tab (`index.html`), pause polling/auto-scroll on hidden views and when Screen Off is active, and avoid continuous video streams (use on-demand static JPEG snapshots).
- **Secrets Hygiene:** Never commit private LAN credentials, API passwords, `.ics` feed URLs, or local database files. Keep runtime configs in gitignored files inside `raspberry-pi/` (`calendar_urls.txt`, `weather_location.json`, `bambu_printers.json`, `homelab_config.json`, `healthbridge.db`).
- **Verification:**
  - Android: `./gradlew :app:assembleDebug :app:testDebugUnitTest`
  - Raspberry Pi: `py -m unittest discover -s raspberry-pi -p "test_*.py" -v` (or `python3` on Linux/macOS)
  - Visually preview `1024×600` dashboard changes before committing.
