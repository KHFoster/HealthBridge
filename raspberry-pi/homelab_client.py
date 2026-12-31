"""Zero-dependency Home Server, Docker, Pi-hole v6, and LAN Uptime/Latency client.

Runs inside HealthBridge's Raspberry Pi 3 server (`server.py`) with pure Python stdlib:
- Background LAN/WAN ping prober (parallel ICMP ping with TCP fallback) maintaining a rolling
  in-memory history ring buffer for live latency (ms), uptime %, and micro spark-bars.
- Pi-hole v6 REST API client (`POST /api/auth` -> `sid`, `GET /api/stats/summary`) with
  automatic session re-authentication on 401 and in-memory 30s caching.
- Ubuntu Homelab Agent HTTP client (`GET http://<server>:8787/metrics`) for CPU, RAM, Disk,
  Temp, Uptime, and Docker container states (Homarr, etc.).
- Persists configuration locally to gitignored `homelab_config.json` without ever exposing
  Pi-hole app passwords or agent tokens in API responses.
"""

from __future__ import annotations

import copy
import json
import os
import re
import socket
import ssl
import subprocess
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

DEFAULT_PROBE_INTERVAL_SEC = 20.0
DEFAULT_PIHOLE_CACHE_SEC = 30.0
DEFAULT_AGENT_CACHE_SEC = 15.0
MAX_HISTORY_SAMPLES = 240  # ~80 minutes at 20s interval
SPARK_BAR_COUNT = 14

_PING_MS_RE = re.compile(r"time[=<]\s*([0-9]+(?:\.[0-9]+)?)\s*ms", re.IGNORECASE)


def _utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string ending in 'Z'."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def parse_ping_latency_ms(stdout: str) -> float | None:
    """Extract round-trip latency in milliseconds from Linux or Windows `ping` output."""
    match = _PING_MS_RE.search(stdout or "")
    if not match:
        return None
    try:
        return round(float(match.group(1)), 1)
    except ValueError:
        return None


def probe_host_latency(
    address: str,
    tcp_port: int | None = None,
    timeout_sec: float = 1.5,
) -> tuple[bool, float | None]:
    """Probe a LAN/WAN host via ICMP ping (falling back to TCP connect if `tcp_port` is given)."""
    is_win = os.name == "nt"
    if is_win:
        cmd = ["ping", "-n", "1", "-w", str(int(timeout_sec * 1000)), address]
    else:
        cmd = ["ping", "-c", "1", "-W", str(max(1, int(round(timeout_sec)))), address]

    try:
        start = time.perf_counter()
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout_sec + 1.5,
            check=False,
        )
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 1)
        if proc.returncode == 0:
            parsed = parse_ping_latency_ms(proc.stdout)
            return True, parsed if parsed is not None else elapsed_ms
    except (subprocess.TimeoutExpired, OSError):
        pass

    if tcp_port is not None:
        try:
            start = time.perf_counter()
            with socket.create_connection((address, tcp_port), timeout=timeout_sec):
                return True, round((time.perf_counter() - start) * 1000.0, 1)
        except OSError:
            pass

    return False, None


def parse_pihole_v6_summary(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize Pi-hole v6 `/api/stats/summary` JSON into HealthBridge's compact network strip."""
    queries = raw.get("queries") if isinstance(raw.get("queries"), dict) else {}
    clients = raw.get("clients") if isinstance(raw.get("clients"), dict) else {}
    gravity = raw.get("gravity") if isinstance(raw.get("gravity"), dict) else {}

    total_q = queries.get("total")
    blocked_q = queries.get("blocked")
    pct_blocked = queries.get("percent_blocked")
    if pct_blocked is None and isinstance(total_q, (int, float)) and total_q > 0 and isinstance(blocked_q, (int, float)):
        pct_blocked = (blocked_q / total_q) * 100.0

    active_clients = clients.get("active")
    if active_clients is None:
        active_clients = clients.get("total")

    return {
        "queriesTotal": int(total_q) if isinstance(total_q, (int, float)) else None,
        "queriesBlocked": int(blocked_q) if isinstance(blocked_q, (int, float)) else None,
        "percentBlocked": round(float(pct_blocked), 1) if isinstance(pct_blocked, (int, float)) else None,
        "activeClients": int(active_clients) if isinstance(active_clients, (int, float)) else None,
        "domainsBlocked": int(gravity["domains_being_blocked"])
        if isinstance(gravity.get("domains_being_blocked"), (int, float))
        else None,
        "blockingEnabled": raw.get("blocking", True) is not False,
    }


def build_demo_homelab() -> dict[str, Any]:
    """Generate realistic local preview data for Button 5 (Toggle 2: Home Server & Network)."""
    now_iso = _utc_now_iso()
    return {
        "configured": True,
        "demo": True,
        "lastUpdateAt": now_iso,
        "server": {
            "configured": True,
            "online": True,
            "name": "Ubuntu Home Server",
            "hostname": "homelab-ubuntu",
            "error": None,
            "host": {
                "cpuPct": 19.4,
                "memUsedGb": 11.8,
                "memTotalGb": 32.0,
                "memPct": 36.9,
                "diskUsedGb": 418.2,
                "diskTotalGb": 931.5,
                "diskPct": 44.9,
                "tempC": 46.0,
                "uptimeSec": 14 * 86400 + 6 * 3600 + 24 * 60,
                "load1m": 0.48,
            },
            "docker": {
                "error": None,
                "total": 8,
                "running": 8,
                "containers": [
                    {"id": "a1b2c3", "name": "homarr", "image": "ghcr.io/homarr-labs/homarr:latest", "state": "running", "status": "Up 14 days (healthy)", "health": "healthy"},
                    {"id": "d4e5f6", "name": "portainer", "image": "portainer/portainer-ce:lts", "state": "running", "status": "Up 14 days", "health": None},
                    {"id": "g7h8i9", "name": "jellyfin", "image": "jellyfin/jellyfin:latest", "state": "running", "status": "Up 11 days (healthy)", "health": "healthy"},
                    {"id": "j1k2l3", "name": "homeassistant", "image": "ghcr.io/home-assistant/home-assistant", "state": "running", "status": "Up 14 days", "health": None},
                    {"id": "m4n5o6", "name": "uptime-kuma", "image": "louislam/uptime-kuma:1", "state": "running", "status": "Up 14 days (healthy)", "health": "healthy"},
                    {"id": "p7q8r9", "name": "nginx-proxy-manager", "image": "jc21/nginx-proxy-manager:latest", "state": "running", "status": "Up 9 days", "health": None},
                    {"id": "s1t2u3", "name": "mosquitto", "image": "eclipse-mosquitto:2", "state": "running", "status": "Up 14 days", "health": None},
                    {"id": "v4w5x6", "name": "watchtower", "image": "containrrr/watchtower:latest", "state": "running", "status": "Up 14 days", "health": None},
                ],
            },
        },
        "pihole": {
            "configured": True,
            "online": True,
            "version": "v6.4.3",
            "error": None,
            "queriesTotal": 28419,
            "queriesBlocked": 7985,
            "percentBlocked": 28.1,
            "activeClients": 21,
            "domainsBlocked": 168420,
            "blockingEnabled": True,
        },
        "hosts": [
            {
                "name": "Gateway Router",
                "address": "192.168.1.254",
                "role": "LAN",
                "online": True,
                "latencyMs": 0.9,
                "avgLatencyMs": 1.1,
                "uptimePct": 100.0,
                "history": [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
            },
            {
                "name": "Ubuntu Server (Pi-hole)",
                "address": "192.168.1.50",
                "role": "LAN",
                "online": True,
                "latencyMs": 1.3,
                "avgLatencyMs": 1.4,
                "uptimePct": 100.0,
                "history": [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
            },
            {
                "name": "Celebrimbor (X1C)",
                "address": "192.168.1.110",
                "role": "LAN",
                "online": True,
                "latencyMs": 2.8,
                "avgLatencyMs": 3.1,
                "uptimePct": 99.6,
                "history": [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
            },
            {
                "name": "Daedalus (X1C)",
                "address": "192.168.1.229",
                "role": "LAN",
                "online": True,
                "latencyMs": 3.4,
                "avgLatencyMs": 3.6,
                "uptimePct": 100.0,
                "history": [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
            },
            {
                "name": "Cloudflare DNS (WAN)",
                "address": "1.1.1.1",
                "role": "WAN",
                "online": True,
                "latencyMs": 11.6,
                "avgLatencyMs": 12.2,
                "uptimePct": 99.9,
                "history": [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1],
            },
        ],
    }


class HomelabManager:
    """Thread-safe manager for Ubuntu agent polling, Pi-hole v6 API, and LAN host uptime/latency."""

    def __init__(
        self,
        config_file: Path | None = None,
        start_prober: bool = True,
        probe_interval_sec: float = DEFAULT_PROBE_INTERVAL_SEC,
    ) -> None:
        """Initialize the homelab telemetry manager and start the background LAN ping prober."""
        self.config_file = config_file
        self._start_prober = start_prober
        self._probe_interval_sec = max(5.0, probe_interval_sec)
        self._lock = threading.Lock()
        self._stop_event = threading.Event()

        self._config: dict[str, Any] = {}
        self._host_history: dict[str, deque[tuple[bool, float | None]]] = {}
        self._last_probe_at: str | None = None

        self._pihole_sid: str | None = None
        self._pihole_cache: dict[str, Any] | None = None
        self._pihole_cache_mono = 0.0

        self._agent_cache: dict[str, Any] | None = None
        self._agent_cache_mono = 0.0

        self._prober_thread: threading.Thread | None = None
        self.reload()

    def _load_config_from_disk(self) -> dict[str, Any]:
        """Read `homelab_config.json` from disk, returning `{}` if missing or malformed."""
        if self.config_file is None or not self.config_file.is_file():
            return {}
        try:
            raw = json.loads(self.config_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return raw if isinstance(raw, dict) else {}

    def reload(self) -> None:
        """Reload `homelab_config.json`, reset caches, and ensure background ping prober runs."""
        cfg = self._load_config_from_disk()
        with self._lock:
            self._config = cfg
            self._pihole_sid = None
            self._pihole_cache = None
            self._pihole_cache_mono = 0.0
            self._agent_cache = None
            self._agent_cache_mono = 0.0

            # Keep existing rolling history for hosts whose addresses didn't change
            hosts = cfg.get("hosts") if isinstance(cfg.get("hosts"), list) else []
            valid_addrs = {str(h.get("address") or "").strip() for h in hosts if isinstance(h, dict)}
            self._host_history = {
                addr: hist for addr, hist in self._host_history.items() if addr in valid_addrs
            }
            for addr in valid_addrs:
                if addr and addr not in self._host_history:
                    self._host_history[addr] = deque(maxlen=MAX_HISTORY_SAMPLES)

            needs_thread = self._start_prober and bool(valid_addrs) and (
                self._prober_thread is None or not self._prober_thread.is_alive()
            )
            if needs_thread:
                self._stop_event.clear()
                self._prober_thread = threading.Thread(
                    target=self._probe_loop,
                    name="homelab-lan-prober",
                    daemon=True,
                )
                self._prober_thread.start()

    def close(self) -> None:
        """Stop the background LAN ping prober cleanly on server shutdown."""
        self._stop_event.set()

    def is_configured(self) -> bool:
        """Return True when an Ubuntu agent, Pi-hole URL, or LAN host list is configured."""
        with self._lock:
            return bool(self._config.get("agentUrl") or self._config.get("piholeUrl") or self._config.get("hosts"))

    def get_config_redacted(self) -> dict[str, Any]:
        """Return saved homelab config with secrets redacted (safe for API responses)."""
        with self._lock:
            cfg = copy.deepcopy(self._config)
        return {
            "configured": self.is_configured(),
            "serverName": cfg.get("serverName") or "Ubuntu Home Server",
            "agentUrl": cfg.get("agentUrl") or "",
            "agentTokenSet": bool(cfg.get("agentToken")),
            "piholeUrl": cfg.get("piholeUrl") or "",
            "piholePasswordSet": bool(cfg.get("piholePassword")),
            "hosts": cfg.get("hosts") if isinstance(cfg.get("hosts"), list) else [],
        }

    def save_config(self, body: dict[str, Any]) -> dict[str, Any]:
        """Validate and persist homelab settings to gitignored `homelab_config.json`."""
        if self.config_file is None:
            raise ValueError("Homelab config file is not enabled")

        with self._lock:
            existing = copy.deepcopy(self._config)

        server_name = str(body.get("serverName") or existing.get("serverName") or "Ubuntu Home Server").strip()
        agent_url = str(body.get("agentUrl") if "agentUrl" in body else existing.get("agentUrl") or "").strip().rstrip("/")
        agent_token = str(body.get("agentToken") if "agentToken" in body else existing.get("agentToken") or "").strip()
        pihole_url = str(body.get("piholeUrl") if "piholeUrl" in body else existing.get("piholeUrl") or "").strip().rstrip("/")
        pihole_pw = str(body.get("piholePassword") if "piholePassword" in body else existing.get("piholePassword") or "").strip()

        raw_hosts = body.get("hosts") if "hosts" in body else existing.get("hosts") or []
        hosts_clean: list[dict[str, Any]] = []
        if isinstance(raw_hosts, list):
            for h in raw_hosts:
                if not isinstance(h, dict):
                    continue
                addr = str(h.get("address") or "").strip()
                if not addr:
                    continue
                name = str(h.get("name") or addr).strip()
                role = str(h.get("role") or ("WAN" if addr in ("1.1.1.1", "8.8.8.8", "9.9.9.9") else "LAN")).strip().upper()
                port = h.get("port")
                entry: dict[str, Any] = {"name": name, "address": addr, "role": role}
                if isinstance(port, int) and 1 <= port <= 65535:
                    entry["port"] = port
                hosts_clean.append(entry)

        new_cfg = {
            "serverName": server_name,
            "agentUrl": agent_url,
            "agentToken": agent_token,
            "piholeUrl": pihole_url,
            "piholePassword": pihole_pw,
            "hosts": hosts_clean,
        }
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(json.dumps(new_cfg, indent=2) + "\n", encoding="utf-8")
        self.reload()
        return self.get_config_redacted()

    def _probe_loop(self) -> None:
        """Background loop periodically probing all configured LAN/WAN hosts for latency and uptime."""
        while not self._stop_event.is_set():
            with self._lock:
                hosts = list(self._config.get("hosts") or [])
            if hosts:
                self._probe_hosts_once(hosts)
            self._stop_event.wait(self._probe_interval_sec)

    def _probe_hosts_once(self, hosts: list[dict[str, Any]]) -> None:
        """Probe every configured host in parallel and append `(online, ms)` to its rolling history."""
        def _run_one(h: dict[str, Any]) -> tuple[str, bool, float | None]:
            addr = str(h.get("address") or "").strip()
            port = h.get("port") if isinstance(h.get("port"), int) else None
            ok, ms = probe_host_latency(addr, tcp_port=port)
            return addr, ok, ms

        with ThreadPoolExecutor(max_workers=min(6, max(1, len(hosts)))) as pool:
            results = list(pool.map(_run_one, hosts))

        now_iso = _utc_now_iso()
        with self._lock:
            for addr, ok, ms in results:
                ring = self._host_history.setdefault(addr, deque(maxlen=MAX_HISTORY_SAMPLES))
                ring.append((ok, ms))
            self._last_probe_at = now_iso

    def _fetch_agent_metrics(self, force: bool) -> dict[str, Any]:
        """Fetch cached or fresh CPU/RAM/Disk/Temp + Docker metrics from `homelab_agent.py`."""
        with self._lock:
            agent_url = str(self._config.get("agentUrl") or "").strip()
            agent_token = str(self._config.get("agentToken") or "").strip()
            server_name = str(self._config.get("serverName") or "Ubuntu Home Server")
            cached = self._agent_cache
            age = time.monotonic() - self._agent_cache_mono

        if not agent_url:
            return {
                "configured": False,
                "online": False,
                "name": server_name,
                "hostname": None,
                "error": None,
                "host": None,
                "docker": None,
            }

        if not force and cached is not None and age < DEFAULT_AGENT_CACHE_SEC:
            return cached

        url = agent_url if agent_url.endswith("/metrics") else f"{agent_url}/metrics"
        headers = {"User-Agent": "HealthBridge-Pi/1.0"}
        if agent_token:
            headers["Authorization"] = f"Bearer {agent_token}"

        try:
            req = Request(url, headers=headers)
            with urlopen(req, timeout=4.0) as resp:
                raw = json.loads(resp.read(512 * 1024).decode("utf-8"))
            result = {
                "configured": True,
                "online": True,
                "name": server_name,
                "hostname": raw.get("hostname"),
                "error": None,
                "host": raw.get("host"),
                "docker": raw.get("docker"),
            }
        except (URLError, HTTPError, OSError, TimeoutError, json.JSONDecodeError) as exc:
            if cached is not None:
                stale = dict(cached)
                stale["online"] = False
                stale["error"] = f"Agent unreachable ({type(exc).__name__})"
                return stale
            result = {
                "configured": True,
                "online": False,
                "name": server_name,
                "hostname": None,
                "error": f"Agent unreachable ({type(exc).__name__})",
                "host": None,
                "docker": None,
            }

        with self._lock:
            self._agent_cache = result
            self._agent_cache_mono = time.monotonic()
        return result

    @staticmethod
    def _lan_ssl_context() -> ssl.SSLContext:
        """TLS context accepting Pi-hole v6's built-in self-signed LAN HTTPS certificate."""
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _pihole_authenticate(self, base_url: str, password: str) -> str | None:
        """Authenticate against Pi-hole v6 `/api/auth` and return a session ID (`X-FTL-SID`)."""
        if not password:
            return None
        auth_req = Request(
            f"{base_url}/api/auth",
            data=json.dumps({"password": password}).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "HealthBridge-Pi/1.0"},
        )
        with urlopen(auth_req, timeout=4.0, context=self._lan_ssl_context()) as resp:
            body = json.loads(resp.read(64 * 1024).decode("utf-8"))
        session = body.get("session") if isinstance(body, dict) else None
        if isinstance(session, dict) and session.get("valid") and session.get("sid"):
            return str(session["sid"])
        return None

    def _fetch_pihole_stats(self, force: bool) -> dict[str, Any]:
        """Fetch cached or fresh Pi-hole v6 summary stats with automatic `http:// -> https://` fallback."""
        with self._lock:
            base_url = str(self._config.get("piholeUrl") or "").strip().rstrip("/")
            password = str(self._config.get("piholePassword") or "").strip()
            sid = self._pihole_sid
            cached = self._pihole_cache
            age = time.monotonic() - self._pihole_cache_mono

        if not base_url:
            return {"configured": False, "online": False, "version": "v6", "error": None}

        if not force and cached is not None and age < DEFAULT_PIHOLE_CACHE_SEC:
            return cached

        ssl_ctx = self._lan_ssl_context()

        def _query_summary(target_base: str, session_id: str | None) -> dict[str, Any]:
            headers = {"User-Agent": "HealthBridge-Pi/1.0"}
            if session_id:
                headers["X-FTL-SID"] = session_id
            req = Request(f"{target_base}/api/stats/summary", headers=headers)
            with urlopen(req, timeout=4.0, context=ssl_ctx) as resp:
                return json.loads(resp.read(256 * 1024).decode("utf-8"))

        # Try configured URL first; if plain http:// is refused (common on Pi-hole v6 HTTPS-only),
        # automatically retry over https:// with the LAN self-signed TLS context.
        candidate_urls = [base_url]
        if base_url.lower().startswith("http://"):
            candidate_urls.append("https://" + base_url[7:])

        last_exc: Exception | None = None
        for target_base in candidate_urls:
            try:
                cur_sid = sid
                if not cur_sid and password:
                    cur_sid = self._pihole_authenticate(target_base, password)
                    with self._lock:
                        self._pihole_sid = cur_sid
                try:
                    raw = _query_summary(target_base, cur_sid)
                except HTTPError as exc:
                    if exc.code == 401 and password:
                        cur_sid = self._pihole_authenticate(target_base, password)
                        with self._lock:
                            self._pihole_sid = cur_sid
                        raw = _query_summary(target_base, cur_sid)
                    else:
                        raise

                parsed = parse_pihole_v6_summary(raw)
                result = {"configured": True, "online": True, "version": "v6", "error": None, **parsed}
                with self._lock:
                    self._pihole_cache = result
                    self._pihole_cache_mono = time.monotonic()
                return result
            except (URLError, HTTPError, OSError, TimeoutError, json.JSONDecodeError) as exc:
                last_exc = exc
                continue

        if cached is not None:
            stale = dict(cached)
            stale["online"] = False
            stale["error"] = f"Pi-hole refresh failed ({type(last_exc).__name__})"
            return stale
        result = {
            "configured": True,
            "online": False,
            "version": "v6",
            "error": f"Pi-hole unreachable ({type(last_exc).__name__})",
        }
        with self._lock:
            self._pihole_cache = result
            self._pihole_cache_mono = time.monotonic()
        return result

    def _build_hosts_snapshot(self) -> list[dict[str, Any]]:
        """Compile per-host online state, average latency, uptime %, and sparkline samples."""
        with self._lock:
            hosts_cfg = list(self._config.get("hosts") or [])
            histories = {addr: list(ring) for addr, ring in self._host_history.items()}

        out: list[dict[str, Any]] = []
        for h in hosts_cfg:
            addr = str(h.get("address") or "").strip()
            samples = histories.get(addr, [])
            if samples:
                last_ok, last_ms = samples[-1]
                ok_count = sum(1 for ok, _ in samples if ok)
                uptime_pct = round((ok_count / len(samples)) * 100.0, 1)
                valid_ms = [ms for ok, ms in samples if ok and ms is not None]
                avg_ms = round(sum(valid_ms) / len(valid_ms), 1) if valid_ms else None
                spark = [1 if ok else 0 for ok, _ in samples[-SPARK_BAR_COUNT:]]
            else:
                last_ok, last_ms, avg_ms, uptime_pct, spark = None, None, None, None, []

            out.append(
                {
                    "name": str(h.get("name") or addr),
                    "address": addr,
                    "role": str(h.get("role") or "LAN"),
                    "online": last_ok,
                    "latencyMs": last_ms,
                    "avgLatencyMs": avg_ms,
                    "uptimePct": uptime_pct,
                    "history": spark,
                }
            )
        return out

    def get_homelab_data(self, force_refresh: bool = False) -> dict[str, Any]:
        """Return combined Server/Docker, Pi-hole v6, and LAN Host Uptime/Latency snapshot."""
        if not self.is_configured():
            return {
                "configured": False,
                "demo": False,
                "lastUpdateAt": None,
                "server": {"configured": False, "online": False},
                "pihole": {"configured": False, "online": False},
                "hosts": [],
            }

        if force_refresh:
            with self._lock:
                hosts = list(self._config.get("hosts") or [])
            if hosts and self._start_prober:
                self._probe_hosts_once(hosts)

        server_data = self._fetch_agent_metrics(force=force_refresh)
        pihole_data = self._fetch_pihole_stats(force=force_refresh)
        hosts_data = self._build_hosts_snapshot()

        return {
            "configured": True,
            "demo": False,
            "lastUpdateAt": self._last_probe_at or _utc_now_iso(),
            "server": server_data,
            "pihole": pihole_data,
            "hosts": hosts_data,
        }
