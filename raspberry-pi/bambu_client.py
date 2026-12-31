"""Zero-dependency Bambu Lab LAN telemetry (MQTT over TLS) & RTSPS camera snapshot client.

Designed for Raspberry Pi 3 alongside HealthBridge's HTTP server:
- Uses pure Python stdlib (`socket`, `ssl`, `struct`, `json`) for read-only MQTT 3.1.1 over TLS
  on port 8883 (`bblp` + Access Code) — no pip installs or external brokers required.
- Deep-merges Bambu's incremental `print` telemetry deltas in RAM (zero SD card churn).
- Captures single on-demand JPEG snapshots over RTSPS (`port 322`) via `ffmpeg` when requested
  by the dashboard (cached per printer so Pi 3 CPU stays near idle).
- Persists printer credentials locally to gitignored `bambu_printers.json` and never exposes
  access codes in API responses.
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import socket
import ssl
import struct
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MQTT_PORT = 8883
RTSPS_PORT = 322
DEFAULT_SNAPSHOT_CACHE_SEC = 8.0
DEFAULT_SNAPSHOT_TIMEOUT_SEC = 8.0

# Mapping from Bambu's discrete AMS humidity index (1=wettest .. 5=driest) to rough display RH%
# used only when `humidity_raw` is unavailable.
_HUMIDITY_INDEX_TO_PCT = {1: 65, 2: 50, 3: 35, 4: 22, 5: 12}


def _utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string ending in 'Z'."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _slugify_id(raw: str) -> str:
    """Convert a printer display name into a URL-safe lowercase slug identifier."""
    slug = re.sub(r"[^a-z0-9]+", "-", raw.strip().lower()).strip("-")
    return slug[:32] or "printer"


def _parse_float(value: Any) -> float | None:
    """Safely coerce a Bambu telemetry field to `float`, returning `None` if blank or invalid."""
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_int(value: Any) -> int | None:
    """Safely coerce a numeric telemetry field to the nearest `int`, or `None` if missing."""
    val = _parse_float(value)
    return int(round(val)) if val is not None else None


def _clean_task_name(subtask: Any, gcode_file: Any) -> str:
    """Return a clean human-readable job name from Bambu `subtask_name` or `gcode_file`."""
    raw = str(subtask or "").strip()
    if not raw:
        raw = str(gcode_file or "").strip()
    if not raw:
        return ""
    # Strip internal SD card paths if only gcode_file was populated
    raw = raw.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    for suffix in (".gcode.3mf", ".gcode", ".3mf"):
        if raw.lower().endswith(suffix):
            raw = raw[: -len(suffix)]
            break
    return raw.strip()


def _normalize_tray_color(raw_color: Any) -> str | None:
    """Convert Bambu 8-char RGBA hex (`RRGGBBAA`) or 6-char RGB hex into `#RRGGBB`."""
    text = str(raw_color or "").strip().lstrip("#")
    if len(text) >= 6 and all(c in "0123456789abcdefABCDEF" for c in text[:6]):
        return f"#{text[:6].upper()}"
    return None


def _encode_mqtt_remaining_length(length: int) -> bytes:
    """Encode an MQTT 3.1.1 variable-byte remaining length field."""
    out = bytearray()
    while True:
        encoded = length % 128
        length //= 128
        if length > 0:
            encoded |= 0x80
        out.append(encoded)
        if length == 0:
            break
    return bytes(out)


def _mqtt_str(text: str) -> bytes:
    """Encode a UTF-8 string with a 2-byte big-endian length prefix per MQTT 3.1.1."""
    data = text.encode("utf-8")
    return struct.pack("!H", len(data)) + data


def build_mqtt_connect_packet(client_id: str, username: str, password: str, keepalive: int = 60) -> bytes:
    """Construct a valid MQTT 3.1.1 CONNECT packet with username + password auth."""
    variable_header = _mqtt_str("MQTT") + bytes([0x04, 0xC2]) + struct.pack("!H", keepalive)
    payload = _mqtt_str(client_id) + _mqtt_str(username) + _mqtt_str(password)
    body = variable_header + payload
    return bytes([0x10]) + _encode_mqtt_remaining_length(len(body)) + body


def build_mqtt_subscribe_packet(packet_id: int, topic: str) -> bytes:
    """Construct a valid MQTT 3.1.1 SUBSCRIBE (QoS 0) packet."""
    body = struct.pack("!H", packet_id) + _mqtt_str(topic) + bytes([0x00])
    return bytes([0x82]) + _encode_mqtt_remaining_length(len(body)) + body


def build_mqtt_publish_packet(topic: str, payload: bytes) -> bytes:
    """Construct a QoS-0 MQTT 3.1.1 PUBLISH packet."""
    body = _mqtt_str(topic) + payload
    return bytes([0x30]) + _encode_mqtt_remaining_length(len(body)) + body


def _recv_exact(sock: ssl.SSLSocket, size: int) -> bytes:
    """Read exactly `size` bytes from a blocking socket or raise EOFError on close."""
    buf = bytearray()
    while len(buf) < size:
        chunk = sock.recv(size - len(buf))
        if not chunk:
            raise EOFError("MQTT socket closed by printer")
        buf.extend(chunk)
    return bytes(buf)


def _read_mqtt_packet(sock: ssl.SSLSocket) -> tuple[int, bytes]:
    """Read one full MQTT packet and return `(header_byte, body_bytes)`."""
    first = _recv_exact(sock, 1)[0]
    multiplier = 1
    remaining = 0
    for _ in range(4):
        digit = _recv_exact(sock, 1)[0]
        remaining += (digit & 0x7F) * multiplier
        if (digit & 0x80) == 0:
            break
        multiplier *= 128
    body = _recv_exact(sock, remaining) if remaining > 0 else b""
    return first, body


def merge_bambu_delta(state: dict[str, Any], message: dict[str, Any]) -> None:
    """Deep-merge an incoming Bambu MQTT `report` JSON dict into `state` in place."""
    print_data = message.get("print")
    if not isinstance(print_data, dict):
        return

    for key, val in print_data.items():
        if key == "ams" and isinstance(val, dict):
            existing_ams = state.setdefault("ams", {})
            for ams_key, ams_val in val.items():
                if ams_key == "ams" and isinstance(ams_val, list):
                    existing_units = existing_ams.setdefault("ams", [])
                    by_id = {str(u.get("id", idx)): u for idx, u in enumerate(existing_units)}
                    for idx, unit in enumerate(ams_val):
                        if not isinstance(unit, dict):
                            continue
                        uid = str(unit.get("id", idx))
                        prev = by_id.get(uid, {"id": uid, "tray": []})
                        for u_key, u_val in unit.items():
                            if u_key == "tray" and isinstance(u_val, list):
                                prev_trays = {
                                    str(t.get("id", ti)): t
                                    for ti, t in enumerate(prev.get("tray") or [])
                                    if isinstance(t, dict)
                                }
                                for ti, tray in enumerate(u_val):
                                    if isinstance(tray, dict):
                                        tid = str(tray.get("id", ti))
                                        merged_tray = dict(prev_trays.get(tid, {}))
                                        merged_tray.update(tray)
                                        prev_trays[tid] = merged_tray
                                prev["tray"] = [
                                    prev_trays[k]
                                    for k in sorted(prev_trays.keys(), key=lambda x: int(x) if x.isdigit() else 99)
                                ]
                            else:
                                prev[u_key] = u_val
                        by_id[uid] = prev
                    existing_ams["ams"] = [
                        by_id[k]
                        for k in sorted(by_id.keys(), key=lambda x: int(x) if x.isdigit() else 99)
                    ]
                else:
                    existing_ams[ams_key] = ams_val
        elif key == "vt_tray" and isinstance(val, dict):
            existing_vt = state.setdefault("vt_tray", {})
            existing_vt.update(val)
        else:
            state[key] = val

    # Preserve last non-empty task name so it stays displayed after a job finishes or goes idle.
    cleaned = _clean_task_name(state.get("subtask_name"), state.get("gcode_file"))
    if cleaned:
        state["_last_task_name"] = cleaned


def _normalize_state(raw_gcode_state: Any, connected: bool) -> str:
    """Map Bambu MQTT `gcode_state` strings to canonical dashboard states (`PRINTING`, `IDLE`, etc.)."""
    if not connected:
        return "OFFLINE"
    raw = str(raw_gcode_state or "").strip().upper()
    if raw in ("RUNNING", "PRINTING"):
        return "PRINTING"
    if raw == "PAUSE":
        return "PAUSED"
    if raw == "PREPARE":
        return "PREPARING"
    if raw == "FINISH":
        return "FINISHED"
    if raw == "FAILED":
        return "FAILED"
    return "IDLE"


def normalize_bambu_state(
    printer_cfg: dict[str, Any],
    raw_state: dict[str, Any],
    *,
    connected: bool,
    last_update_at: str | None,
    error: str | None,
    camera_available: bool,
) -> dict[str, Any]:
    """Convert merged raw Bambu MQTT state into the compact JSON payload consumed by the UI."""
    status = _normalize_state(raw_state.get("gcode_state"), connected)
    is_active_job = status in ("PRINTING", "PAUSED", "PREPARING")

    task_name = _clean_task_name(raw_state.get("subtask_name"), raw_state.get("gcode_file"))
    if not task_name:
        task_name = str(raw_state.get("_last_task_name") or "")

    progress = _parse_int(raw_state.get("mc_percent"))
    if status == "FINISHED" and progress is None:
        progress = 100
    remaining = _parse_int(raw_state.get("mc_remaining_time"))
    layer_num = _parse_int(raw_state.get("layer_num"))
    total_layers = _parse_int(raw_state.get("total_layer_num"))

    temps = {
        "nozzle": _parse_int(raw_state.get("nozzle_temper")),
        "nozzleTarget": _parse_int(raw_state.get("nozzle_target_temper")),
        "bed": _parse_int(raw_state.get("bed_temper")),
        "bedTarget": _parse_int(raw_state.get("bed_target_temper")),
        "chamber": _parse_int(raw_state.get("chamber_temper")),
    }

    # Parse primary AMS unit (4 slots A1..A4) + active slot indicator
    ams_root = raw_state.get("ams") if isinstance(raw_state.get("ams"), dict) else {}
    ams_units = ams_root.get("ams") if isinstance(ams_root.get("ams"), list) else []
    primary_unit = ams_units[0] if ams_units and isinstance(ams_units[0], dict) else {}
    raw_trays = primary_unit.get("tray") if isinstance(primary_unit.get("tray"), list) else []

    tray_now_raw = str(ams_root.get("tray_now") if ams_root.get("tray_now") is not None else "").strip()
    active_slot_label: str | None = None
    if tray_now_raw.isdigit():
        tn = int(tray_now_raw)
        if 0 <= tn <= 3:
            active_slot_label = f"A{tn + 1}"
        elif tn == 254:
            active_slot_label = "EXT"

    trays_by_idx: dict[int, dict[str, Any]] = {}
    for idx, t in enumerate(raw_trays):
        if not isinstance(t, dict):
            continue
        tid = _parse_int(t.get("id"))
        slot_idx = tid if tid is not None and 0 <= tid <= 3 else idx
        if 0 <= slot_idx <= 3:
            trays_by_idx[slot_idx] = t

    trays_out: list[dict[str, Any]] = []
    for slot_idx in range(4):
        slot_label = f"A{slot_idx + 1}"
        t = trays_by_idx.get(slot_idx) or {}
        ftype = str(t.get("tray_type") or "").strip()
        sub_brand = str(t.get("tray_sub_brands") or "").strip()
        color_hex = _normalize_tray_color(t.get("tray_color"))
        remain_raw = _parse_int(t.get("remain"))
        remain_pct = remain_raw if remain_raw is not None and 0 <= remain_raw <= 100 else None
        is_empty = not ftype and color_hex is None
        trays_out.append(
            {
                "slot": slot_label,
                "loaded": active_slot_label == slot_label,
                "empty": is_empty,
                "type": ftype or ("Empty" if is_empty else "Filament"),
                "subBrand": sub_brand,
                "colorHex": color_hex or "#4B4340",
                "remainPct": remain_pct,
            }
        )

    ams_temp = _parse_int(primary_unit.get("temp"))
    ams_hum_raw = _parse_int(primary_unit.get("humidity_raw"))
    ams_hum_idx = _parse_int(primary_unit.get("humidity"))
    ams_hum_pct = (
        ams_hum_raw
        if ams_hum_raw is not None and 0 <= ams_hum_raw <= 100
        else _HUMIDITY_INDEX_TO_PCT.get(ams_hum_idx) if ams_hum_idx is not None else None
    )

    vt_raw = raw_state.get("vt_tray") if isinstance(raw_state.get("vt_tray"), dict) else {}
    ext_type = str(vt_raw.get("tray_type") or "").strip()
    external_spool = (
        {
            "type": ext_type,
            "colorHex": _normalize_tray_color(vt_raw.get("tray_color")) or "#8C827D",
            "loaded": active_slot_label == "EXT",
        }
        if ext_type
        else None
    )

    printer_id = printer_cfg["id"]
    return {
        "id": printer_id,
        "name": printer_cfg["name"],
        "model": printer_cfg.get("model", "X1C"),
        "amsModel": printer_cfg.get("amsModel", "AMS"),
        "ip": printer_cfg["ip"],
        "connected": connected,
        "state": status,
        "taskLabel": "CURRENT TASK" if is_active_job else "LAST TASK",
        "taskName": task_name or ("No active print" if is_active_job else "No recent print"),
        "progressPct": progress,
        "remainingMin": remaining if is_active_job else 0,
        "layerNum": layer_num,
        "totalLayers": total_layers,
        "temps": temps,
        "ams": {
            "present": bool(ams_units) or bool(printer_cfg.get("amsModel")),
            "tempC": ams_temp,
            "humidityPct": ams_hum_pct,
            "humidityLevel": ams_hum_idx,
            "activeTray": active_slot_label,
            "trays": trays_out,
            "externalSpool": external_spool,
        },
        "cameraAvailable": camera_available,
        "snapshotUrl": f"/api/printers/{printer_id}/snapshot.jpg" if camera_available else None,
        "lastUpdateAt": last_update_at,
        "error": error,
    }


def build_demo_printers() -> dict[str, Any]:
    """Generate realistic demo telemetry for Celebrimbor (X1C + AMS 2 Pro) and Daedalus (X1C + AMS)."""
    now_iso = _utc_now_iso()
    return {
        "configured": True,
        "demo": True,
        "lastUpdateAt": now_iso,
        "printers": [
            {
                "id": "celebrimbor",
                "name": "Celebrimbor",
                "model": "X1C",
                "amsModel": "AMS 2 Pro",
                "ip": "192.168.1.141",
                "connected": True,
                "state": "PRINTING",
                "taskLabel": "CURRENT TASK",
                "taskName": "HealthBridge_Enclosure_v4",
                "progressPct": 62,
                "remainingMin": 72,
                "layerNum": 154,
                "totalLayers": 248,
                "temps": {
                    "nozzle": 220,
                    "nozzleTarget": 220,
                    "bed": 60,
                    "bedTarget": 60,
                    "chamber": 39,
                },
                "ams": {
                    "present": True,
                    "tempC": 45,
                    "humidityPct": 16,
                    "humidityLevel": 5,
                    "activeTray": "A2",
                    "trays": [
                        {
                            "slot": "A1",
                            "loaded": False,
                            "empty": False,
                            "type": "PLA Matte",
                            "subBrand": "Charcoal",
                            "colorHex": "#2A2A2D",
                            "remainPct": 74,
                        },
                        {
                            "slot": "A2",
                            "loaded": True,
                            "empty": False,
                            "type": "PLA-CF",
                            "subBrand": "Burgundy Red",
                            "colorHex": "#8C2232",
                            "remainPct": 58,
                        },
                        {
                            "slot": "A3",
                            "loaded": False,
                            "empty": False,
                            "type": "PLA Metal",
                            "subBrand": "Iridium Gold",
                            "colorHex": "#C8B097",
                            "remainPct": 86,
                        },
                        {
                            "slot": "A4",
                            "loaded": False,
                            "empty": False,
                            "type": "PETG-HF",
                            "subBrand": "White",
                            "colorHex": "#E6E1D8",
                            "remainPct": 41,
                        },
                    ],
                    "externalSpool": None,
                },
                "cameraAvailable": False,
                "snapshotUrl": None,
                "lastUpdateAt": now_iso,
                "error": None,
            },
            {
                "id": "daedalus",
                "name": "Daedalus",
                "model": "X1C",
                "amsModel": "AMS",
                "ip": "192.168.1.142",
                "connected": True,
                "state": "FINISHED",
                "taskLabel": "LAST TASK",
                "taskName": "MX_Keycaps_5x_Profile",
                "progressPct": 100,
                "remainingMin": 0,
                "layerNum": 88,
                "totalLayers": 88,
                "temps": {
                    "nozzle": 34,
                    "nozzleTarget": 0,
                    "bed": 28,
                    "bedTarget": 0,
                    "chamber": 27,
                },
                "ams": {
                    "present": True,
                    "tempC": 24,
                    "humidityPct": 22,
                    "humidityLevel": 4,
                    "activeTray": "A1",
                    "trays": [
                        {
                            "slot": "A1",
                            "loaded": True,
                            "empty": False,
                            "type": "PLA Metal",
                            "subBrand": "Iridium Gold",
                            "colorHex": "#C8B097",
                            "remainPct": 63,
                        },
                        {
                            "slot": "A2",
                            "loaded": False,
                            "empty": False,
                            "type": "PLA Basic",
                            "subBrand": "Black",
                            "colorHex": "#1F1E1E",
                            "remainPct": 90,
                        },
                        {
                            "slot": "A3",
                            "loaded": False,
                            "empty": False,
                            "type": "PETG",
                            "subBrand": "Slate Gray",
                            "colorHex": "#6B7278",
                            "remainPct": 32,
                        },
                        {
                            "slot": "A4",
                            "loaded": False,
                            "empty": True,
                            "type": "Empty",
                            "subBrand": "",
                            "colorHex": "#4B4340",
                            "remainPct": None,
                        },
                    ],
                    "externalSpool": None,
                },
                "cameraAvailable": False,
                "snapshotUrl": None,
                "lastUpdateAt": now_iso,
                "error": None,
            },
        ],
    }


class _BambuPrinterWorker:
    """Background TLS MQTT subscriber + on-demand RTSPS JPEG snapshot grabber for one X1C."""

    def __init__(
        self,
        config: dict[str, Any],
        snapshot_cache_sec: float = DEFAULT_SNAPSHOT_CACHE_SEC,
        start_thread: bool = True,
    ) -> None:
        """Initialize state and optionally start the TLS MQTT listener thread for one printer."""
        self.config = dict(config)
        self.snapshot_cache_sec = snapshot_cache_sec
        self._lock = threading.Lock()
        self._snap_lock = threading.Lock()
        self._stop_event = threading.Event()

        self._raw_state: dict[str, Any] = {}
        self._connected = False
        self._last_update_at: str | None = None
        self._error: str | None = None

        self._snap_bytes: bytes | None = None
        self._snap_at_mono = 0.0
        self._ffmpeg_path = shutil.which("ffmpeg")

        self._thread: threading.Thread | None = None
        if start_thread:
            self._thread = threading.Thread(
                target=self._run_loop,
                name=f"bambu-mqtt-{self.config['id']}",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        """Signal the background MQTT worker loop to disconnect and exit."""
        self._stop_event.set()

    def get_normalized_state(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of normalized printer temps, job progress, and AMS data."""
        with self._lock:
            state_copy = copy.deepcopy(self._raw_state)
            connected = self._connected
            last_update_at = self._last_update_at
            error = self._error
        return normalize_bambu_state(
            self.config,
            state_copy,
            connected=connected,
            last_update_at=last_update_at,
            error=error,
            camera_available=bool(self._ffmpeg_path),
        )

    def get_snapshot_jpeg(self) -> tuple[bytes | None, str | None]:
        """Grab (or return cached) single RTSPS JPEG frame for this X1C via ffmpeg."""
        if not self._ffmpeg_path:
            return None, "ffmpeg is not installed on this host"

        with self._snap_lock:
            now_mono = time.monotonic()
            if self._snap_bytes and (now_mono - self._snap_at_mono) < self.snapshot_cache_sec:
                return self._snap_bytes, None

            rtsp_url = (
                f"rtsps://bblp:{self.config['accessCode']}@"
                f"{self.config['ip']}:{RTSPS_PORT}/streaming/live/1"
            )
            cmd = [
                self._ffmpeg_path,
                "-hide_banner",
                "-loglevel",
                "error",
                "-rtsp_transport",
                "tcp",
                "-i",
                rtsp_url,
                "-frames:v",
                "1",
                "-vf",
                "scale=480:-1",
                "-q:v",
                "6",
                "-f",
                "image2pipe",
                "-vcodec",
                "mjpeg",
                "pipe:1",
            ]
            try:
                proc = subprocess.run(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    timeout=DEFAULT_SNAPSHOT_TIMEOUT_SEC,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                if self._snap_bytes:
                    return self._snap_bytes, None
                return None, "Camera snapshot timed out (check X1C LAN Liveview)"
            except OSError as exc:
                return None, f"Could not run ffmpeg: {exc}"

            if proc.returncode == 0 and proc.stdout.startswith(b"\xff\xd8"):
                self._snap_bytes = proc.stdout
                self._snap_at_mono = time.monotonic()
                return self._snap_bytes, None

            if self._snap_bytes:
                return self._snap_bytes, None
            return None, "Camera unavailable (enable LAN Liveview on X1C)"

    def _run_loop(self) -> None:
        """Maintain a persistent TLS MQTT connection with exponential reconnect backoff."""
        backoff = 3.0
        while not self._stop_event.is_set():
            sock: ssl.SSLSocket | None = None
            try:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE

                raw_sock = socket.create_connection((self.config["ip"], MQTT_PORT), timeout=10.0)
                sock = ctx.wrap_socket(raw_sock, server_hostname=self.config["ip"])
                sock.settimeout(10.0)

                client_id = f"healthbridge-{self.config['id']}-{int(time.time()) % 10000}"
                sock.sendall(
                    build_mqtt_connect_packet(client_id, "bblp", self.config["accessCode"], keepalive=60)
                )

                hdr, body = _read_mqtt_packet(sock)
                if (hdr >> 4) != 2 or len(body) < 2 or body[1] != 0:
                    rc = body[1] if len(body) >= 2 else -1
                    raise ConnectionError(f"MQTT auth rejected (code {rc}; check Access Code)")

                serial = self.config["serial"]
                sock.sendall(build_mqtt_subscribe_packet(1, f"device/{serial}/report"))
                # Ask for an initial full report; ignored safely if firmware restricts write topics.
                pushall = json.dumps(
                    {"pushing": {"sequence_id": "0", "command": "pushall"}}
                ).encode("utf-8")
                sock.sendall(build_mqtt_publish_packet(f"device/{serial}/request", pushall))

                with self._lock:
                    self._connected = True
                    self._error = None
                backoff = 3.0
                last_ping = time.monotonic()
                sock.settimeout(5.0)

                while not self._stop_event.is_set():
                    try:
                        pkt_hdr, pkt_body = _read_mqtt_packet(sock)
                    except socket.timeout:
                        if time.monotonic() - last_ping >= 25.0:
                            sock.sendall(b"\xc0\x00")  # MQTT PINGREQ
                            last_ping = time.monotonic()
                        continue

                    pkt_type = pkt_hdr >> 4
                    if pkt_type == 3:  # PUBLISH
                        self._handle_publish(sock, pkt_hdr, pkt_body)
                    elif pkt_type == 13:  # PINGRESP
                        continue

            except Exception as exc:
                with self._lock:
                    self._connected = False
                    self._error = str(exc) or type(exc).__name__
            finally:
                if sock is not None:
                    try:
                        sock.close()
                    except OSError:
                        pass

            self._stop_event.wait(backoff)
            backoff = min(30.0, backoff * 1.6)

    def _handle_publish(self, sock: ssl.SSLSocket, pkt_hdr: int, body: bytes) -> None:
        """Decode an incoming MQTT PUBLISH packet, send QoS-1 PUBACK if needed, and merge JSON delta."""
        if len(body) < 2:
            return
        topic_len = struct.unpack("!H", body[:2])[0]
        offset = 2 + topic_len
        if offset > len(body):
            return

        qos = (pkt_hdr >> 1) & 0x03
        if qos > 0:
            if offset + 2 > len(body):
                return
            pkt_id = struct.unpack("!H", body[offset : offset + 2])[0]
            offset += 2
            if qos == 1:
                try:
                    sock.sendall(b"\x40\x02" + struct.pack("!H", pkt_id))  # PUBACK
                except OSError:
                    pass

        payload_bytes = body[offset:]
        try:
            msg = json.loads(payload_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return

        if isinstance(msg, dict):
            with self._lock:
                merge_bambu_delta(self._raw_state, msg)
                self._connected = True
                self._last_update_at = _utc_now_iso()
                self._error = None


class BambuManager:
    """Manages configured Bambu Lab LAN printers, MQTT background workers, and config CRUD."""

    def __init__(
        self,
        config_file: Path | None = None,
        start_workers: bool = True,
    ) -> None:
        """Load `bambu_printers.json` and optionally start per-printer MQTT worker threads."""
        self.config_file = config_file
        self._start_workers = start_workers
        self._lock = threading.Lock()
        self._configs: list[dict[str, Any]] = []
        self._workers: dict[str, _BambuPrinterWorker] = {}
        self.reload()

    def _load_configs_from_disk(self) -> list[dict[str, Any]]:
        """Parse configured printers from `bambu_printers.json`, skipping incomplete entries."""
        if self.config_file is None or not self.config_file.is_file():
            return []
        try:
            raw = json.loads(self.config_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []

        items = raw.get("printers") if isinstance(raw, dict) else raw
        if not isinstance(items, list):
            return []

        parsed: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for idx, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or f"Printer {idx}").strip()
            ip = str(item.get("ip") or "").strip()
            serial = str(item.get("serial") or "").strip()
            access_code = str(item.get("accessCode") or item.get("access_code") or "").strip()
            if not (ip and serial and access_code):
                continue
            pid = _slugify_id(str(item.get("id") or name))
            while pid in seen_ids:
                pid = f"{pid}-{idx}"
            seen_ids.add(pid)
            parsed.append(
                {
                    "id": pid,
                    "name": name,
                    "model": str(item.get("model") or "X1C").strip() or "X1C",
                    "amsModel": str(item.get("amsModel") or item.get("ams_model") or "AMS").strip(),
                    "ip": ip,
                    "serial": serial,
                    "accessCode": access_code,
                }
            )
        return parsed

    def reload(self) -> None:
        """Reload `bambu_printers.json` and restart background MQTT workers cleanly."""
        new_configs = self._load_configs_from_disk()
        with self._lock:
            for worker in self._workers.values():
                worker.stop()
            self._workers = {}
            self._configs = new_configs
            for cfg in new_configs:
                self._workers[cfg["id"]] = _BambuPrinterWorker(
                    cfg, start_thread=self._start_workers
                )

    def close(self) -> None:
        """Stop all background MQTT worker threads cleanly on server shutdown."""
        with self._lock:
            for worker in self._workers.values():
                worker.stop()
            self._workers = {}

    def is_configured(self) -> bool:
        """Return True when at least one Bambu printer is configured."""
        with self._lock:
            return len(self._configs) > 0

    def list_configs_redacted(self) -> list[dict[str, Any]]:
        """Return configured printers with secrets redacted (safe for API / Android Settings)."""
        with self._lock:
            return [
                {
                    "id": c["id"],
                    "name": c["name"],
                    "model": c["model"],
                    "amsModel": c["amsModel"],
                    "ip": c["ip"],
                    "serialPreview": (c["serial"][:4] + "…" + c["serial"][-4:])
                    if len(c["serial"]) > 8
                    else c["serial"],
                }
                for c in self._configs
            ]

    def upsert_printer(
        self,
        *,
        name: str,
        ip: str,
        serial: str,
        access_code: str,
        model: str = "X1C",
        ams_model: str = "AMS",
    ) -> list[dict[str, Any]]:
        """Add or update a printer in `bambu_printers.json` and start its MQTT worker."""
        if self.config_file is None:
            raise ValueError("Printer config file is not enabled")
        clean_name = name.strip()
        clean_ip = ip.strip()
        clean_serial = serial.strip()
        clean_code = access_code.strip()
        if not (clean_name and clean_ip and clean_serial and clean_code):
            raise ValueError("name, ip, serial, and accessCode are required")

        pid = _slugify_id(clean_name)
        entry = {
            "id": pid,
            "name": clean_name,
            "model": model.strip() or "X1C",
            "amsModel": ams_model.strip() or "AMS",
            "ip": clean_ip,
            "serial": clean_serial,
            "accessCode": clean_code,
        }

        with self._lock:
            updated = [c for c in self._configs if c["id"] != pid and c["serial"] != clean_serial]
            updated.append(entry)
            self.config_file.parent.mkdir(parents=True, exist_ok=True)
            self.config_file.write_text(
                json.dumps({"printers": updated}, indent=2) + "\n",
                encoding="utf-8",
            )
        self.reload()
        return self.list_configs_redacted()

    def remove_printer(self, printer_id: str) -> tuple[bool, list[dict[str, Any]]]:
        """Remove a configured printer by ID from `bambu_printers.json`."""
        if self.config_file is None:
            return False, self.list_configs_redacted()
        with self._lock:
            before = len(self._configs)
            remaining = [c for c in self._configs if c["id"] != printer_id]
            if len(remaining) == before:
                return False, self.list_configs_redacted()
            self.config_file.write_text(
                json.dumps({"printers": remaining}, indent=2) + "\n",
                encoding="utf-8",
            )
        self.reload()
        return True, self.list_configs_redacted()

    def get_printers_data(self) -> dict[str, Any]:
        """Return normalized live status for all configured Bambu printers."""
        with self._lock:
            workers = list(self._workers.values())
        if not workers:
            return {
                "configured": False,
                "demo": False,
                "lastUpdateAt": None,
                "printers": [],
            }
        printers = [w.get_normalized_state() for w in workers]
        updates = [p["lastUpdateAt"] for p in printers if p.get("lastUpdateAt")]
        return {
            "configured": True,
            "demo": False,
            "lastUpdateAt": max(updates) if updates else None,
            "printers": printers,
        }

    def get_snapshot_jpeg(self, printer_id: str) -> tuple[bytes | None, str | None]:
        """Return a cached or freshly grabbed JPEG snapshot for `printer_id`."""
        with self._lock:
            worker = self._workers.get(printer_id)
        if worker is None:
            return None, "Printer not found"
        return worker.get_snapshot_jpeg()
