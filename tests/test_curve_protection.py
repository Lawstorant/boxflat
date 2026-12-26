import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BOXFLAT_UI"] = "qt"
os.environ.setdefault("BOXFLAT_FLATPAK_EDITION", "false")

import yaml

from boxflat.curve import (
    CurveGuard,
    clamp_curve_point,
    is_monotonic_curve,
    normalize_monotonic_curve,
    sanitize_preset_curve_settings,
)
from boxflat.hid_handler import MozaAxis
from boxflat.panels.handbrake import HandbrakeSettings
from boxflat.panels.pedals import PedalsSettings
from boxflat.preset_handler import MozaPresetHandler
from boxflat.ui_qt.runtime import ensure_qapplication


class _FakeConnectionManager:
    def __init__(self) -> None:
        self.writes: list[tuple[str, object]] = []
        self.subscriptions: dict[str, list[tuple[object, tuple[object, ...]]]] = {}
        self.connected_subscriptions: dict[str, list[tuple[object, tuple[object, ...]]]] = {}
        self.read_values: dict[str, object] = {}

    def subscribe(self, command, callback, *args):
        self.subscriptions.setdefault(command, []).append((callback, args))

    def subscribe_connected(self, command, callback, *args):
        self.connected_subscriptions.setdefault(command, []).append((callback, args))

    def set_setting(self, value, command, exclusive=False):
        self.writes.append((command, value))

    def get_setting(self, command):
        return self.read_values.get(command)

    def emit(self, command, value):
        for callback, args in self.subscriptions.get(command, []):
            callback(value, *args)


class _FakeHidHandler:
    def subscribe(self, *_args, **_kwargs):
        pass


class _FakeDescriptionHandler:
    def get_description(self, _command):
        return None


class TestCurveHelpers(unittest.TestCase):
    def test_clamp_curve_point_keeps_neighbors_ordered_and_bounds_values(self):
        linear = [20, 40, 60, 80, 100]
        self.assertEqual(clamp_curve_point(linear, 0, 66), 40)
        self.assertEqual(clamp_curve_point(linear, 0, 5), 5)
        self.assertEqual(clamp_curve_point(linear, 1, 10), 20)
        self.assertEqual(clamp_curve_point(linear, 1, 90), 60)
        self.assertEqual(clamp_curve_point(linear, 4, 150), 100)
        self.assertEqual(clamp_curve_point(linear, 4, 5), 80)

    def test_normalize_repairs_non_monotonic_curve(self):
        corrupted = [66, 40, 60, 80, 100]
        self.assertFalse(is_monotonic_curve(corrupted))
        self.assertEqual(normalize_monotonic_curve(corrupted), [40, 40, 60, 80, 100])
        self.assertTrue(is_monotonic_curve(normalize_monotonic_curve(corrupted)))

        self.assertEqual(normalize_monotonic_curve([20, 40, 60, 80, 100]), [20, 40, 60, 80, 100])
        self.assertEqual(normalize_monotonic_curve([150, -5]), [0, 0])

    def test_curve_guard_ignores_malformed_and_stale_readback_then_confirms(self):
        now = 0.0
        guard = CurveGuard(clock=lambda: now)
        for malformed in (None, "garbage", "40", True, float("nan"), float("inf"), -1):
            result = guard.receive(0, malformed)
            self.assertFalse(result.accepted)

        guard.apply_local_curve([46, 72, 86, 94, 100])
        # Stale poll/echo replies arriving shortly after the local write are ignored.
        stale = guard.receive(0, 20)
        self.assertFalse(stale.accepted)
        now += 0.05
        stale_during_drag = guard.receive(0, 40)
        self.assertFalse(stale_during_drag.accepted)
        self.assertEqual(guard.snapshot(), [46, 72, 86, 94, 100])

        # Confirmed preset values clear pending state and form a normal readback round.
        for index, value in enumerate([46, 72, 86, 94, 100]):
            result = guard.receive(index, value)
            self.assertTrue(result.accepted)
            self.assertIsNone(result.repaired_values)
        self.assertEqual(guard.snapshot(), [46, 72, 86, 94, 100])

        # Once the grace period passes, a mismatching value is accepted as real
        # device state (for example when a local write did not stick).
        guard.clamp_local_point(0, 30, [46, 72, 86, 94, 100])
        self.assertFalse(guard.receive(0, 20).accepted)
        now += guard._STALE_GRACE_SECONDS + 0.1
        accepted = guard.receive(0, 20)
        self.assertTrue(accepted.accepted)
        self.assertEqual(accepted.complete_values, [20, 72, 86, 94, 100])

        # Out-of-range readbacks are clamped instead of poisoning the pending queue.
        guard2 = CurveGuard(clock=lambda: 10.0)
        accepted_high = guard2.receive(4, 1e9)
        self.assertTrue(accepted_high.accepted)
        self.assertEqual(accepted_high.value, 100)

    def test_sanitize_preset_curve_settings_only_repairs_curve_points(self):
        settings = {
            "throttle-dir": 0,
            "throttle-y1": 66.0,
            "throttle-y2": 40.0,
            "throttle-y3": 60.0,
            "throttle-y4": 80.0,
            "throttle-y5": 100.0,
            "brake-y1": 20,
        }
        repaired = sanitize_preset_curve_settings("pedals", settings)
        self.assertEqual(
            [repaired[f"throttle-y{i}"] for i in range(1, 6)],
            [40, 40, 60, 80, 100],
        )
        self.assertEqual(repaired["throttle-dir"], 0)
        self.assertEqual(repaired["brake-y1"], 20)
        # Original mapping is not mutated.
        self.assertEqual(settings["throttle-y1"], 66.0)

        # Partial segments are repaired against current/fallback hardware values.
        partial = sanitize_preset_curve_settings(
            "pedals",
            {"throttle-y1": 66},
            {"throttle-y": [20, 40, 60, 80, 100]},
        )
        self.assertEqual(partial, {"throttle-y1": 40})
        self.assertEqual(
            sanitize_preset_curve_settings(
                "pedals",
                {"throttle-y1": "not-a-number"},
            ),
            {},
        )


class TestPedalAndHandbrakeCurveProtection(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt_app = ensure_qapplication([])

    def _drain(self) -> None:
        for _ in range(10):
            self.qt_app.processEvents()

    def _build_pedals(self):
        cm = _FakeConnectionManager()
        panel = PedalsSettings(
            lambda *_: None,
            cm,
            _FakeHidHandler(),
            _FakeDescriptionHandler(),
        )
        return panel, cm

    def _load_pedal_curve(self, cm, pedal: str, values: list[int]) -> None:
        for index, value in enumerate(values):
            cm.emit(f"pedals-{pedal}-y{index + 1}", value)

    def test_pedal_slider_cannot_create_non_monotonic_curve(self):
        panel, cm = self._build_pedals()
        self._load_pedal_curve(cm, "throttle", [20, 40, 60, 80, 100])
        self._drain()

        row = panel._curve_rows[MozaAxis.THROTTLE.name]
        self.assertEqual(row.get_sliders_value(), [20, 40, 60, 80, 100])

        cm.writes.clear()
        # Dragging the first point above the second must be clamped at y2=40.
        row._sliders[0].setValue(66)
        self._drain()

        self.assertEqual(row.get_sliders_value(), [40, 40, 60, 80, 100])
        self.assertEqual(cm.writes[-1], ("pedals-throttle-y1", 40))
        self.assertNotIn(66, [value for _command, value in cm.writes])

        # Dragging a middle point below its left neighbor clamps to that neighbor.
        row._sliders[1].setValue(10)
        self._drain()
        self.assertEqual(row.get_sliders_value(), [40, 40, 60, 80, 100])
        self.assertEqual(cm.writes[-1], ("pedals-throttle-y2", 40))

        # Dragging upward past the right neighbor clamps to that neighbor.
        row._sliders[2].setValue(99)
        self._drain()
        self.assertEqual(row.get_sliders_value(), [40, 40, 80, 80, 100])
        self.assertEqual(cm.writes[-1], ("pedals-throttle-y3", 80))

    def test_stale_poll_readback_after_preset_does_not_clobber_new_curve(self):
        panel, cm = self._build_pedals()
        self._load_pedal_curve(cm, "throttle", [20, 40, 60, 80, 100])
        self._drain()
        cm.writes.clear()

        panel._set_curve_preset(3, "throttle")
        self._drain()
        row = panel._curve_rows[MozaAxis.THROTTLE.name]
        self.assertEqual(row.get_sliders_value(), [46, 72, 86, 94, 100])
        preset_writes = list(cm.writes)
        self.assertEqual(len(preset_writes), 5)

        # Old poll replies arriving after the write must be ignored, not trigger repairs.
        self._load_pedal_curve(cm, "throttle", [20, 40, 60, 80, 100])
        self._drain()
        self.assertEqual(cm.writes, preset_writes)
        self.assertEqual(row.get_sliders_value(), [46, 72, 86, 94, 100])

        # New preset readback confirms the write without additional hardware writes.
        self._load_pedal_curve(cm, "throttle", [46, 72, 86, 94, 100])
        self._drain()
        self.assertEqual(cm.writes, preset_writes)
        self.assertEqual(row.get_sliders_value(), [46, 72, 86, 94, 100])

    def test_preset_switch_is_applied_atomically_without_stale_neighbor_clamping(self):
        panel, cm = self._build_pedals()
        self._load_pedal_curve(cm, "throttle", [20, 40, 60, 80, 100])
        self._drain()
        cm.writes.clear()

        # Exponential -> Parabolic raises y1 from 6 to 46 even though the old y2 was 14.
        panel._set_curve_preset(2, "throttle")
        panel._set_curve_preset(3, "throttle")
        self._drain()

        row = panel._curve_rows[MozaAxis.THROTTLE.name]
        self.assertEqual(row.get_sliders_value(), [46, 72, 86, 94, 100])
        self.assertEqual(
            [value for command, value in cm.writes if command.startswith("pedals-throttle-y")][-5:],
            [46, 72, 86, 94, 100],
        )

    def test_non_monotonic_hardware_curve_is_detected_and_repaired(self):
        panel, cm = self._build_pedals()
        cm.writes.clear()

        self._load_pedal_curve(cm, "brake", [66, 40, 60, 80, 100])
        self._drain()

        row = panel._curve_rows[MozaAxis.BRAKE.name]
        self.assertEqual(row.get_sliders_value(), [40, 40, 60, 80, 100])
        curve_writes = [(command, value) for command, value in cm.writes if command.startswith("pedals-brake-y")]
        self.assertEqual(curve_writes, [("pedals-brake-y1", 40)])

    def test_handbrake_slider_clamps_and_repairs_non_monotonic_values(self):
        cm = _FakeConnectionManager()
        panel = HandbrakeSettings(
            lambda *_: None,
            cm,
            _FakeHidHandler(),
            _FakeDescriptionHandler(),
        )
        for index, value in enumerate([20, 40, 60, 80, 100]):
            cm.emit(f"handbrake-y{index + 1}", value)
        self._drain()

        row = panel._curve_row
        cm.writes.clear()
        row._sliders[0].setValue(66)
        self._drain()
        self.assertEqual(row.get_sliders_value(), [40, 40, 60, 80, 100])
        self.assertEqual(cm.writes[-1], ("handbrake-y1", 40.0))

        # Confirm the local slider write first, clearing its pending expectation.
        for index, value in enumerate([40, 40, 60, 80, 100]):
            cm.emit(f"handbrake-y{index + 1}", value)
        self._drain()
        cm.writes.clear()

        # Loading a corrupt curve from hardware also repairs it and writes back the fix.
        for index, value in enumerate([66, 40, 60, 80, 100]):
            cm.emit(f"handbrake-y{index + 1}", value)
        self._drain()
        self.assertEqual(row.get_sliders_value(), [40, 40, 60, 80, 100])
        self.assertEqual(cm.writes, [("handbrake-y1", 40.0)])


class TestPresetCurveProtection(unittest.TestCase):
    def test_loading_preset_with_corrupt_pedal_curve_writes_repaired_points(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            preset = {
                "BoxflatPresetVersion": "1",
                "pedals": {
                    "throttle-y1": 66,
                    "throttle-y2": 40,
                    "throttle-y3": 60,
                    "throttle-y4": 80,
                    "throttle-y5": 100,
                },
                "handbrake": {
                    "y1": 90,
                    "y2": 20,
                    "y3": 30,
                    "y4": 40,
                    "y5": 50,
                },
            }
            Path(tmpdir, "corrupt.yml").write_text(yaml.safe_dump(preset), encoding="utf-8")

            cm = _FakeConnectionManager()
            handler = MozaPresetHandler(cm)
            handler.set_path(tmpdir)
            handler.set_name("corrupt.yml")
            handler._load_preset(None, None)

            writes = dict(cm.writes)
            self.assertEqual(writes["pedals-throttle-y1"], 40)
            self.assertEqual(writes["pedals-throttle-y2"], 40)
            self.assertEqual(writes["handbrake-y1"], 20.0)
            self.assertEqual(writes["handbrake-y2"], 20.0)
            self.assertNotIn(66, writes.values())
            self.assertNotIn(90, writes.values())

    def test_saving_preset_sanitizes_corrupt_curve_read_from_device(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cm = _FakeConnectionManager()
            cm.read_values = {
                "pedals-throttle-y1": 66.0,
                "pedals-throttle-y2": 40.0,
                "pedals-throttle-y3": 60.0,
                "pedals-throttle-y4": 80.0,
                "pedals-throttle-y5": 100.0,
            }
            handler = MozaPresetHandler(cm)
            handler.set_path(tmpdir)
            handler.set_name("saved.yml")
            for index in range(1, 6):
                handler.append_setting(f"pedals-throttle-y{index}")
            handler._save_preset()

            saved = yaml.safe_load(Path(tmpdir, "saved.yml").read_text(encoding="utf-8"))
            self.assertEqual(
                [saved["pedals"][f"throttle-y{i}"] for i in range(1, 6)],
                [40, 40, 60, 80, 100],
            )

    def test_partial_preset_curve_is_clamped_against_current_hardware_points(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "partial.yml").write_text(
                yaml.safe_dump({"pedals": {"throttle-y1": 66}}),
                encoding="utf-8",
            )
            cm = _FakeConnectionManager()
            cm.read_values = {
                "pedals-throttle-y1": 20,
                "pedals-throttle-y2": 40,
                "pedals-throttle-y3": 60,
                "pedals-throttle-y4": 80,
                "pedals-throttle-y5": 100,
            }
            handler = MozaPresetHandler(cm)
            handler.set_path(tmpdir)
            handler.set_name("partial.yml")
            handler._load_preset(None, None)

            writes = dict(cm.writes)
            self.assertEqual(writes, {"pedals-throttle-y1": 40})

    def test_partial_preset_conflict_repairs_affected_hardware_point_and_skips_garbage(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "partial_conflict.yml").write_text(
                yaml.safe_dump({
                    "pedals": {
                        "throttle-y3": 50,
                        "brake-y1": "not-a-number",
                    }
                }),
                encoding="utf-8",
            )
            cm = _FakeConnectionManager()
            cm.read_values = {
                "pedals-throttle-y1": 46,
                "pedals-throttle-y2": 72,
                "pedals-throttle-y3": 86,
                "pedals-throttle-y4": 94,
                "pedals-throttle-y5": 100,
            }
            handler = MozaPresetHandler(cm)
            handler.set_path(tmpdir)
            handler.set_name("partial_conflict.yml")
            handler._load_preset(None, None)

            writes = dict(cm.writes)
            self.assertEqual(writes["pedals-throttle-y2"], 50)
            self.assertEqual(writes["pedals-throttle-y3"], 50)
            self.assertNotIn("pedals-brake-y1", writes)


if __name__ == "__main__":
    unittest.main()
