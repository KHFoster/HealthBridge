#!/usr/bin/env python3
"""Physical Cherry MX GPIO button listener & Server-Sent Events (SSE) broker for Raspberry Pi.

Matches the verified HealthBridge switch wiring diagram (`docs/images/switch-wiring-diagram.png`):
- Button 1: GPIO17 (Physical Pin 11, CF Burgundy) -> Screen On/Off
- Button 2: GPIO27 (Physical Pin 13, Gold)        -> Clock Face
- Button 3: GPIO22 (Physical Pin 15, Gold)        -> Health <-> Workout
- Button 4: GPIO23 (Physical Pin 16, Gold)        -> Calendar <-> Traffic & Alerts
- Button 5: GPIO24 (Physical Pin 18, Gold)        -> 3D Printers <-> Home Server
- Common GND: Physical Pin 14 (active-LOW switches using Pi's internal pull-up resistors)

Uses Raspberry Pi OS's built-in `gpiozero` library (with `RPi.GPIO` fallback) and gracefully
becomes a safe no-op on non-Pi hosts (Windows/macOS/CI) or before switches are wired.
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Any

# BCM GPIO pin numbers mapped to logical Cherry MX button numbers 1..5.
DEFAULT_BUTTON_PINS: dict[int, int] = {
    1: 17,  # Physical Pin 11
    2: 27,  # Physical Pin 13
    3: 22,  # Physical Pin 15
    4: 23,  # Physical Pin 16
    5: 24,  # Physical Pin 18
}

DEFAULT_DEBOUNCE_SEC = float(os.environ.get("HEALTHBRIDGE_GPIO_DEBOUNCE_SEC", "0.18"))
DEFAULT_GPIO_ENABLED = os.environ.get("HEALTHBRIDGE_GPIO_ENABLED", "1").strip().lower() not in (
    "0",
    "false",
    "no",
    "off",
)


def _utc_now_iso() -> str:
    """Return the current UTC timestamp formatted as an ISO-8601 string ending in 'Z'."""
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class ButtonEventBroker:
    """Thread-safe pub/sub broker fanning debounced button presses out to SSE dashboard clients."""

    def __init__(self, debounce_seconds: float = DEFAULT_DEBOUNCE_SEC) -> None:
        """Initialize the broker with per-button software debounce and empty subscriber set."""
        self.debounce_seconds = max(0.0, float(debounce_seconds))
        self._lock = threading.Lock()
        self._subscribers: set[queue.Queue[dict[str, Any] | None]] = set()
        self._last_press_mono: dict[int, float] = {}
        self._press_count: int = 0
        self._last_event: dict[str, Any] | None = None
        self._closed: bool = False

    def subscribe(self) -> queue.Queue[dict[str, Any] | None]:
        """Register a new SSE client queue; receives event dicts or `None` on server shutdown."""
        q: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=32)
        with self._lock:
            if self._closed:
                q.put_nowait(None)
                return q
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any] | None]) -> None:
        """Remove a disconnected SSE client queue."""
        with self._lock:
            self._subscribers.discard(q)

    def subscriber_count(self) -> int:
        """Return the number of currently connected SSE dashboard clients."""
        with self._lock:
            return len(self._subscribers)

    def emit(
        self,
        button: int,
        source: str = "gpio",
        bypass_debounce: bool = False,
        now_mono: float | None = None,
    ) -> dict[str, Any] | None:
        """Broadcast a button press (1..5) to all connected SSE clients, enforcing per-button debounce."""
        if not isinstance(button, int) or button < 1 or button > 5:
            raise ValueError("Button must be an integer between 1 and 5")

        ts_mono = time.monotonic() if now_mono is None else float(now_mono)
        with self._lock:
            if self._closed:
                return None
            if not bypass_debounce and self.debounce_seconds > 0:
                prev = self._last_press_mono.get(button)
                if prev is not None and (ts_mono - prev) < self.debounce_seconds:
                    return None
            self._last_press_mono[button] = ts_mono
            self._press_count += 1
            event = {
                "type": "button",
                "button": button,
                "source": source,
                "timestamp": _utc_now_iso(),
            }
            self._last_event = event
            targets = list(self._subscribers)

        for q in targets:
            try:
                q.put_nowait(event)
            except queue.Full:
                # Drop oldest unread event so a stalled client never blocks GPIO or leaks RAM.
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except (queue.Empty, queue.Full):
                    pass
        return event

    def stats(self) -> dict[str, Any]:
        """Return subscriber count, total press count, last event, and debounce setting."""
        with self._lock:
            return {
                "subscribers": len(self._subscribers),
                "pressCount": self._press_count,
                "lastEvent": self._last_event,
                "debounceMs": int(round(self.debounce_seconds * 1000)),
            }

    def close(self) -> None:
        """Signal all connected SSE handlers to terminate cleanly on server shutdown."""
        with self._lock:
            self._closed = True
            targets = list(self._subscribers)
            self._subscribers.clear()
        for q in targets:
            try:
                q.put_nowait(None)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(None)
                except (queue.Empty, queue.Full):
                    pass


class GpioButtonListener:
    """Listens to the 5 Cherry MX GPIO pins (active-LOW, internal pull-up) and emits via `ButtonEventBroker`."""

    def __init__(
        self,
        broker: ButtonEventBroker,
        button_pins: dict[int, int] | None = None,
        enabled: bool = DEFAULT_GPIO_ENABLED,
    ) -> None:
        """Configure the BCM pin map and bind GPIO callbacks when enabled on a Raspberry Pi."""
        self.broker = broker
        self.button_pins: dict[int, int] = dict(button_pins or DEFAULT_BUTTON_PINS)
        self.enabled = bool(enabled)
        self.active: bool = False
        self.backend: str = "disabled"
        self.error: str | None = None
        self._gpiozero_buttons: list[Any] = []
        self._rpi_gpio: Any = None
        self._lock = threading.Lock()

        if self.enabled:
            self._start()

    def _on_hardware_press(self, button_num: int) -> None:
        """Forward a physical falling-edge press through the debounced broker and log it."""
        event = self.broker.emit(button_num, source="gpio", bypass_debounce=False)
        if event is not None:
            sys.stdout.write(
                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] GPIO button {button_num} "
                f"(GPIO{self.button_pins.get(button_num)}) pressed\n"
            )
            sys.stdout.flush()

    def _start(self) -> None:
        """Bind active-LOW internal pull-up pins using `gpiozero`, falling back to `RPi.GPIO`."""
        # 1. Preferred on Raspberry Pi OS Bookworm / Trixie / Bullseye: built-in `gpiozero`.
        try:
            from gpiozero import Button  # type: ignore[import-not-found]

            created: list[Any] = []
            try:
                for btn_num, bcm_pin in sorted(self.button_pins.items()):
                    # Short hardware bounce filter + broker 180ms software debounce for clean MX actuation.
                    hw_btn = Button(bcm_pin, pull_up=True, bounce_time=0.05)
                    hw_btn.when_pressed = lambda n=btn_num: self._on_hardware_press(n)
                    created.append(hw_btn)
            except Exception:
                for b in created:
                    try:
                        b.close()
                    except Exception:
                        pass
                raise

            self._gpiozero_buttons = created
            self.active = True
            self.backend = "gpiozero"
            self.error = None
            return
        except ImportError:
            pass
        except Exception as exc:
            # e.g. Running on a non-Pi Linux/Windows host with gpiozero installed but no GPIO chip
            self.error = f"gpiozero unavailable ({type(exc).__name__}: {exc})"

        # 2. Fallback: legacy `RPi.GPIO`.
        try:
            import RPi.GPIO as GPIO  # type: ignore[import-not-found]

            GPIO.setwarnings(False)
            GPIO.setmode(GPIO.BCM)
            bounce_ms = max(50, int(round(self.broker.debounce_seconds * 1000)))
            for btn_num, bcm_pin in sorted(self.button_pins.items()):
                GPIO.setup(bcm_pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
                GPIO.add_event_detect(
                    bcm_pin,
                    GPIO.FALLING,
                    callback=lambda _ch, n=btn_num: self._on_hardware_press(n),
                    bouncetime=bounce_ms,
                )
            self._rpi_gpio = GPIO
            self.active = True
            self.backend = "RPi.GPIO"
            self.error = None
            return
        except ImportError:
            if self.error is None:
                self.backend = "unavailable"
        except Exception as exc:
            self.backend = "unavailable"
            self.error = f"RPi.GPIO unavailable ({type(exc).__name__}: {exc})"

    def get_status(self) -> dict[str, Any]:
        """Return GPIO listener state, pin map, and SSE subscriber metrics."""
        return {
            "gpioActive": self.active,
            "backend": self.backend,
            "pins": {str(k): v for k, v in sorted(self.button_pins.items())},
            "error": self.error,
            **self.broker.stats(),
        }

    def close(self) -> None:
        """Release all GPIO handles cleanly so systemd restarts never hit 'GPIO busy'."""
        with self._lock:
            for btn in self._gpiozero_buttons:
                try:
                    btn.close()
                except Exception:
                    pass
            self._gpiozero_buttons.clear()

            if self._rpi_gpio is not None:
                for bcm_pin in self.button_pins.values():
                    try:
                        self._rpi_gpio.remove_event_detect(bcm_pin)
                    except Exception:
                        pass
                try:
                    self._rpi_gpio.cleanup(list(self.button_pins.values()))
                except Exception:
                    pass
                self._rpi_gpio = None

            self.active = False
