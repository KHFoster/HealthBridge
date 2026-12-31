# HealthBridge

A local-first desk dashboard and companion Android app that bridges **Samsung Health** (via **Health Connect**), calendars, live weather, workouts, traffic/safety alerts, 3D printers, and home-server telemetry onto a self-hosted **Raspberry Pi 3** driving a **JRP7002 7" non-touch HDMI display (`1024×600`)** with **5 physical Cherry MX switches**.

---

## Software Architecture & System Overview

![HealthBridge Software Architecture & Data Flow](docs/images/software-architecture.png)

HealthBridge is split into three tightly decoupled layers that communicate over your private home LAN with **zero cloud relays** for personal health, printer, or homelab data:

### 1. Android Companion App (`app/` — Kotlin + Jetpack Compose, `v0.9.5`)
- **Data Collection (`HealthConnectRepository.kt`):** Queries Android's Health Connect API using deduplicated `aggregate()` calls (Steps, Distance, Calories, YTD Steps) and time-series records (Heart Rate, Resting HR, SpO2, Sleep Stages, Workouts, Weight/Body Fat), packaging them into a versioned `schemaVersion: 1` JSON `HealthPayload`.
- **Three-Layer Background Sync (`SyncManager.kt`, `HealthSyncWorker.kt`, `SyncAlarmReceiver.kt`):**
  1. **Periodic `WorkManager`** handles normal daytime intervals and exponential retries.
  2. **Exact-Alarm Doze Watchdog (`SyncAlarmReceiver`)** (`AlarmManager.setExactAndAllowWhileIdle` via `SCHEDULE_EXACT_ALARM`, falling back to `setAndAllowWhileIdle`, + brief partial `WakeLock`) runs `syncOnce()` directly inside `goAsync()` during Android's Doze allowlist window so Samsung One UI App Standby and overnight Deep Doze cannot defer syncs—serialized with a `Mutex` to prevent concurrent trigger races.
  3. **Wi-Fi Reconnect Catch-Up** (`ConnectivityManager.NetworkCallback` + `TRANSPORT_WIFI` one-time worker) syncs automatically whenever your phone returns home.
- **State & Remote Pi Control (`HealthBridgeViewModel.kt`, `PiApiClient.kt`, `SyncPreferences.kt`):** Persists settings and a 25-entry **Sync Log** in Jetpack DataStore, checks Android 17 `ACCESS_LOCAL_NETWORK`, `isIgnoringBatteryOptimizations()`, and `canScheduleExactAlarms()` (with 1-tap **Set Unrestricted** / **Allow Alarms** cards + green status footer), and exposes 3 Material 3 tabs (**Bridge**, **Calendars**, **Settings**) to remotely manage Pi calendars, weather location, traffic map zoom, and workout sheet URLs over HTTP JSON.

### 2. Raspberry Pi 3 Hub (`raspberry-pi/` — Pure Python 3 Stdlib, `v0.9.4`)
- **Core Server (`server.py`):** A zero-dependency `ThreadingHTTPServer` (~25 MB RAM, no `pip` installs) running under `systemd`. Incoming Android health payloads are stored in **SQLite WAL mode** (auto-pruned to 200 snapshots to protect the microSD card), while all external/LAN feeds are cached in RAM. Private credentials and runtime configs live strictly in gitignored JSON/text files on the Pi so API keys never touch the browser.
- **Modular Domain Clients:**
  - `calendar_ics.py` & `weather_client.py` — RFC 5545 `.ics` recurrence parser (Google/Outlook) and Open-Meteo 7-day / 4-part daypart / hourly weather + sunrise/sunset.
  - `workout_client.py` — Google Sheets calendar-grid CSV parser computing Today's session, Next Workout, Mon–Sun strip, and Big Three totals.
  - `local_brief_client.py` — Parallel aggregator for NWS active alerts (`api.weather.gov`), Open-Meteo US AQI, RAM-cached server-side TomTom dark traffic flow/incident tile proxy + highway-prioritized incidents (with zero-key RSS fallback), and geo-scoped Local News.
  - `bambu_client.py` — Persistent stdlib TLS MQTT subscribers (port `8883`) for dual Bambu Lab X1C printers + AMS/AMS 2 Pro, paired with cached on-demand `ffmpeg` RTSPS camera snapshots (port `322`).
  - `homelab_client.py` & `homelab_agent.py` — Polls a lightweight stdlib agent on an Ubuntu home server (`:8787`) for CPU/RAM/Disk/Temp + `docker ps -a`, queries Pi-hole v6 over LAN HTTPS (`X-FTL-SID`), and runs a background LAN/WAN ping prober with rolling uptime sparklines.
- **Physical Switch Input (`gpio_buttons.py`):** Monitors Pins 11, 13, 15, 16, and 18 (active-LOW to Pin 14 GND with internal pull-ups and 180 ms software debounce via `gpiozero` / `RPi.GPIO`) and fans presses out through a thread-safe `ButtonEventBroker` over **Server-Sent Events (`GET /api/events`)**—also triggerable remotely via `POST /api/buttons/1–5`.

### 3. JRP7002 Kiosk Dashboard (`raspberry-pi/static/index.html` — Single-Tab `1024×600` SPA)
- **Zero-Framework Frontend:** Self-contained HTML/CSS/JS with inline SVG charts and a pure Web Mercator Esri Dark Gray Canvas + TomTom tile renderer—no React/Chart.js/Leaflet CDN bundles, keeping Pi 3 Chromium memory low and startup fast.
- **How App, Pi & Display Interact:**
  1. The **Android app** pushes health data (`POST /api/health`) and configuration changes (`/api/calendar/sources`, `/api/weather/location`, `/api/traffic/config`, `/api/workout/config`) to `server.py` over LAN.
  2. **Chromium** on the JRP7002 holds a single idle `EventSource("/api/events")` connection. Pressing a physical Cherry MX switch (or keyboard `1`–`5`) fires `pressButton(n)` in milliseconds—switching screens or cycling sub-views (`● ○` ⇄ `○ ●`).
  3. **Power-Aware Polling & Auto-Scroll:** Background refresh timers and smooth list auto-scrolls automatically pause whenever a view is hidden or **Button 1 (Screen Off)** is active, resuming immediately when a view returns to screen. Each footer cross-checks `DASHBOARD_VERSION` against `/healthz` to flag partial deploys.

---

## Previews & Enclosure Design

Palette: **PLA Matte Charcoal (`11101`)** housing with **CF Burgundy Red (`PLA-CF 14200`)** and **Iridium Gold Metallic (`PLA Metal 13400`)** accents matched across the Android app, Raspberry Pi dashboard, and 5-key desk enclosure.

### Android App (Jetpack Compose)
| Light Mode | Dark Mode |
| :---: | :---: |
| <img src="docs/images/android-bridge-light.png" alt="HealthBridge Android Dashboard Light Mode" width="280" /> | <img src="docs/images/android-bridge-dark.png" alt="HealthBridge Android Dashboard Dark Mode" width="280" /> |

### Raspberry Pi 3 Dashboard — JRP7002 (`1024×600`)
**Health Dashboard (Button 3 Toggle 1 — CF Burgundy & Iridium Gold):**

![HealthBridge JRP7002 Health Dashboard](docs/images/dashboard-jrp7002-burgundy-gold.png)

| Clock Face + Live Weather (Button 2) | Workout Plan — Google Sheets (Button 3 Toggle 2) |
| :---: | :---: |
| <img src="docs/images/dashboard-jrp7002-clock.png" alt="HealthBridge Clock Face View" width="420" /> | <img src="docs/images/dashboard-jrp7002-workout.png" alt="HealthBridge Workout Plan View" width="420" /> |

| Calendar & Daypart Forecast (Button 4 Toggle 1) | Traffic Map, NWS Alerts & Local News (Button 4 Toggle 2) |
| :---: | :---: |
| <img src="docs/images/dashboard-jrp7002-calendar.png" alt="HealthBridge Calendar View" width="420" /> | <img src="docs/images/dashboard-jrp7002-traffic.png" alt="HealthBridge Traffic Map and Alerts View" width="420" /> |

| 3D Printers — Bambu X1C LAN (Button 5 Toggle 1) | Home Server & Network — Docker & Pi-hole (Button 5 Toggle 2) |
| :---: | :---: |
| <img src="docs/images/dashboard-jrp7002-printers.png" alt="HealthBridge Bambu X1C Printers View" width="420" /> | <img src="docs/images/dashboard-jrp7002-homelab.png" alt="HealthBridge Home Server and Network View" width="420" /> |

### All-in-One 3D-Printable Enclosure
Front-chin 5-key enclosure concept in **PLA Matte Charcoal** with **1× CF Burgundy** (`SW1` — Screen On/Off) and **4× Iridium Gold** (`SW2`–`SW5`) Cherry MX keycaps housing the Raspberry Pi 3 and JRP7002 7" display:

![All-in-One Raspberry Pi 3 and JRP7002 Enclosure — CF Burgundy and Iridium Gold](docs/images/enclosure-concept.jpg)

---

## Hardware Bill of Materials (BOM)

Parts list for building the all-in-one **Raspberry Pi 3 + JRP7002 7" display** desk enclosure with **5 Cherry MX input switches**, low-profile internal HDMI, and rear USB-C power splitting into two Micro-USB plugs.

### Core Electronics & Consumables
| Qty | Item | Notes |
| :---: | :--- | :--- |
| 1 | **Raspberry Pi 3** (Model B / B+) + microSD card | Runs `server.py` + `1024×600` Chromium kiosk |
| 1 | **JRP7002** 7" Non-Touch HDMI Display (`1024×600`) | Outer module ~`164.90 × 124.27 × 15.15 mm`; verify PCB holes with calipers |
| 5 | **Cherry MX** mechanical switches + keycaps | `14 × 14 mm` plate cutout, `1.5 mm` plate thickness, `19.05 mm` spacing |
| 1 | **5 V / 3 A USB-C power supply** | Plugs into the rear `#4090` USB-C breakout |
| — | Hookup wire (**24–26 AWG** switches, **20–22 AWG** power) | Stranded silicone wire recommended inside enclosure |
| — | Solder & heat-shrink tubing | For `#4090` power split, `#1826` Micro-B plugs, and switch joints |
| — | M2 / M2.5 / M3 screws, brass standoffs & rubber feet | For Pi 3, JRP7002, `#4090`, back cover, and non-slip base |

### Connectors, Internal Cabling & Tooling (DigiKey)
| Qty | Category | DigiKey Part # | Manufacturer / Part # | Description |
| :---: | :--- | :--- | :--- | :--- |
| 5 | Switch Harness | `952-2033-ND` | Harwin `M20-1070500` | 2×5 (10-pos) 2.54 mm female crimp housing (fits Pi 3 Pins 11–20) |
| 50 | Switch Harness | `952-2158-ND` | Harwin `M20-1180042` | Female crimp socket contact, gold-plated, 22–30 AWG *(6 needed + spares)* |
| 1 | Tooling | `1528-350-ND` | Adafruit `350` *(Engineer PA-09)* | Precision hand crimper, 20–32 AWG (works for M20 & JST-XH) |
| 2 | Internal HDMI | `1528-2362-ND` | Adafruit `3548` | DIY Straight Standard HDMI Plug A adapter |
| 2 | Internal HDMI | `1528-2363-ND` | Adafruit `3549` | DIY Right-Angle (R-bend) Standard HDMI Plug A adapter |
| 2 | Internal HDMI | `1528-2364-ND` | Adafruit `3550` | DIY Right-Angle (L-bend) Standard HDMI Plug A adapter |
| 2 | Internal HDMI | `1528-2375-ND` | Adafruit `3561` | DIY HDMI FPC ribbon jumper, 20 cm (7.874") |
| 2 | Internal HDMI | `1528-2376-ND` | Adafruit `3562` | DIY HDMI FPC ribbon jumper, 30 cm (11.8") |
| 3 | Internal Power | `1528-1395-ND` | Adafruit `1826` | Slim DIY Micro-USB B 5-pos male solder plug *(2 needed + 1 spare)* |
| 2 | Power Input | `1528-2873-ND` | Adafruit `4090` | USB-C breakout board w/ dual 5.1 kΩ CC pull-downs (5 V sink) |

*(Optional: Adafruit `4218` / `1528-4218-ND` round panel-mount USB-C extension if not recessing `#4090` directly into the enclosure wall.)*

### 5-Switch Raspberry Pi 3 GPIO Pinout (Active-LOW, Internal Pull-Ups)
Repeated presses on Buttons **3**, **4**, and **5** cycle cleanly between their paired sub-views (indicated by `● ○` / `○ ●` header dots), driven directly by `gpio_buttons.py` → Server-Sent Events (`/api/events`).

| Switch | Assigned Views | Signal | Physical Pin | Common Return |
| :--- | :--- | :--- | :---: | :--- |
| **SW1** | Screen On / Off | `GPIO17` | **11** | `GND` (**Pin 14**) |
| **SW2** | Clock Face + Live Current Weather | `GPIO27` | **13** | `GND` (**Pin 14**) |
| **SW3** | Health Dashboard ⇄ Workout Plan | `GPIO22` | **15** | `GND` (**Pin 14**) |
| **SW4** | Calendar & Forecast ⇄ Traffic Map, Alerts & News | `GPIO23` | **16** | `GND` (**Pin 14**) |
| **SW5** | 3D Printers (Bambu X1C) ⇄ Home Server & Network | `GPIO24` | **18** | `GND` (**Pin 14**) |

![5x Cherry MX Switch Wiring Diagram to Raspberry Pi 3](docs/images/switch-wiring-diagram.png)

### Internal 5 V Power Wiring (Star-Split from Adafruit #4090)
Both the **Raspberry Pi 3** and **JRP7002 7" display** are powered via independent parallel **22 AWG** branches off the rear **Adafruit `#4090`** USB-C breakout into two **Adafruit `#1826`** slim Micro-USB B solder plugs (keeping display draw off the Pi's USB ports).

![Internal 5V Power Wiring Diagram for Raspberry Pi 3 and JRP7002](docs/images/power-wiring-diagram.png)

### SolidWorks Reference Specs
- **JRP7002 (`MPI7002`) mounting holes:** `156.90 mm (H) × 114.96 mm (V)` center-to-center, **`4× Ø3.00 mm`** (`M3` or `M2.5` if plating runs tight)
- **Raspberry Pi 3 mounting holes:** `M2.5` (`Ø2.75 mm`), `58.0 × 49.0 mm` pitch
- **Cherry MX cutout & keycap fit:** `14.00 × 14.00 mm` cutout, `1.50 mm` snap-in lip, `19.05 mm` (1u) spacing; adjust `X-Y hole compensation` (`-0.05 mm` to `-0.10 mm`) in Bambu Studio if stems feel loose

Editable SVG/HTML sources for the diagrams are saved in [`docs/source/`](docs/source/).

---

## Features

### Android App (`app/`)
- **Health Connect integration** (`androidx.health.connect:connect-client`):
  - **Steps & Distance** (deduplicated today totals via Health Connect `aggregate()`)
  - **Heart Rate, Resting HR & SpO2**
  - **Sleep Sessions & Stages** (Awake, Light, Deep, REM)
  - **Workouts / Exercise Sessions**
  - **Calories** (active energy + total energy including BMR estimate)
  - **Weight & Body Fat**
- **Android 17 (API 37) ready:** declares and requests `ACCESS_LOCAL_NETWORK` at runtime so LAN calls to `.local` hostnames or local IPs work cleanly.
- **Sync engine:** manual **Sync Now** button, periodic **WorkManager** background sync, a Doze-resilient `SyncAlarmReceiver` watchdog (`setAndAllowWhileIdle` + WakeLock direct sync), automatic **Wi-Fi Reconnect** catch-up, 1-tap **Unrestricted Battery** check, reboot schedule recovery, and a 25-entry **Sync Log** on the Bridge tab.
- **Material 3 UI (`v0.9.5`):** three-tab Compose app (**Bridge** dashboard + Sync Log, **Calendars** manager for Google/Outlook/iCloud `.ics` feeds, and **Settings** including **Weather Forecast Location**, **Traffic Map Zoom (`z9`–`z14`)**, **Workout Plan Google Sheets** sync control, and yearly step goal).

### Raspberry Pi 3 Webserver & Dashboard (`raspberry-pi/`)
- **Zero-dependency Python 3 server (`v0.9.4`)** (~20–30 MB RAM — no `pip` installs required):
  - `server.py` (`ThreadingHTTPServer` + SQLite WAL store, auto-pruned to 200 syncs)
  - `calendar_ics.py` (RFC 5545 `.ics` parser with recurrence expansion) & `weather_client.py` (Open-Meteo forecast + sunrise/sunset)
  - `workout_client.py` (Google Sheets calendar-grid CSV parser for Today's session, Next Workout, 7-day strip, and Big Three totals)
  - `local_brief_client.py` (NWS `api.weather.gov` alerts, Open-Meteo US AQI, RAM-cached TomTom dark Traffic Flow/Incidents proxy with highway priority & zero-key RSS fallback, and Local News RSS)
  - `bambu_client.py` (stdlib TLS MQTT + on-demand `ffmpeg` RTSPS camera snapshots for dual Bambu Lab X1C + AMS / AMS 2 Pro)
  - `homelab_client.py` & `homelab_agent.py` (Ubuntu CPU/RAM/Disk/Temp + Docker status, LAN/WAN ping latency & uptime sparklines, and Pi-hole v6 HTTPS telemetry)
  - `gpio_buttons.py` (active-LOW physical Cherry MX listener via `gpiozero` / `RPi.GPIO` with 180 ms debounce pushing live button events over Server-Sent Events `/api/events`)
- **Offline-friendly `1024×600` multi-view dashboard** tailored for the non-touch **JRP7002** display (keys `1`–`5`, physical Cherry MX switches, and `POST /api/buttons/<1-5>` all drive the same view controller):
  - **Button 1:** Screen On / Off blackout overlay
  - **Button 2:** Full-screen minimalist **Clock Face** with live current weather pill
  - **Button 3 (Cycles):** **Health Dashboard** (`mi`/`lbs`, 3×2 KPI cards, SVG Heart Rate & Hourly Steps charts, Sleep/Wake times, YTD Step Goal) ⇄ **Workout Plan** (Google Sheets Today + Next Workout + Weekly Strip & Big Three progress, with slow auto-scroll)
  - **Button 4 (Cycles):** **Calendar & Forecast** (auto-scrolling Today schedule with live `NOW` highlight, sunrise/sunset, 4-part daypart & per-event hourly forecast, 7-day outlook) ⇄ **Traffic & Alerts** (Esri Dark Gray Canvas map + live TomTom dark traffic flow & construction overlays, NWS alerts & US AQI banner, highway-prioritized incidents, and Local News)
  - **Button 5 (Cycles):** **3D Printers** (dual Bambu Lab X1C temps, print progress, AMS filaments & RFID `%`, RTSPS snapshots) ⇄ **Home Server & Network** (Ubuntu metrics, auto-scrolling Docker container health, LAN/WAN latency & uptime bars, Pi-hole v6 blocking stats)
  - Pauses hidden-view polling and auto-scroll automatically when switched away or Screen Off (`R` forces refresh; `D` toggles Demo Mode)
- Optional Bearer token auth via `HEALTHBRIDGE_TOKEN` and ready-to-use `systemd` unit (`healthbridge.service`).

---

## Quick Start

### 1. Android App (Samsung S23 Ultra / Android 8+)
1. Open this project in **Android Studio** and run `:app` on your device (`minSdk 26`, `targetSdk 37`).
2. In **Samsung Health → Settings → Health Connect**, allow Samsung Health to write the metrics you want to display.
3. Open **HealthBridge**:
   - Tap **Allow Access** for **Local Network Access** (Android 17+).
   - Tap **Grant Permissions** → **Allow all** → allow **background access**.
   - *(Samsung One UI tip)* Set **App info → HealthBridge → Battery → Unrestricted** so One UI doesn't delay scheduled `WorkManager` syncs.
4. In **Settings**, set **Endpoint URL** to `http://raspberrypi.local:8000/api/health` (or your Pi's LAN IP), add a Bearer token only if configured on the Pi, then tap **Save → Test**.
5. Switch to **Bridge** and tap **Sync Now** (then enable **Automatic background sync** in **Settings**).

### 2. Raspberry Pi 3 Server & JRP7002 Display
See [raspberry-pi/README.md](raspberry-pi/README.md) for the full Pi 3 setup, environment variables, `systemd` service setup, and Chromium kiosk flags.

Quick copy & run:
```bash
scp -r raspberry-pi pi@raspberrypi.local:/home/pi/healthbridge
ssh pi@raspberrypi.local
cd /home/pi/healthbridge
python3 server.py
```

Open `http://raspberrypi.local:8000/` in a browser, or launch Chromium in kiosk mode on the JRP7002 (use `--password-store=basic` to avoid keyring prompts and `--disable-gpu --disable-gpu-compositing` to avoid EGL ES 3.0 errors on the Pi 3 GPU).

---

## API Overview

| Method & Path | Auth | Purpose |
|---|---|---|
| `GET /` | None | `1024×600` non-touch multi-view web dashboard |
| `POST /api/health` | Bearer token (if set) | Ingest JSON payload (`schemaVersion: 1`) from Android app |
| `GET /api/health` | Bearer token (if set) | Connectivity check + latest snapshot (used by app's **Test** button) |
| `GET /api/health/latest` | None | Latest stored payload for the dashboard |
| `GET /api/health/history?limit=24` | None | Recent summary snapshots |
| `GET /api/calendar` | None | Merged Today + 7-day events from configured `.ics` feeds (`?refresh=1`, `?demo=1`) |
| `GET / POST / DELETE /api/calendar/sources` | Bearer token (if set) | List, add, or remove Google / Outlook / iCloud `.ics` feeds from the Android app |
| `GET /api/weather` | None | Current weather, 4-part daypart & 24h hourly forecast, sunrise/sunset, and 7-day Open-Meteo outlook (`?refresh=1`, `?demo=1`) |
| `GET / POST / DELETE /api/weather/location` | Bearer token (if set) | Read, geocode/save, or clear the Pi's weather forecast location |
| `GET /api/workout` | None | Parsed Google Sheets Today + Next Workout, 7-day strip, and Big Three totals (`?refresh=1`, `?demo=1`) |
| `GET / POST / DELETE /api/workout/config` | Bearer token (if set) | Read (redacted), save, or clear Google Sheets workout config in `workout_config.json` |
| `GET /api/local-brief` | None | NWS weather/safety alerts, US AQI, map config, highway-prioritized traffic incidents, and local news (`?refresh=1`, `?demo=1`) |
| `GET /api/traffic/tile/{flow\|incidents}/{z}/{x}/{y}.png` | None | RAM-cached server-side TomTom dark traffic flow / incident tile proxy |
| `GET / POST / DELETE /api/traffic/config` | Bearer token (if set) | Read (redacted), save zoom (`9`–`14`) / TomTom API key, or clear `traffic_config.json` |
| `GET /api/printers` | None | Live Bambu Lab LAN telemetry (temps, job progress, AMS filaments; `?demo=1`) |
| `GET /api/printers/<id>/snapshot.jpg` | None | Cached on-demand X1C RTSPS JPEG camera snapshot |
| `GET / POST / DELETE /api/printers/config` | Bearer token (if set) | List (redacted), register, or remove Bambu LAN printers in `bambu_printers.json` |
| `GET /api/homelab` | None | Ubuntu server stats, Docker containers, LAN/WAN ping history, and Pi-hole v6 metrics (`?refresh=1`, `?demo=1`) |
| `GET / POST /api/homelab/config` | Bearer token (if set) | Read (redacted) or save Homelab & Pi-hole config in `homelab_config.json` |
| `GET /api/events` | None | Server-Sent Events (SSE) stream pushing physical GPIO / API button presses to the dashboard |
| `GET /api/buttons` | None | Live GPIO listener status (`gpioActive`, `backend`, pin map, SSE subscriber count) |
| `POST /api/buttons/<1-5>` | Bearer token (if set) | Simulate a physical Cherry MX button press (`1`–`5`) over `/api/events` |
| `GET /healthz` | None | Lightweight server health, feature flags, GPIO state, and version (`v0.9.4`) probe |

---

## Testing

```bash
# Android unit tests
./gradlew :app:testDebugUnitTest

# Raspberry Pi server unit tests
cd raspberry-pi
python3 -m unittest discover -s . -p "test_*.py" -v
```

---

## Security & Safety Notes

- Designed for a **trusted private home LAN**. Do **not** port-forward port `8000` to the public internet (use Tailscale/WireGuard if you need remote access).
- `/api/health/latest` and `/api/health/history` are unauthenticated so the non-touch kiosk dashboard loads automatically; keep untrusted/guest devices on a separate Wi-Fi network or restrict port `8000` with `ufw`.
- Set `HEALTHBRIDGE_TOKEN` if you want write protection on `POST /api/health`.
- **Not a medical device:** data synced from Samsung Health → Health Connect may be delayed or stale. Do not rely on this dashboard for medical decisions or alerts.
