# HealthBridge

A local-first bridge that reads **Samsung Health** data from an Android phone via **Health Connect** and pushes it to a self-hosted **Raspberry Pi 3** webserver for display on a **JRP7002 7" non-touch HDMI screen (1024×600)**.

```text
Samsung Health ──► Health Connect ──► HealthBridge (Android 17)
                                           │
                                 HTTP POST JSON (LAN)
                                           ▼
                      Raspberry Pi 3 (server.py + SQLite)
                                           │
                                           ▼
                       JRP7002 7" Display (1024×600 Kiosk)
```

---

## Previews & Enclosure Design

Palette: **PLA Matte Charcoal (`11101`)** housing with **CF Burgundy Red (`PLA-CF 14200`)** and **Iridium Gold Metallic (`PLA Metal 13400`)** accents matched across the Android app, Raspberry Pi dashboard, and 5-key desk enclosure.

### Android App (Jetpack Compose)
| Light Mode | Dark Mode |
| :---: | :---: |
| <img src="docs/images/android-bridge-light.png" alt="HealthBridge Android Dashboard Light Mode" width="280" /> | <img src="docs/images/android-bridge-dark.png" alt="HealthBridge Android Dashboard Dark Mode" width="280" /> |

### Raspberry Pi 3 Dashboard — JRP7002 (`1024×600`)
**Health Dashboard (Button 3 — CF Burgundy & Iridium Gold):**

![HealthBridge JRP7002 Health Dashboard](docs/images/dashboard-jrp7002-burgundy-gold.png)

| Clock Face (Button 2) | Calendar — Today & Week (Button 4) |
| :---: | :---: |
| <img src="docs/images/dashboard-jrp7002-clock.png" alt="HealthBridge Clock Face View" width="420" /> | <img src="docs/images/dashboard-jrp7002-calendar.png" alt="HealthBridge Calendar View" width="420" /> |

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
| Switch | Assigned Function | Signal | Physical Pin | Common Return |
| :--- | :--- | :--- | :---: | :--- |
| **SW1** | Screen On / Off | `GPIO17` | **11** | `GND` (**Pin 14**) |
| **SW2** | Clock Face | `GPIO27` | **13** | `GND` (**Pin 14**) |
| **SW3** | Health Dashboard | `GPIO22` | **15** | `GND` (**Pin 14**) |
| **SW4** | Calendar (Today + Week) | `GPIO23` | **16** | `GND` (**Pin 14**) |
| **SW5** | 3D Printers (Bambu X1C LAN) | `GPIO24` | **18** | `GND` (**Pin 14**) |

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
- **Sync engine:** manual **Sync Now** button, periodic **WorkManager** background sync with a Doze-resilient `AlarmManager` watchdog (`setAndAllowWhileIdle`), automatic **Wi-Fi Reconnect** catch-up, reboot schedule recovery, and a 25-entry **Sync Log** on the Bridge tab.
- **Material 3 UI:** three-tab Compose app (**Bridge** dashboard + Sync Log, **Calendars** manager for Google/Outlook/iCloud `.ics` feeds, and **Settings** including Weather Forecast Location and app version `v0.9.0`).

### Raspberry Pi 3 Webserver & Dashboard (`raspberry-pi/`)
- **Zero-dependency Python 3 server** (`http.server` + `sqlite3` + custom `.ics` parser in `calendar_ics.py` + Open-Meteo client in `weather_client.py` + stdlib TLS MQTT Bambu client in `bambu_client.py`, ~20 MB RAM — no `pip` installs required).
- **SQLite storage** in WAL mode, auto-pruned to the latest 200 sync snapshots to protect microSD cards.
- **Offline-friendly `1024×600` multi-view dashboard** (`v0.9.0`) tailored for the non-touch **JRP7002** display (keys `1`–`5` mirror the 5 Cherry MX switches):
  - **Button 1:** Screen On / Off blackout overlay
  - **Button 2:** Full-screen minimalist **Clock Face** with live current weather pill
  - **Button 3:** Zero-scroll **Health Dashboard** (imperial `mi` / `lbs`) with live clock, 3×2 KPI cards, inline SVG Heart Rate Trend & Steps by Hour charts, sleep stages bar with Sleep/Wake times, and **Accumulated Steps (YTD)** progress toward a configurable yearly goal
  - **Button 4:** **Calendar & Forecast View** combining Today's auto-scrolling schedule (with live `NOW` highlight, minimalist sunrise/sunset times, 4-part daypart forecast strip, and per-event hourly weather badges) and a 7-day week overview with daily forecasts
  - **Button 5:** **3D Printers (Bambu Lab X1C LAN)** dual-printer status showing live nozzle/bed/chamber & AMS/AMS 2 Pro temps/humidity, current/last print progress & layers, AMS filament colors & RFID remaining `%`, and on-demand static RTSPS camera snapshots
  - Auto-refreshes health every 30s, calendars every 5m, weather every 15m, and printers every 5s while active (`R` forces refresh; `D` toggles Demo Mode)
- Optional Bearer token auth via `HEALTHBRIDGE_TOKEN`.
- Ready-to-use `systemd` unit (`healthbridge.service`) for auto-start on boot.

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
| `GET /api/printers` | None | Live Bambu Lab LAN telemetry (temps, job progress, AMS filaments; `?demo=1`) |
| `GET /api/printers/<id>/snapshot.jpg` | None | Cached on-demand X1C RTSPS JPEG camera snapshot |
| `GET / POST / DELETE /api/printers/config` | Bearer token (if set) | List (redacted), register, or remove Bambu LAN printers in `bambu_printers.json` |
| `GET /healthz` | None | Lightweight server health & version (`v0.9.0`) probe |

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
