"""Hardware-independent Virtual Moza Simulator & Fault-Injection Test Suite.

Exercises the real Moza binary serial protocol (encoding, checksum, endianness,
decoding), corrupted/truncated USB frames, hotplug/disconnect during FFB writes,
reconnection on a new /dev/ttyACM* path, unresponsive/permission-denied ports,
malformed presets, and concurrent read/write + shutdown safety — without ever
touching real Moza hardware.
"""

from __future__ import annotations

import ast
import os
from pathlib import Path
import select
import stat
import tempfile
import threading
import time
import tty
import unittest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BOXFLAT_UI"] = "qt"

from PyQt6.QtWidgets import QApplication

import boxflat.bitwise as bitwise
from boxflat.connection_manager import MozaSerialDevice
from boxflat.moza_command import MOZA_COMMAND_READ, MOZA_COMMAND_WRITE, MozaCommand
from boxflat.preset_handler import MozaPresetHandler
from boxflat.serial_handler import SerialHandler
from boxflat.subscription import SimpleEventDispatcher
from boxflat.ui_qt.app import MyApp
from boxflat.ui_qt.connection import QtConnectionManager
from boxflat.ui_qt.presets_io import import_preset_file, validate_preset_file
from boxflat.ui_qt.single_instance import SingleInstanceGuard
from boxflat.ui_qt.widgets import _safe_eval_expr


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = str(ROOT / "data")
SERIAL_YML = str(ROOT / "data" / "serial.yml")


class VirtualMozaSerialHandler(SimpleEventDispatcher):
    """In-memory mock SerialHandler speaking the real Moza binary wire protocol."""

    def __init__(self, serial_data: dict, device_name: str = "base") -> None:
        super().__init__()
        self._serial_data = serial_data
        self._commands = serial_data["commands"]
        self._ids_to_names = serial_data["ids-to-names"]
        self._message_start = int(serial_data["message-start"])
        self._magic = int(serial_data["magic-value"])
        self._device_name = device_name
        self.stopped = False
        self.connected = True
        self.unresponsive = False
        self.written_frames: list[bytes] = []

        # Virtual Moza R3 + ES Wheel + SRP-Lite firmware register state
        self.registers: dict[str, object] = {
            "base-limit": 450,
            "base-max-angle": 450,
            "base-torque": 100,
            "base-ffb-strength": 1000,
            "base-speed": 1000,
            "base-damper": 10,
            "base-friction": 10,
            "wheel-rpm-value1": 65,
            "pedals-throttle-dir": 0,
            "pedals-throttle-y1": 20.0,
        }

    def stop(self) -> None:
        self.stopped = True
        self.connected = False

    def inject_raw_frame(self, raw_body: bytes) -> None:
        """Deliver an arbitrary (possibly truncated/corrupted) frame to subscribers."""
        self._dispatch(raw_body)

    def _encode_response_body(self, device_type: str, cmd_name: str, value: object) -> bytes:
        cmd = MozaCommand()
        cmd.set_data_from_name(cmd_name, self._commands, device_type)
        dev_id = int(self._serial_data["device-ids"][device_type])
        # Firmware response toggles bit 7 on the read group and swaps nibbles of device_id
        resp_group = bitwise.toggle_bit(cmd.read_group, 7)
        resp_dev_id = bitwise.swap_nibbles(dev_id)
        cmd.set_payload(value)
        return bytes([resp_group, resp_dev_id]) + cmd.id_bytes + cmd.payload

    def write_bytes(self, message: bytes) -> None:
        if message is None or self.stopped or not self.connected:
            return
        self.written_frames.append(message)
        if self.unresponsive:
            return

        # Verify real frame framing + magic checksum before accepting!
        if len(message) < 6 or message[0] != self._message_start:
            return
        expected_cs = (self._magic + sum(message[:-1])) % 256
        if message[-1] != expected_cs:
            return

        payload_len = message[1]
        group = message[2]
        dev_id = message[3]
        body = message[4 : 4 + payload_len]
        body_list = list(body)

        # Match command across devices sharing this serial port
        for dev_type, cmds in self._commands.items():
            if int(self._serial_data["device-ids"].get(dev_type, -1)) != dev_id:
                continue
            for cmd_name, meta in cmds.items():
                id_bytes = meta["id"]
                if body_list[: len(id_bytes)] != id_bytes:
                    continue
                full_name = f"{dev_type}-{cmd_name}"
                if group == int(meta["write"]):
                    val = MozaCommand.value_from_data(
                        body[len(id_bytes) :],
                        meta["type"],
                        int(meta["bytes"]),
                    )
                    self.registers[full_name] = val
                    return
                if group == int(meta["read"]):
                    if full_name in self.registers:
                        resp = self._encode_response_body(dev_type, cmd_name, self.registers[full_name])
                        self._dispatch(resp)
                    return


class TestVirtualMozaHardware(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.serial_data = yaml.safe_load(Path(SERIAL_YML).read_text(encoding="utf-8"))

    def test_protocol_encoding_checksum_and_roundtrip_across_data_types(self) -> None:
        commands = self.serial_data["commands"]
        ids_to_names = self.serial_data["ids-to-names"]
        start = int(self.serial_data["message-start"])
        magic = int(self.serial_data["magic-value"])

        # Test int, float, and array (RGB) types from real data/serial.yml
        cases = [
            ("base", "limit", 720, "int"),
            ("pedals", "throttle-y1", 35.0, "float"),
            ("wheel", "rpm-color1", [255, 128, 0], "array"),
        ]
        for dev_type, cmd_name, value, expected_type in cases:
            cmd = MozaCommand()
            cmd.set_data_from_name(cmd_name, commands, dev_type)
            self.assertEqual(cmd.type, expected_type)
            cmd.device_id = int(self.serial_data["device-ids"][dev_type])
            cmd.set_payload(value)

            wire = cmd.prepare_message(start, MOZA_COMMAND_WRITE, magic)
            self.assertEqual(wire[0], start)
            self.assertEqual(wire[1], cmd.length)
            # Checksum matches magic + sum(frame[:-1]) mod 256
            self.assertEqual(wire[-1], (magic + sum(wire[:-1])) % 256)

            # Decode simulated firmware response back through MozaCommand.value_from_response
            resp_group = bitwise.toggle_bit(cmd.read_group, 7)
            resp_dev_id = bitwise.swap_nibbles(cmd.device_id)
            resp_body = bytes([resp_group, resp_dev_id]) + cmd.id_bytes + cmd.payload
            decoded_name, decoded_val = MozaCommand.value_from_response(
                resp_body, "base", commands, ids_to_names
            )
            self.assertEqual(decoded_name, f"{dev_type}-{cmd_name}")
            self.assertEqual(decoded_val, value)

    def test_corrupted_truncated_and_unknown_usb_frames_never_crash_receiver(self) -> None:
        cm = QtConnectionManager(SERIAL_YML, dry_run=True, probe_settle_seconds=0.0)
        received: list[int] = []
        cm.subscribe("base-limit", received.append)

        vserial = VirtualMozaSerialHandler(self.serial_data, "base")
        vserial.subscribe(cm._receive_data, "base")

        # Fault injection: empty, 1-byte truncated, truncated float (2 bytes instead of 4),
        # unknown device ID, unknown command ID, random garbage
        corrupted_frames = [
            b"",
            b"\x80",
            b"\xff\xff",
            # Truncated float for pedals-throttle-y1 (only 2 payload bytes instead of 4)
            bytes([bitwise.toggle_bit(26, 7), bitwise.swap_nibbles(25), 0x10, 0x01, 0x00]),
            b"\xaa\xbb\xcc\xdd\xee\xff",
            bytes([0x00] * 12),
        ]
        for bad in corrupted_frames:
            vserial.inject_raw_frame(bad)

        # Receiver must remain completely healthy and still decode valid frames afterwards
        valid_resp = vserial._encode_response_body("base", "limit", 720)
        vserial.inject_raw_frame(valid_resp)
        self.assertEqual(received, [720])
        cm.shutdown()

    def test_write_readback_usb_disconnect_mid_ffb_and_reconnect_on_new_tty(self) -> None:
        cm = QtConnectionManager(SERIAL_YML, dry_run=True, probe_settle_seconds=0.0)
        cm.device_discovery = lambda *_a: None  # type: ignore[method-assign]
        vserial_0 = VirtualMozaSerialHandler(self.serial_data, "base")
        vserial_0.subscribe(cm._receive_data, "base")
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0", vserial_0)}

        # 1. Write + read-back verification over real Moza wire protocol
        cm.set_setting(720, "base-limit")
        cm.set_setting(85, "base-torque")
        self.assertEqual(cm.get_setting("base-limit"), 720)
        self.assertEqual(cm.get_setting("base-torque"), 85)
        self.assertEqual(vserial_0.registers["base-limit"], 720)
        self.assertEqual(vserial_0.registers["base-torque"], 85)

        # 2. Sudden USB disconnect right in the middle of an FFB change
        vserial_0.stop()
        cm._serial_devices = {}
        cm._dispatch("device-disconnected", "base")
        cm.set_setting(60, "base-torque")  # Must not crash when port is gone
        self.assertIsNone(cm.get_setting("base-torque"))

        # 3. Reconnect on a DIFFERENT /dev/ttyACM1 path -> recovers cleanly
        vserial_1 = VirtualMozaSerialHandler(self.serial_data, "base")
        vserial_1.subscribe(cm._receive_data, "base")
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM1", vserial_1)}
        cm._dispatch("device-connected", "base")

        cm.set_setting(95, "base-torque")
        self.assertEqual(cm.get_setting("base-torque"), 95)
        cm.shutdown()

    def test_unresponsive_or_no_permission_port_stays_connecting_never_false_connected(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app = MyApp(
                DATA_PATH,
                tmpdir,
                dry_run=True,
                custom=False,
                autostart=False,
                enable_tray=False,
            )
            try:
                cm = app._cm
                cm.device_discovery = lambda *_a: None  # type: ignore[method-assign]
                cm._probe_settle_seconds = 0.0

                # Port exists in /dev/serial/by-id, but firmware never replies (e.g. missing udev perms)
                vserial = VirtualMozaSerialHandler(self.serial_data, "base")
                vserial.unresponsive = True
                vserial.subscribe(cm._receive_data, "base")
                cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0", vserial)}

                cm._run_device_poll_once()
                QApplication.processEvents()
                # Tray MUST show yellow "connecting" (never falsely green "connected"!)
                self.assertEqual(app.get_connection_state(), "connecting")
                self.assertFalse(app._panels["Base"]._active)

                # Once permissions/device respond, Base & Pedals connect immediately and
                # wheel ID cycling (21 <-> 23) recovers Wheel Old on the next poll cycle.
                vserial.unresponsive = False
                cm._run_device_poll_once()
                QApplication.processEvents()
                self.assertEqual(app.get_connection_state(), "connected")
                self.assertTrue(app._panels["Base"]._active)
                self.assertTrue(app._panels["Pedals"]._active)

                # Wheel ID cycling (23 -> 21 -> 19 -> 23) recovers Wheel Old automatically
                for _ in range(3):
                    cm._run_device_poll_once()
                    QApplication.processEvents()
                    if app._panels["Wheel Old"]._active:
                        break
                self.assertTrue(app._panels["Wheel Old"]._active)
            finally:
                app._shutdown()

    def test_malformed_and_stale_presets_are_handled_safely(self) -> None:
        cm = QtConnectionManager(SERIAL_YML, dry_run=True, probe_settle_seconds=0.0)
        vserial = VirtualMozaSerialHandler(self.serial_data, "base")
        vserial.subscribe(cm._receive_data, "base")
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0", vserial)}

        with tempfile.TemporaryDirectory() as tmpdir:
            # Preset with unknown section, unknown command, None/-1 values, AND a valid setting
            stale_preset = Path(tmpdir) / "stale.yml"
            stale_preset.write_text(
                yaml.safe_dump(
                    {
                        "BoxflatPresetVersion": "1",
                        "obsolete-section": {"foo": 1},
                        "base": {
                            "limit": 540,
                            "nonexistent-future-cmd": 42,
                            "torque": None,
                            "damper": -1,
                        },
                    }
                ),
                encoding="utf-8",
            )
            pm = MozaPresetHandler(cm)
            pm.set_path(tmpdir)
            pm.set_name("stale.yml")
            done = threading.Event()
            pm.subscribe(done.set)
            pm.load_preset(None, None)
            self.assertTrue(done.wait(timeout=3.0))
            # Valid setting applied cleanly despite stale/unknown keys
            self.assertEqual(vserial.registers["base-limit"], 540)

            # Security: YAML with path-like dot stem and invalid YAML rejected cleanly
            bad_yaml = Path(tmpdir) / "corrupt.yml"
            bad_yaml.write_text(":::[not valid yaml", encoding="utf-8")
            with self.assertRaises(ValueError):
                validate_preset_file(bad_yaml)

            dot_preset = Path(tmpdir) / "..yml"
            dot_preset.write_text(yaml.safe_dump({"base": {"limit": 450}}), encoding="utf-8")
            imported = import_preset_file(dot_preset, Path(tmpdir) / "dest")
            self.assertEqual(imported.name, "imported-preset.yml")
        cm.shutdown()

    def test_concurrent_polling_writes_and_shutdown_never_deadlock(self) -> None:
        cm = QtConnectionManager(SERIAL_YML, dry_run=True, probe_settle_seconds=0.01)
        cm.device_discovery = lambda *_a: None  # type: ignore[method-assign]
        vserial = VirtualMozaSerialHandler(self.serial_data, "base")
        vserial.subscribe(cm._receive_data, "base")
        cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/ttyACM0", vserial)}
        cm.subscribe_connected("base-limit", lambda _v: None)
        cm.subscribe("base-torque", lambda _v: None)

        cm.refresh_cont(True)
        writer_errors: list[Exception] = []

        def _writer() -> None:
            try:
                for val in (70, 80, 90, 100):
                    cm.set_setting(val, "base-torque", exclusive=True)
                    time.sleep(0.01)
            except Exception as exc:
                writer_errors.append(exc)

        t = threading.Thread(target=_writer, daemon=True)
        t.start()
        cm._run_device_poll_once()
        cm.shutdown()
        t.join(timeout=2.0)

        self.assertFalse(t.is_alive(), "Writer deadlocked during concurrent poll + shutdown")
        self.assertEqual(writer_errors, [])
        self.assertTrue(cm._probe_idle.is_set())
        self.assertTrue(cm._exclusive_access.is_set())

    def test_security_safe_eval_and_socket_permissions(self) -> None:
        # Arithmetic transform parser works without eval() for simple AND compound panel expressions
        self.assertEqual(_safe_eval_expr(900, "/2"), 450.0)
        self.assertEqual(_safe_eval_expr(10, "*10"), 100.0)
        self.assertEqual(_safe_eval_expr(1, "+1"), 2.0)
        self.assertEqual(_safe_eval_expr(5, "-1"), 4.0)
        self.assertAlmostEqual(_safe_eval_expr(1, "*(400/9)-(400/9)+100"), 100.0)
        self.assertAlmostEqual(_safe_eval_expr(100, "/(400/9) - 2.25 + 1"), 1.0)
        self.assertEqual(_safe_eval_expr(2, "*22+56"), 100.0)
        self.assertAlmostEqual(_safe_eval_expr(100, "/22 - 2.5454"), 2.0, places=3)
        self.assertEqual(_safe_eval_expr(5, "*4 + 10"), 30.0)
        self.assertEqual(_safe_eval_expr(5, "*-1 +20"), 15.0)

        # Every single real expression across all 14 panels must match exact Python arithmetic
        # AND every (expression, reverse_expression) pair on the same row must roundtrip cleanly.
        discovered_exprs: list[str] = []
        roundtrip_pairs: list[tuple[str, str]] = []
        for panel_file in sorted((ROOT / "boxflat" / "panels").glob("*.py")):
            lines = panel_file.read_text(encoding="utf-8").splitlines()
            tree = ast.parse("\n".join(lines), filename=str(panel_file))
            pending_forward: tuple[int, str] | None = None
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in {"set_expression", "set_reverse_expression"}
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)
                ):
                    expr = node.args[0].value
                    discovered_exprs.append(expr)
                    if node.func.attr == "set_expression":
                        pending_forward = (getattr(node, "lineno", 0), expr)
                    elif (
                        node.func.attr == "set_reverse_expression"
                        and pending_forward is not None
                        and abs(getattr(node, "lineno", 0) - pending_forward[0]) <= 2
                    ):
                        roundtrip_pairs.append((pending_forward[1], expr))
                        pending_forward = None
        self.assertGreaterEqual(len(discovered_exprs), 30)
        self.assertGreaterEqual(len(roundtrip_pairs), 15)

        # Reference check via explicit expected table for every unique expression found
        unique_exprs = sorted(set(discovered_exprs))
        expected_at_10: dict[str, float] = {
            "*(400/9)-(400/9)+100": 10.0 * (400 / 9) - (400 / 9) + 100,
            "*2": 20.0,
            "*10": 100.0,
            "*2.55": 25.5,
            "*22+56": 276.0,
            "*256": 2560.0,
            "*4 + 10": 50.0,
            "*85": 850.0,
            "*-1 +20": 10.0,
            "+1": 11.0,
            "-1": 9.0,
            "/(400/9) - 2.25 + 1": 10.0 / (400 / 9) - 2.25 + 1,
            "/10": 1.0,
            "/100": 0.1,
            "/2": 5.0,
            "/2.55": 10.0 / 2.55,
            "/22 - 2.5454": 10.0 / 22 - 2.5454,
            "/256": 10.0 / 256,
            "/4 - 2.5": 0.0,
            "/85": 10.0 / 85,
        }
        for expr in unique_exprs:
            self.assertIn(expr, expected_at_10, f"New panel expression {expr!r} missing from exact audit table")
            self.assertAlmostEqual(_safe_eval_expr(10, expr), expected_at_10[expr], places=6)

        for fwd, rev in roundtrip_pairs:
            mid = _safe_eval_expr(5, fwd)
            back = _safe_eval_expr(mid, rev)
            self.assertAlmostEqual(back, 5.0, places=2, msg=f"Roundtrip mismatch for ({fwd!r}, {rev!r})")

        with self.assertRaises(ValueError):
            _safe_eval_expr(1, "+ __import__('os').system('echo pwn')")
        with self.assertRaises(ValueError):
            _safe_eval_expr(1, "+ other_var")

        # Single-instance Unix socket must be owner-only (0o600)
        with tempfile.TemporaryDirectory() as tmpdir:
            sock = Path(tmpdir) / "perm.sock"
            guard = SingleInstanceGuard(sock)
            try:
                self.assertTrue(guard.acquire(lambda: None))
                mode = stat.S_IMODE(sock.stat().st_mode)
                self.assertEqual(mode, 0o600)
            finally:
                guard.release()

    def test_real_serial_handler_pty_byte_stream_fragmentation_and_truncated_timeout(self) -> None:
        """Exercise the REAL SerialHandler over a kernel PTY with fragmented/truncated wire bytes."""
        master_fd, slave_fd = os.openpty()
        cm = QtConnectionManager(SERIAL_YML, dry_run=False, probe_settle_seconds=0.0)
        handler: SerialHandler | None = None
        try:
            # Put PTY in raw mode so binary bytes (0x7E, 0x0D, etc.) pass unmodified
            tty.setraw(slave_fd)
            slave_path = os.ttyname(slave_fd)

            start = int(self.serial_data["message-start"])
            magic = int(self.serial_data["magic-value"])

            received_limit: list[int] = []
            received_torque: list[int] = []
            limit_evt = threading.Event()
            torque_evt = threading.Event()

            def _on_limit(val: int) -> None:
                received_limit.append(val)
                limit_evt.set()

            def _on_torque(val: int) -> None:
                received_torque.append(val)
                torque_evt.set()

            cm.subscribe("base-limit", _on_limit)
            cm.subscribe("base-torque", _on_torque)

            handler = SerialHandler(slave_path, start, "base")
            handler.subscribe(cm._receive_data, "base")
            cm._serial_devices = {"base": MozaSerialDevice("base", slave_path, handler)}

            # Wait briefly for forked SerialHandler process to open the PTY and flush buffers
            time.sleep(0.25)

            vhelper = VirtualMozaSerialHandler(self.serial_data, "base")

            def _wrap_wire(body: bytes) -> bytes:
                # SerialHandler expects: [start, payload_len, group, dev_id, id_bytes..., payload..., checksum]
                # where payload_len = len(id_bytes) + len(payload) = len(body) - 2
                frame_no_cs = bytes([start, len(body) - 2]) + body
                cs = (magic + sum(frame_no_cs)) % 256
                return frame_no_cs + bytes([cs])

            # 1. Garbage prefix + fragmented valid frame split into 3 separate USB chunks
            limit_wire = _wrap_wire(vhelper._encode_response_body("base", "limit", 900))
            os.write(master_fd, b"\x00\x55\xff")
            os.write(master_fd, limit_wire[:3])
            time.sleep(0.03)
            os.write(master_fd, limit_wire[3:6])
            time.sleep(0.03)
            os.write(master_fd, limit_wire[6:])
            self.assertTrue(limit_evt.wait(timeout=3.0), "Fragmented real PTY frame was not decoded")
            self.assertEqual(received_limit, [900])

            # 2. Truncated mid-frame timeout: start + payload_len=6 + only 1 byte -> Serial.read times out (0.5s)
            # and delivers truncated bytes into _receive_data; receiver MUST survive!
            os.write(master_fd, bytes([start, 6, 0x99]))
            time.sleep(0.7)

            # 3. Valid frame immediately after truncated frame must still decode cleanly
            torque_wire = _wrap_wire(vhelper._encode_response_body("base", "torque", 80))
            os.write(master_fd, torque_wire)
            self.assertTrue(torque_evt.wait(timeout=3.0), "Receiver died after truncated PTY frame")
            self.assertEqual(received_torque, [80])

            # 4. Outbound write over real SerialHandler arrives at PTY master with valid checksum
            cm.set_setting(75, "base-torque")
            ready, _, _ = select.select([master_fd], [], [], 2.0)
            self.assertTrue(ready, "No outbound serial bytes received on PTY master")
            out_bytes = os.read(master_fd, 64)
            self.assertGreaterEqual(len(out_bytes), 6)
            self.assertEqual(out_bytes[0], start)
            self.assertEqual(out_bytes[-1], (magic + sum(out_bytes[:-1])) % 256)
        finally:
            if handler is not None:
                handler.stop()
            cm.shutdown()
            for fd in (master_fd, slave_fd):
                try:
                    os.close(fd)
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()
