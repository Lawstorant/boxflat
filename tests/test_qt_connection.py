"""Headless tests for QtConnectionManager poll coordination and disconnect debounce."""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BOXFLAT_UI"] = "qt"

from PyQt6.QtWidgets import QApplication

from boxflat.connection_manager import MozaSerialDevice
from boxflat.ui_qt.app import MyApp
from boxflat.ui_qt.connection import QtConnectionManager


ROOT = Path(__file__).resolve().parents[1]
SERIAL_YML = str(ROOT / "data" / "serial.yml")


class _StubConnectionManager(QtConnectionManager):
    """Testable QtConnectionManager with controllable serial devices & probe responses."""

    def __init__(self, disconnect_threshold: int = 3) -> None:
        super().__init__(
            SERIAL_YML,
            dry_run=True,
            disconnect_threshold=disconnect_threshold,
            probe_settle_seconds=0.0,
        )
        self.responses: dict[str, int | None] = {}
        self.get_calls: list[str] = []

    def device_discovery(self, *args):  # noqa: ANN002, ANN201
        return

    def get_setting(self, command_name: str, exclusive=False, custom_value=1):  # noqa: ANN001, ANN201
        self.get_calls.append(command_name)
        return self.responses.get(command_name)


class QtConnectionManagerTests(unittest.TestCase):
    def test_transient_poll_misses_do_not_flicker_connected_device(self) -> None:
        cm = _StubConnectionManager(disconnect_threshold=3)
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0")}
        seen: list[int] = []
        cm.subscribe_connected("base-limit", seen.append)

        # Initial valid poll connects the device
        cm.responses["base-limit"] = 1440
        cm._run_device_poll_once()
        self.assertEqual(seen, [1440])

        # 1st and 2nd transient misses while serial port is still open are absorbed
        cm.responses["base-limit"] = None
        cm._run_device_poll_once()
        cm._run_device_poll_once()
        self.assertEqual(seen, [1440])

        # Valid reply resets miss counter
        cm.responses["base-limit"] = 1440
        cm._run_device_poll_once()
        self.assertEqual(seen, [1440, 1440])
        self.assertEqual(cm._connected_misses["base-limit"], 0)

        # Two more misses still do not disconnect
        cm.responses["base-limit"] = None
        cm._run_device_poll_once()
        cm._run_device_poll_once()
        self.assertEqual(seen, [1440, 1440])

        # 3rd consecutive miss disconnects cleanly
        cm._run_device_poll_once()
        self.assertEqual(seen, [1440, 1440, -1])

    def test_physical_usb_disconnect_emits_immediately_without_probing(self) -> None:
        cm = _StubConnectionManager(disconnect_threshold=3)
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0")}
        seen: list[int] = []
        cm.subscribe_connected("base-limit", seen.append)

        cm.responses["base-limit"] = 900
        cm._run_device_poll_once()
        self.assertEqual(seen, [900])

        # USB unplugged -> _serial_devices becomes empty -> immediate -1, zero get_setting calls
        cm.get_calls.clear()
        cm._serial_devices = {}
        cm._run_device_poll_once()
        self.assertEqual(seen, [900, -1])
        self.assertEqual(cm.get_calls, [])

    def test_never_connected_device_emits_negative_one_immediately(self) -> None:
        cm = _StubConnectionManager(disconnect_threshold=3)
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0")}
        seen: list[int] = []
        cm.subscribe_connected("dash-rpm-indicator-mode", seen.append)

        cm.responses["dash-rpm-indicator-mode"] = None
        cm._run_device_poll_once()
        self.assertEqual(seen, [-1])

    def test_device_disconnected_event_clears_cached_commands(self) -> None:
        cm = _StubConnectionManager(disconnect_threshold=3)
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0")}
        seen: list[int] = []
        cm.subscribe_connected("base-limit", seen.append)

        cm.responses["base-limit"] = 1440
        cm._run_device_poll_once()
        self.assertIn("base-limit", cm._last_connected_values)

        cm._dispatch("device-disconnected", "base")
        self.assertEqual(cm._last_connected_values, {})
        self.assertEqual(cm._connected_misses, {})

    def test_probe_pass_pauses_polling_thread_and_shutdown_unblocks(self) -> None:
        cm = _StubConnectionManager(disconnect_threshold=3)
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0")}

        probe_idle_states: list[bool] = []
        original_get = cm.get_setting

        def _recording_get(cmd: str, exclusive=False, custom_value=1):  # noqa: ANN001, ANN201
            probe_idle_states.append(cm._probe_idle.is_set())
            return original_get(cmd, exclusive, custom_value)

        cm.get_setting = _recording_get  # type: ignore[method-assign]
        cm.subscribe_connected("base-limit", lambda _v: None)
        cm.responses["base-limit"] = 900

        self.assertTrue(cm._probe_idle.is_set())
        cm._run_device_poll_once()
        self.assertEqual(probe_idle_states, [False])
        self.assertTrue(cm._probe_idle.is_set())

        # Shutdown must wake any waiter on _probe_idle
        cm._probe_idle.clear()
        unblocked = threading.Event()

        def _waiter() -> None:
            cm._probe_idle.wait(timeout=2.0)
            unblocked.set()

        t = threading.Thread(target=_waiter, daemon=True)
        t.start()
        time.sleep(0.01)
        cm.shutdown()
        t.join(timeout=1.0)
        self.assertTrue(unblocked.is_set())

    def test_app_panels_and_wheel_id_survive_transient_poll_miss(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app = MyApp(
                str(ROOT / "data"),
                tmpdir,
                dry_run=True,
                custom=False,
                autostart=False,
                enable_tray=False,
            )
            try:
                cm = app._cm
                self.assertIsInstance(cm, QtConnectionManager)
                cm.device_discovery = lambda *_a: None  # type: ignore[method-assign]
                cm._probe_settle_seconds = 0.0
                cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0")}

                responses: dict[str, int | None] = {
                    "base-limit": 1440,
                    "wheel-rpm-value1": 65,
                    "pedals-throttle-dir": 0,
                }
                cm.get_setting = lambda cmd, exclusive=False, custom_value=1: responses.get(cmd)  # type: ignore[method-assign]

                # Poll 1: Base, Wheel Old, Pedals all connect
                cm._run_device_poll_once()
                QApplication.processEvents()
                self.assertTrue(app._panels["Base"]._active)
                self.assertTrue(app._panels["Wheel Old"]._active)
                self.assertTrue(app._panels["Pedals"]._active)
                initial_wheel_id = cm.get_device_id("wheel")

                # Poll 2: Transient serial glitch drops all three responses
                responses["base-limit"] = None
                responses["wheel-rpm-value1"] = None
                responses["pedals-throttle-dir"] = None
                cm._run_device_poll_once()
                QApplication.processEvents()

                # Panels stay active, no disconnect banner, and wheel ID was NOT corrupted
                self.assertTrue(app._panels["Base"]._active)
                self.assertTrue(app._panels["Wheel Old"]._active)
                self.assertTrue(app._panels["Pedals"]._active)
                self.assertFalse(app._panels["Base"]._banner.isVisible())
                self.assertEqual(cm.get_device_id("wheel"), initial_wheel_id)

                # USB physically unplugged -> immediate clean disconnect
                cm._serial_devices = {}
                cm._run_device_poll_once()
                QApplication.processEvents()
                self.assertFalse(app._panels["Base"]._active)
                self.assertFalse(app._panels["Wheel Old"]._active)
                self.assertFalse(app._panels["Pedals"]._active)
            finally:
                app._shutdown()


if __name__ == "__main__":
    unittest.main()
