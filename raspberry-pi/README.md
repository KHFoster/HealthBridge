# HealthBridge — Raspberry Pi 3 Server & Dashboard

Zero-dependency Python 3 server (`ThreadingHTTPServer` + `sqlite3` WAL, `v0.9.4` in repo `v0.9.5`, ~20–30 MB RAM, no `pip install` or ARM wheel compiling required) and fixed `1024×600` multi-view kiosk dashboard designed for a **Raspberry Pi 3** and **JRP7002 7" non-touch HDMI display** with 5 physical Cherry MX switches.

---

## Files

### Server, Feature Clients & UI
| File | Purpose |
| :--- | :--- |
| `server.py` | Multi-threaded HTTP API server, SQLite WAL store (auto-pruned to 200 syncs), static file host, and SSE event stream (`APP_VERSION = "0.9.4"`). |
| `static/index.html` | Single-tab `1024×600` non-touch dark dashboard (**Matte Charcoal + CF Burgundy + Iridium Gold**) with inline SVG charts, auto-scroll, and 5-button view controller. |
| `calendar_ics.py` | RFC 5545 `.ics` parser with recurrence expansion for Google, Outlook, and iCloud calendar feeds. |
| `weather_client.py` | Open-Meteo current weather, 4-part daypart & 24h hourly forecast, sunrise/sunset, and 7-day outlook. |
| `workout_client.py` | Google Sheets calendar-grid CSV parser for Today's session, Next Workout, 7-day strip, and Big Three totals. |
| `local_brief_client.py` | NWS `api.weather.gov` alerts, Open-Meteo US AQI, RAM-cached TomTom dark Traffic Flow/Incidents proxy (with highway priority & zero-key RSS fallback), and Local News RSS. |
| `bambu_client.py` | Stdlib TLS MQTT telemetry + on-demand `ffmpeg` RTSPS JPEG camera snapshots for dual Bambu Lab X1C printers + AMS / AMS 2 Pro. |
| `homelab_client.py` | Polls the Ubuntu homelab agent, runs LAN/WAN ping latency & uptime sparklines, and fetches Pi-hole v6 HTTPS telemetry. |
| `homelab_agent.py` | Standalone zero-dependency Python 3 agent (`~10 MB` RAM, port `8787`) to run on an Ubuntu home server for CPU/RAM/Disk/Temp and `docker ps -a` status. |
| `gpio_buttons.py` | Active-LOW physical Cherry MX GPIO listener (`gpiozero` with `RPi.GPIO` fallback, 180 ms debounce) pushing button events over SSE `/api/events`. Safe no-op on non-Pi hosts. |
| `healthbridge.service` | `systemd` unit to start `server.py` automatically on boot. |
| `test_server.py` | Unit test suite covering the server API, SQLite store, feature clients, and GPIO/SSE broker. |

### Runtime Config & Data Files (Gitignored)
Never commit private LAN credentials, tokens, `.ics` URLs, or local databases. All runtime state lives locally in `raspberry-pi/`:
- `healthbridge.db` *(SQLite WAL health sync history)*
- `calendar_urls.txt` *(configured `.ics` feed URLs)*
- `weather_location.json` *(geocoded location reused by Weather and Traffic/Alerts)*
- `workout_config.json` *(Google Sheets workout CSV URL & settings)*
- `traffic_config.json` *(traffic map zoom `9`–`14` and optional TomTom API key)*
- `bambu_printers.json` *(Bambu Lab X1C LAN IP, serial, and access code)*
- `homelab_config.json` *(Ubuntu agent URL/token, ping targets, and Pi-hole v6 credentials)*

---

## Quick Setup on Raspberry Pi 3

1. **Copy this folder to your Pi** (adjust `pi` and hostname/IP if needed):
   ```bash
   scp -r raspberry-pi pi@raspberrypi.local:/home/pi/healthbridge
   ```

2. **Optional packages on the Pi:**
   - **X1C camera snapshots (Button 5):** install `ffmpeg` and enable **LAN Only Liveview** on each Bambu Lab X1C:
     ```bash
     sudo apt update && sudo apt install -y ffmpeg
     ```
   - **Physical Cherry MX buttons:** Raspberry Pi OS includes `python3-gpiozero` by default (`RPi.GPIO` is also supported as a fallback).
   - **Hide idle cursor on the non-touch JRP7002:** `sudo apt install -y unclutter`

3. **Run directly to test:**
   ```bash
   ssh pi@raspberrypi.local
   cd /home/pi/healthbridge
   python3 server.py
   ```
   Open `http://raspberrypi.local:8000/` in a browser.

4. **Optional: require a Bearer token** (recommended even on a private LAN):
   ```bash
   export HEALTHBRIDGE_TOKEN="your-random-secret"
   python3 server.py
   ```
   Enter the same token in the **HealthBridge Android app → Settings → Bearer Token**.

5. **Optional: Ubuntu Home Server Agent (`homelab_agent.py`):**
   Copy `homelab_agent.py` to your Ubuntu server and run it (defaults to `0.0.0.0:8787`, optional `HOMELAB_AGENT_TOKEN` Bearer auth), then point `homelab_config.json` (or `POST /api/homelab/config`) at `http://<ubuntu-ip>:8787/metrics`.

---

## Run Automatically on Boot (`systemd`)

1. If your Pi username is not `pi`, update `User=`, `WorkingDirectory=`, `ExecStart=`, and `HEALTHBRIDGE_DB=` in `healthbridge.service`.
2. Uncomment and set `HEALTHBRIDGE_TOKEN=` (and any other `Environment=` overrides) as needed.
3. Install and start the service:
   ```bash
   sudo cp /home/pi/healthbridge/healthbridge.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now healthbridge
   sudo systemctl status healthbridge
   ```
   View logs anytime with:
   ```bash
   journalctl -u healthbridge -f
   ```

---

## 5-Button View Map & GPIO Controls

Buttons **1–5** can be triggered by the physical Cherry MX switches (`gpio_buttons.py` → SSE `/api/events`), keyboard keys `1`–`5`, or `POST /api/buttons/<1-5>`. Repeated presses on Buttons **3**, **4**, and **5** cycle between their paired sub-views (`● ○` / `○ ●` header dots). Press `R` to force-refresh the active view or `D` to toggle Demo Mode.

| Switch | Signal | Physical Pin | Common Return | Views |
| :--- | :--- | :---: | :---: | :--- |
| **SW1** | `GPIO17` | **11** | `GND` (**Pin 14**) | Screen On / Off blackout overlay |
| **SW2** | `GPIO27` | **13** | `GND` (**Pin 14**) | Clock Face + Live Current Weather |
| **SW3** | `GPIO22` | **15** | `GND` (**Pin 14**) | Health Dashboard ⇄ Workout Plan (Google Sheets) |
| **SW4** | `GPIO23` | **16** | `GND` (**Pin 14**) | Calendar & Daypart Forecast ⇄ Traffic Map, NWS Alerts & Local News |
| **SW5** | `GPIO24` | **18** | `GND` (**Pin 14**) | 3D Printers (Bambu X1C LAN) ⇄ Home Server & Network (Docker / Pi-hole) |

All switches are wired **active-LOW** using the Pi's internal pull-up resistors (180 ms software debounce). See [`../docs/images/switch-wiring-diagram.png`](../docs/images/switch-wiring-diagram.png) and [`../docs/images/power-wiring-diagram.png`](../docs/images/power-wiring-diagram.png) for wiring schematics.

Test button switching remotely without physical switches:
```bash
curl -X POST http://raspberrypi.local:8000/api/buttons/3
```

---

## JRP7002 7" Non-Touch Display Kiosk Mode (`1024×600`)

The dashboard runs in a single Chromium tab formatted for fixed **`1024×600`** zero-scrollbar display and automatically pauses hidden-view polling and auto-scroll whenever switched away or Screen Off is active.

Launch Chromium in kiosk mode on the Pi 3 (`--password-store=basic` avoids keyring prompts; `--disable-gpu --disable-gpu-compositing` avoids Pi 3 EGL ES 3.0 errors):
```bash
chromium-browser \
  --kiosk \
  --window-size=1024,600 \
  --window-position=0,0 \
  --noerrdialogs \
  --disable-infobars \
  --disable-session-crashed-bubble \
  --password-store=basic \
  --disable-gpu \
  --disable-gpu-compositing \
  http://localhost:8000/
```

---

## Environment Variables

### Main Server (`server.py` & Feature Clients)
| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `HEALTHBRIDGE_HOST` | `0.0.0.0` | Interface to bind |
| `HEALTHBRIDGE_PORT` | `8000` | HTTP port |
| `HEALTHBRIDGE_DB` | `./healthbridge.db` | SQLite database file |
| `HEALTHBRIDGE_TOKEN` | *(empty)* | Optional Bearer token protecting write/config endpoints and `GET /api/health` |
| `HEALTHBRIDGE_MAX_SYNCS` | `200` | Max health sync snapshots retained in SQLite |
| `HEALTHBRIDGE_MAX_BODY_BYTES` | `10485760` (10 MB) | Max accepted request body size |
| `HEALTHBRIDGE_CALENDAR_FILE` | `./calendar_urls.txt` | File storing configured `.ics` feed URLs |
| `HEALTHBRIDGE_CALENDAR_ICS` | *(empty)* | Optional fallback `.ics` URL(s) via env var |
| `HEALTHBRIDGE_CALENDAR_REFRESH_SEC` | `300` | Calendar RAM cache TTL (seconds) |
| `HEALTHBRIDGE_WEATHER_FILE` | `./weather_location.json` | Saved weather forecast location JSON |
| `HEALTHBRIDGE_WEATHER_LOCATION` | *(empty)* | Optional fallback location string via env var |
| `HEALTHBRIDGE_WEATHER_REFRESH_SEC` | `900` | Weather RAM cache TTL (seconds) |
| `HEALTHBRIDGE_WORKOUT_FILE` | `./workout_config.json` | Google Sheets workout config JSON |
| `HEALTHBRIDGE_WORKOUT_CSV_URL` | *(empty)* | Optional fallback Google Sheets CSV URL via env var |
| `HEALTHBRIDGE_WORKOUT_REFRESH_SEC` | `600` | Workout plan RAM cache TTL (seconds) |
| `HEALTHBRIDGE_TRAFFIC_FILE` | `./traffic_config.json` | Traffic map zoom & TomTom key config JSON |
| `HEALTHBRIDGE_TOMTOM_KEY` | *(empty)* | Optional fallback TomTom API key via env var |
| `HEALTHBRIDGE_LOCAL_BRIEF_REFRESH_SEC` | `600` | Local brief (NWS, AQI, incidents, news) RAM cache TTL (seconds) |
| `HEALTHBRIDGE_PRINTERS_FILE` | `./bambu_printers.json` | Bambu Lab LAN printer definitions JSON |
| `HEALTHBRIDGE_HOMELAB_FILE` | `./homelab_config.json` | Homelab agent, ping, and Pi-hole v6 config JSON |
| `HEALTHBRIDGE_GPIO_ENABLED` | `1` | Enable (`1`) or disable (`0`/`false`/`off`) the physical GPIO button listener |
| `HEALTHBRIDGE_GPIO_DEBOUNCE_SEC` | `0.18` | Per-button software debounce window (seconds) |

### Ubuntu Homelab Agent (`homelab_agent.py`)
| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `HOMELAB_AGENT_HOST` | `0.0.0.0` | Interface to bind on the Ubuntu server |
| `HOMELAB_AGENT_PORT` | `8787` | HTTP port serving `GET /metrics` |
| `HOMELAB_AGENT_TOKEN` | *(empty)* | Optional Bearer token required for `GET /metrics` |
| `HOMELAB_AGENT_DISK_PATH` | `/` | Mount path reported for disk usage |

---

## API Endpoints

| Method & Path | Auth | Purpose |
| :--- | :--- | :--- |
| `GET /` | None | `1024×600` non-touch multi-view web dashboard |
| `POST /api/health` | Bearer token (if set) | Ingest JSON payload (`schemaVersion: 1`) from Android app |
| `GET /api/health` | Bearer token (if set) | Connectivity check + latest snapshot (used by app's **Test** button) |
| `GET /api/health/latest` | None | Latest stored health payload for the dashboard |
| `GET /api/health/history?limit=24` | None | Recent summary snapshots |
| `GET /api/calendar` | None | Merged Today + 7-day events from `.ics` feeds (`?refresh=1`, `?demo=1`) |
| `GET / POST / DELETE /api/calendar/sources` | Bearer token (if set) | List, add, or remove `.ics` calendar feeds |
| `GET /api/weather` | None | Current weather, daypart & 24h hourly forecast, sunrise/sunset, and 7-day outlook (`?refresh=1`, `?demo=1`) |
| `GET / POST / DELETE /api/weather/location` | Bearer token (if set) | Read, geocode/save, or clear the weather forecast location |
| `GET /api/workout` | None | Parsed Google Sheets Today + Next Workout, 7-day strip, and Big Three totals (`?refresh=1`, `?demo=1`) |
| `GET / POST / DELETE /api/workout/config` | Bearer token (if set) | Read (redacted), save, or clear Google Sheets workout config |
| `GET /api/local-brief` | None | NWS weather/safety alerts, US AQI, map config, highway-prioritized traffic incidents, and local news (`?refresh=1`, `?demo=1`) |
| `GET /api/traffic/tile/{flow\|incidents}/{z}/{x}/{y}.png` | None | RAM-cached server-side TomTom dark traffic flow / incident tile proxy |
| `GET / POST / DELETE /api/traffic/config` | Bearer token (if set) | Read (redacted), save zoom (`9`–`14`) / TomTom API key, or clear traffic config |
| `GET /api/printers` | None | Live Bambu Lab LAN telemetry (temps, print progress, AMS filaments; `?demo=1`) |
| `GET /api/printers/<id>/snapshot.jpg` | None | Cached on-demand X1C RTSPS JPEG camera snapshot |
| `GET / POST / DELETE /api/printers/config` | Bearer token (if set) | List (redacted), register, or remove Bambu LAN printers |
| `GET /api/homelab` | None | Ubuntu server stats, Docker containers, LAN/WAN ping history, and Pi-hole v6 metrics (`?refresh=1`, `?demo=1`) |
| `GET / POST /api/homelab/config` | Bearer token (if set) | Read (redacted) or save Homelab & Pi-hole config |
| `GET /api/events` | None | Server-Sent Events (SSE) stream pushing physical GPIO / API button presses to the dashboard |
| `GET /api/buttons` | None | Live GPIO listener status (`gpioActive`, `backend`, pin map, SSE subscriber count) |
| `POST /api/buttons/<1-5>` | Bearer token (if set) | Trigger or simulate a physical Cherry MX button press (`1`–`5`) over `/api/events` |
| `GET /healthz` | None | Lightweight server health, feature flags, GPIO state, and version (`v0.9.4`) probe |

---

## Testing

Run the Python unit test suite from inside `raspberry-pi/`:
```bash
# Linux / macOS / Raspberry Pi
python3 -m unittest discover -s . -p "test_*.py" -v

# Windows (from repository root)
py -m unittest discover -s raspberry-pi -p "test_*.py" -v
```
