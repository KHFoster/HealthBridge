#!/usr/bin/env python3
"""Lightweight read-only metrics & Docker status agent for an Ubuntu home server.

Zero external dependencies (pure Python 3 stdlib, ~10 MB RAM):
- Listens on 0.0.0.0:8787 (configurable via HOMELAB_AGENT_HOST / HOMELAB_AGENT_PORT)
- Optional Bearer auth via HOMELAB_AGENT_TOKEN
- Serves GET /metrics with Ubuntu CPU %, RAM, Disk, CPU Temp, Uptime, Load Avg, and `docker ps -a`
"""

from __future__ import annotations

import hmac
import json
import os
import shutil
import socket
import subprocess
import time
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HOST = os.environ.get("HOMELAB_AGENT_HOST", "0.0.0.0")
PORT = int(os.environ.get("HOMELAB_AGENT_PORT", "8787"))
TOKEN = os.environ.get("HOMELAB_AGENT_TOKEN", "").strip()
DISK_PATH = os.environ.get("HOMELAB_AGENT_DISK_PATH", "/")


def _read_cpu_percent() -> float | None:
    """Sample /proc/stat over 150ms to compute aggregate CPU utilization percentage."""
    stat_file = Path("/proc/stat")
    if not stat_file.is_file():
        return None

    def _sample() -> tuple[int, int]:
        line = stat_file.read_text(encoding="utf-8").splitlines()[0]
        parts = [int(x) for x in line.split()[1:]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        return idle, sum(parts)

    try:
        idle1, total1 = _sample()
        time.sleep(0.15)
        idle2, total2 = _sample()
        delta_total = total2 - total1
        if delta_total <= 0:
            return 0.0
        busy = delta_total - (idle2 - idle1)
        return round(max(0.0, min(100.0, (busy / delta_total) * 100.0)), 1)
    except (OSError, ValueError, IndexError):
        return None


def _read_memory_gb() -> tuple[float | None, float | None, float | None]:
    """Read MemTotal and MemAvailable from /proc/meminfo and return (usedGb, totalGb, pct)."""
    mem_file = Path("/proc/meminfo")
    if not mem_file.is_file():
        return None, None, None
    try:
        info: dict[str, int] = {}
        for line in mem_file.read_text(encoding="utf-8").splitlines():
            if ":" not in line:
                continue
            key, rest = line.split(":", 1)
            toks = rest.strip().split()
            if toks and toks[0].isdigit():
                info[key] = int(toks[0])
        total_kb = info.get("MemTotal")
        avail_kb = info.get("MemAvailable", info.get("MemFree"))
        if not total_kb or avail_kb is None:
            return None, None, None
        used_kb = max(0, total_kb - avail_kb)
        gb = 1024.0 * 1024.0
        return (
            round(used_kb / gb, 1),
            round(total_kb / gb, 1),
            round((used_kb / total_kb) * 100.0, 1),
        )
    except (OSError, ValueError):
        return None, None, None


def _read_disk_usage(path: str = DISK_PATH) -> tuple[float | None, float | None, float | None]:
    """Return (usedGb, totalGb, pct) for the configured filesystem mount."""
    try:
        usage = shutil.disk_usage(path)
        gb = 1024.0**3
        pct = round((usage.used / usage.total) * 100.0, 1) if usage.total > 0 else 0.0
        return round(usage.used / gb, 1), round(usage.total / gb, 1), pct
    except OSError:
        return None, None, None


def _read_cpu_temp_c() -> float | None:
    """Read the warmest plausible CPU package temperature from Linux thermal/hwmon sysfs."""
    candidates: list[float] = []
    thermal_root = Path("/sys/class/thermal")
    if thermal_root.is_dir():
        for zone in sorted(thermal_root.glob("thermal_zone*")):
            try:
                ztype = (zone / "type").read_text(encoding="utf-8").strip().lower()
                raw = int((zone / "temp").read_text(encoding="utf-8").strip())
                c = raw / 1000.0 if raw > 200 else float(raw)
                if 5.0 <= c <= 115.0:
                    if any(k in ztype for k in ("x86_pkg", "cpu", "core", "k10temp", "tctl")):
                        return round(c, 1)
                    candidates.append(c)
            except (OSError, ValueError):
                continue
    return round(candidates[0], 1) if candidates else None


def _read_uptime_and_load() -> tuple[int | None, float | None]:
    """Read Linux uptime seconds and 1-minute load average."""
    uptime_sec: int | None = None
    load_1m: float | None = None
    try:
        raw = Path("/proc/uptime").read_text(encoding="utf-8").split()[0]
        uptime_sec = int(float(raw))
    except (OSError, ValueError, IndexError):
        pass
    try:
        load_1m = round(os.getloadavg()[0], 2)
    except (OSError, AttributeError):
        pass
    return uptime_sec, load_1m


def _read_docker_containers() -> tuple[list[dict[str, Any]], str | None]:
    """Query `docker ps -a --format {{json .}}` for container names, images, and health/state."""
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return [], "docker CLI not found"
    try:
        proc = subprocess.run(
            [docker_bin, "ps", "-a", "--format", "{{json .}}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=5,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return [], f"docker query failed: {exc}"

    if proc.returncode != 0:
        err = (proc.stderr or "").strip() or f"docker exited {proc.returncode}"
        return [], err

    containers: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        state = str(row.get("State") or "").strip().lower()
        status_text = str(row.get("Status") or "").strip()
        health = "healthy" if "(healthy)" in status_text.lower() else (
            "unhealthy" if "(unhealthy)" in status_text.lower() else None
        )
        containers.append(
            {
                "id": str(row.get("ID") or "")[:12],
                "name": str(row.get("Names") or "").lstrip("/"),
                "image": str(row.get("Image") or ""),
                "state": state or "unknown",
                "status": status_text,
                "health": health,
            }
        )

    # Sort running containers first, then alphabetically by name
    containers.sort(key=lambda c: (0 if c["state"] == "running" else 1, c["name"].lower()))
    return containers, None


def collect_metrics() -> dict[str, Any]:
    """Collect a single read-only snapshot of Ubuntu host stats and Docker containers."""
    mem_used, mem_total, mem_pct = _read_memory_gb()
    disk_used, disk_total, disk_pct = _read_disk_usage()
    uptime_sec, load_1m = _read_uptime_and_load()
    containers, docker_err = _read_docker_containers()

    return {
        "hostname": socket.gethostname(),
        "collectedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "host": {
            "cpuPct": _read_cpu_percent(),
            "memUsedGb": mem_used,
            "memTotalGb": mem_total,
            "memPct": mem_pct,
            "diskUsedGb": disk_used,
            "diskTotalGb": disk_total,
            "diskPct": disk_pct,
            "tempC": _read_cpu_temp_c(),
            "uptimeSec": uptime_sec,
            "load1m": load_1m,
        },
        "docker": {
            "error": docker_err,
            "total": len(containers),
            "running": sum(1 for c in containers if c["state"] == "running"),
            "containers": containers,
        },
    }


class AgentHandler(BaseHTTPRequestHandler):
    """HTTP request handler serving `/healthz` and optional-auth `/metrics` JSON snapshots."""

    def log_message(self, fmt: str, *args: Any) -> None:
        """Suppress per-request access logs to keep systemd journald quiet."""
        return

    def _authorized(self) -> bool:
        """Verify optional Bearer token via constant-time comparison when HOMELAB_AGENT_TOKEN is set."""
        if not TOKEN:
            return True
        auth = self.headers.get("Authorization", "")
        return auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), TOKEN)

    def _send_json(self, code: HTTPStatus, payload: dict[str, Any]) -> None:
        """Serialize `payload` as UTF-8 JSON with `Cache-Control: no-store`."""
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        """Route `GET /healthz` and `GET /metrics` requests."""
        if self.path.rstrip("/") == "/healthz":
            self._send_json(HTTPStatus.OK, {"status": "ok"})
            return
        if self.path.rstrip("/") != "/metrics":
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Use GET /metrics"})
            return
        if not self._authorized():
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid Bearer token"})
            return
        self._send_json(HTTPStatus.OK, collect_metrics())


def main() -> None:
    """Start the Ubuntu homelab metrics HTTP server until interrupted."""
    server = ThreadingHTTPServer((HOST, PORT), AgentHandler)
    print(f"HealthBridge Ubuntu Homelab Agent listening on http://{HOST}:{PORT}/metrics")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
