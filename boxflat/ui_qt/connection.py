# Copyright (c) 2026, Boxflat Qt/KDE contributors
# Based on Boxflat by Tomasz Pakuła (GPL-3.0-only)
"""Qt-side connection manager wrapper that eliminates false-positive disconnects.

Upstream ``MozaConnectionManager`` runs two independent background loops against
the same 115200-baud serial port:

1. ``_polling_thread()`` bursts ~190 read requests every 2 seconds.
2. ``_device_polling()`` probes 24 ``subscribe_connected`` commands every 3
   seconds with a 50ms timeout per attempt, immediately emitting ``-1`` (which
   hides panels and shows "Device disconnected") on a single missed reply.

When those two loops collide on the serial port, connected devices (e.g. Base,
Wheel Old, Pedals on a Moza R3) momentarily time out and flicker between
connected and "Device disconnected".

``QtConnectionManager`` subclasses ``MozaConnectionManager`` without modifying
upstream ``boxflat/connection_manager.py`` and fixes both causes:
- Pauses ``_polling_thread()`` while ``_device_polling()`` probes connected
  commands so the serial queue is quiet during 50ms timeouts.
- Debounces transient missed probes for already-connected commands while the
  USB serial device is still attached, while still disconnecting immediately
  when the physical USB serial port disappears.
"""

from __future__ import annotations

import struct
from threading import Event
import time
from typing import Any

from boxflat.connection_manager import MozaConnectionManager


class QtConnectionManager(MozaConnectionManager):
    """MozaConnectionManager subclass with poll coordination and disconnect debounce."""

    def __init__(
        self,
        serial_data_path: str,
        dry_run: bool = False,
        disconnect_threshold: int = 5,
        probe_settle_seconds: float = 0.04,
    ) -> None:
        super().__init__(serial_data_path, dry_run)
        self._disconnect_threshold = max(1, int(disconnect_threshold))
        self._probe_settle_seconds = max(0.0, float(probe_settle_seconds))
        self._probe_idle = Event()
        self._probe_idle.set()
        self._last_connected_values: dict[str, Any] = {}
        self._connected_misses: dict[str, int] = {}
        self._initial_probe_done = False

        self._register_event("device-probe-done")
        self.subscribe("device-disconnected", self._on_serial_device_disconnected)

    def _receive_data(self, data: bytes, device_name: str) -> None:
        """Decode incoming Moza serial frame, safely dropping truncated or corrupted packets."""
        if not data or len(data) < 2:
            return
        try:
            super()._receive_data(data, device_name)
        except (IndexError, ValueError, KeyError, struct.error, TypeError):
            # Never let a malformed/partial USB serial read kill _notification_handler.
            return

    def _has_active_serial_devices(self) -> bool:
        with self._devices_lock:
            return len(self._serial_devices) > 0

    def _command_has_direct_usb_port(self, command: str) -> bool:
        """Return True if *command* targets a device with its own live USB serial port."""
        device = command.split("-", maxsplit=1)[0]
        if device == "main":
            device = "base"
        with self._devices_lock:
            return device in self._serial_devices

    def _on_serial_device_disconnected(self, device_name: str) -> None:
        if device_name == "base":
            with self._devices_lock:
                other_direct = {name for name in self._serial_devices if name != "base"}
            for key in list(self._last_connected_values):
                key_dev = key.split("-", maxsplit=1)[0]
                if key_dev not in other_direct:
                    self._last_connected_values.pop(key, None)
                    self._connected_misses.pop(key, None)
            return

        prefix = f"{device_name}-"
        for key in list(self._last_connected_values):
            if key.startswith(prefix):
                self._last_connected_values.pop(key, None)
                self._connected_misses.pop(key, None)

    def _probe_command(self, command: str, was_connected: bool) -> Any:
        attempts = 3 if was_connected else 2
        for _ in range(attempts):
            if self._shutdown.is_set():
                return None
            value = self.get_setting(command)
            if value is not None:
                return value
        return None

    def _run_device_poll_once(self) -> None:
        """Execute a single discovery + connected-subscription probe pass."""
        self.device_discovery()

        with self._connected_lock:
            lists = self._connected_subscriptions.copy()

        if not self._has_active_serial_devices():
            self._last_connected_values.clear()
            self._connected_misses.clear()
            self._initial_probe_done = False
            for subs in lists.values():
                if self._shutdown.is_set():
                    break
                subs.call(-1)
            return

        # Pause continuous background polling so 50ms probes don't queue behind 190 reads.
        self._probe_idle.clear()
        try:
            if self._refresh_cont.is_set() and self._probe_settle_seconds > 0:
                if self._shutdown.wait(self._probe_settle_seconds):
                    return

            for command, subs in lists.items():
                if self._shutdown.is_set():
                    break

                was_connected = command in self._last_connected_values
                value = self._probe_command(command, was_connected=was_connected)

                if value is not None:
                    self._last_connected_values[command] = value
                    self._connected_misses[command] = 0
                    subs.call(value)
                    continue

                if was_connected and self._has_active_serial_devices():
                    # Devices with their own live USB serial port (e.g. Base, standalone USB pedals)
                    # stay latched active until their physical USB port actually disconnects.
                    if self._command_has_direct_usb_port(command):
                        self._connected_misses[command] = 0
                        continue

                    # Detachable peripherals routed through the base (e.g. Quick Release wheel,
                    # base-attached pedals) tolerate transient misses while allowing hot-swap.
                    misses = self._connected_misses.get(command, 0) + 1
                    self._connected_misses[command] = misses
                    if misses < self._disconnect_threshold:
                        continue
                    self._last_connected_values.pop(command, None)
                    self._connected_misses.pop(command, None)

                subs.call(-1)

            if not self._shutdown.is_set() and not self._initial_probe_done and self._last_connected_values:
                self._initial_probe_done = True
                self._dispatch("device-probe-done")
        finally:
            self._probe_idle.set()

    def _device_polling(self) -> None:
        if self._shutdown.wait(1):
            self._connected_thread = None
            return

        while not self._shutdown.is_set():
            self._run_device_poll_once()
            if self._shutdown.wait(3):
                break

        self._connected_thread = None

    def _polling_thread(self) -> None:
        while self._refresh_cont.is_set() and not self._shutdown.is_set():
            if self._shutdown.wait(2):
                break

            for command in self._polling_list:
                if not self._refresh_cont.is_set() or self._shutdown.is_set():
                    break

                if command.startswith("estop-receive"):
                    continue

                if self._event_sub_count(command) == 0:
                    continue

                self._probe_idle.wait()
                self._exclusive_access.wait()
                if not self._refresh_cont.is_set() or self._shutdown.is_set():
                    break

                self._get_setting(command)
                time.sleep(0.002)

    def shutdown(self, *rest: Any) -> None:
        self._probe_idle.set()
        self._exclusive_access.set()
        super().shutdown(*rest)
