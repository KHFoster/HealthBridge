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
- **Sync engine:** manual **Sync Now** button plus optional periodic **WorkManager** background sync (15m–6h interval, 1d–14d lookback window, Wi-Fi-only toggle, exponential backoff).
- **Material 3 UI:** two-tab Compose app (**Bridge** dashboard + **Settings**) with DataStore persistence, live Health Connect preview, optional Bearer token, and endpoint connection testing.

### Raspberry Pi 3 Webserver & Dashboard (`raspberry-pi/`)
- **Zero-dependency Python 3 server** (`http.server` + `sqlite3`, ~15 MB RAM — no `pip` installs or ARM wheel compiling required).
- **SQLite storage** in WAL mode, auto-pruned to the latest 200 sync snapshots to protect microSD cards.
- **Offline-friendly `1024×600` dashboard** tailored for the non-touch **JRP7002** display:
  - Zero-scroll layout with live clock and Live/Stale status indicator
  - Balanced 3×2 KPI cards (Steps, Heart Rate, Calories, Sleep, Workouts, Body Composition)
  - Inline SVG **Heart Rate Trend** line chart and **Steps by Hour** bar chart (splits cross-hour intervals proportionally and deduplicates overlapping sources)
  - Sleep stages breakdown bar and recent workouts table (capped to 3 rows)
  - Auto-refreshes every 30 seconds (`R` key fallback if a keyboard is attached)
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
| `GET /` | None | `1024×600` non-touch web dashboard |
| `POST /api/health` | Bearer token (if set) | Ingest JSON payload (`schemaVersion: 1`) from Android app |
| `GET /api/health` | Bearer token (if set) | Connectivity check + latest snapshot (used by app's **Test** button) |
| `GET /api/health/latest` | None | Latest stored payload for the dashboard |
| `GET /api/health/history?limit=24` | None | Recent summary snapshots |
| `GET /healthz` | None | Lightweight server health probe |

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
