# HealthBridge — Raspberry Pi 3 Server & Dashboard

Zero-dependency Python 3 server (`http.server` + `sqlite3`) and offline-friendly HTML/SVG dashboard designed to run lightly on a **Raspberry Pi 3** (~15 MB RAM, no `pip install` or ARM wheel compiling required).

## Files

- `server.py` — Receives `POST /api/health` JSON payloads from the Android app, stores them in SQLite (WAL mode, auto-pruned to the latest 200 syncs), and serves the dashboard.
- `static/index.html` — Responsive dark-mode dashboard with inline SVG charts (no external CDN needed).
- `healthbridge.service` — `systemd` unit to start the server automatically on boot.

## Quick Setup on Raspberry Pi 3

1. **Copy this folder to your Pi** (adjust `pi` and hostname/IP if needed):
   ```bash
   scp -r raspberry-pi pi@raspberrypi.local:/home/pi/healthbridge
   ```

2. **Run it directly to test**:
   ```bash
   ssh pi@raspberrypi.local
   cd /home/pi/healthbridge
   python3 server.py
   ```
   Open `http://raspberrypi.local:8000/` in a browser.

3. **Optional: require a Bearer token** (recommended even on a home LAN):
   ```bash
   export HEALTHBRIDGE_TOKEN="your-random-secret"
   python3 server.py
   ```
   Enter the same token in the **HealthBridge Android app → Settings → Bearer Token**.

## Run Automatically on Boot (`systemd`)

1. If your Pi username is not `pi`, update `User=`, `WorkingDirectory=`, `ExecStart=`, and `HEALTHBRIDGE_DB=` in `healthbridge.service`.
2. Uncomment and set `HEALTHBRIDGE_TOKEN=` if you want authentication enabled.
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

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `HEALTHBRIDGE_HOST` | `0.0.0.0` | Interface to bind |
| `HEALTHBRIDGE_PORT` | `8000` | HTTP port |
| `HEALTHBRIDGE_DB` | `./healthbridge.db` | SQLite database file |
| `HEALTHBRIDGE_TOKEN` | *(empty)* | Optional Bearer token for `/api/health` |
| `HEALTHBRIDGE_MAX_SYNCS` | `200` | Max sync snapshots retained |
| `HEALTHBRIDGE_MAX_BODY_BYTES` | `10485760` (10 MB) | Max accepted request size |

## API Endpoints

- `GET /` — Web dashboard
- `POST /api/health` — Ingest JSON payload from HealthBridge Android app
- `GET /api/health` — Connectivity check + latest snapshot (used by app's **Test** button; checks Bearer token if configured)
- `GET /api/health/latest` — Latest stored sync payload for the dashboard
- `GET /api/health/history?limit=24` — Recent summary snapshots for charts
- `GET /healthz` — Lightweight health probe (always unauthenticated)

## JRP7002 7" Non-Touch Display Kiosk Mode (1024×600)

The dashboard is formatted as a zero-scroll **1024×600** passive display with a live clock, 3×2 KPI cards, heart rate & step charts, sleep stages, and the 3 latest workouts (auto-refreshing every 30s).

Launch Chromium in kiosk mode on the Pi 3 (hides mouse cursor and browser chrome):
```bash
chromium-browser --kiosk --window-size=1024,600 --window-position=0,0 --noerrdialogs --disable-infobars --disable-session-crashed-bubble http://localhost:8000/
```
Optional: install `unclutter` (`sudo apt install unclutter`) to hide the idle mouse cursor on the non-touch display.
