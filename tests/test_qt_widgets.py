import os
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BOXFLAT_UI"] = "qt"
os.environ.setdefault("BOXFLAT_FLATPAK_EDITION", "false")

import yaml

from boxflat.ui_qt.runtime import ensure_qapplication
from boxflat.ui_qt.widgets import (
    BoxflatAdvanceRow,
    BoxflatButtonRow,
    BoxflatColorPickerRow,
    BoxflatComboRow,
    BoxflatDialogRow,
    BoxflatEqRow,
    BoxflatLabelRow,
    BoxflatLevelRow,
    BoxflatMinMaxLevelRow,
    BoxflatNewColorPickerRow,
    BoxflatPreferencesGroup,
    BoxflatPresetDialog,
    BoxflatRow,
    BoxflatSliderRow,
    BoxflatSwitchRow,
    BoxflatToggleButtonRow,
    QtAboutDialog,
    QtButtonRow,
    QtEntryRow,
    QtExpanderRow,
)


class TestQtWidgets(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt_app = ensure_qapplication([])

    def _drain(self) -> None:
        for _ in range(10):
            self.qt_app.processEvents()

    def test_label_row_value_suffix_and_thread_safe_label(self):
        row = BoxflatLabelRow("Steering", "Limit = 360°")
        row.set_suffix("°")
        row.set_reverse_expression("/2")
        row.set_value(180)
        self.assertEqual(row.get_label(), "90.0°")

        done = threading.Event()

        def worker():
            row.set_label("45")
            done.set()

        t = threading.Thread(target=worker, daemon=True)
        t.start()
        t.join(timeout=2.0)
        self._drain()
        self.assertTrue(done.is_set())
        self.assertEqual(row.get_label(), "45°")

    def test_button_row_triggers_custom_and_default_callbacks(self):
        row = BoxflatButtonRow("Center", "Calibrate")
        row.set_expression("*5")
        received = []
        row.subscribe(received.append)

        extra_calls = []
        btn2 = row.add_button("Reset", lambda tag: extra_calls.append(tag), "ok")
        self.assertEqual(row.get_value(), 5)

        btn2.click()
        self.assertEqual(extra_calls, ["ok"])

        # Click first button ("Calibrate")
        first_btn = row._buttons_layout.itemAt(0).widget()
        first_btn.click()
        self.assertEqual(received, [5])

    def test_switch_row_reverse_expression_and_off_when_inactive(self):
        row = BoxflatSwitchRow("Base Bluetooth")
        row.reverse_values()
        row.set_expression("*85")
        row.set_reverse_expression("/85")

        # 85 -> /85 = 1 -> reversed = False (off), get_value returns reversed(False)*85 = 85
        row.set_value(85)
        self.assertFalse(row._switch.isChecked())
        self.assertEqual(row.get_value(), 85)

        # 0 -> /85 = 0 -> reversed = True (on), get_value returns 0
        row.set_value(0)
        self.assertTrue(row._switch.isChecked())
        self.assertEqual(row.get_value(), 0)

        # off_when_inactive saves/restores state
        simple = BoxflatSwitchRow("Feature")
        simple.disable_cooldown()
        simple.set_value(1)
        self.assertEqual(simple.get_value(), 1)
        simple.set_active(0, off_when_inactive=True)
        self.assertEqual(simple.get_value(), 0)
        simple.set_active(1, off_when_inactive=True)
        self.assertEqual(simple.get_value(), 1)

    def test_slider_row_clamping_big_mode_and_expression(self):
        row = BoxflatSliderRow("Torque", range_start=10, range_end=100, value=50, suffix="%", big=True)
        row.set_expression("*2")
        row.set_reverse_expression("/2")
        row.set_value(120)
        self.assertEqual(row.get_raw_value(), 60)
        self.assertEqual(row.get_value(), 120)

        # Clamp below range_start
        row.set_value(4)
        self.assertEqual(row.get_raw_value(), 10)

        # User slider changes snap to increment > 1, while unfocused wheel scroll is ignored
        from PyQt6.QtCore import QPoint, QPointF, Qt
        from PyQt6.QtGui import QWheelEvent

        stepped = BoxflatSliderRow("Torque", range_start=50, range_end=100, value=50, increment=5, suffix="%")
        dispatched = []
        stepped.subscribe(dispatched.append)
        # Hardware update (muted set_value) must preserve exact value without snapping
        stepped.set_value(53)
        self.assertEqual(stepped.get_raw_value(), 53)
        self.assertEqual(dispatched, [])
        # Unmuted user drag snaps to increment=5
        stepped._slider.setValue(54)
        self.assertEqual(stepped.get_raw_value(), 55)
        self.assertEqual(dispatched[-1], 55)

        wheel_evt = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPoint(0, 0),
            QPoint(0, 120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        wheel_evt.accept()
        stepped._slider.wheelEvent(wheel_evt)
        self.assertFalse(wheel_evt.isAccepted())
        self.assertEqual(stepped.get_raw_value(), 55)

        combo = BoxflatComboRow("Mode")
        combo.add_entries("A", "B", "C")
        wheel_evt2 = QWheelEvent(
            QPointF(5, 5),
            QPointF(5, 5),
            QPoint(0, 0),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.NoScrollPhase,
            False,
        )
        wheel_evt2.accept()
        combo._combo.wheelEvent(wheel_evt2)
        self.assertFalse(wheel_evt2.isAccepted())
        self.assertEqual(combo.get_value(), 0)

        # Trailing spaces in suffix are trimmed cleanly; named marks don't get suffix appended
        speed = BoxflatSliderRow("Trigger Speed", range_start=0, range_end=400, suffix=" kph   ")
        speed.set_value(120)
        self.assertEqual(speed._value_label.text(), "120 kph")
        speed.add_mark(150, "ES  ")
        self.assertEqual(speed._marks[150], "ES")
        self.assertFalse(speed._marks_bar.isHidden())

    def test_combo_and_toggle_button_rows(self):
        combo = BoxflatComboRow("Mode")
        combo.add_entries("Normal", "Sport", "Race")
        combo.set_value(2)
        self.assertEqual(combo.get_value(), 2)

        toggles = BoxflatToggleButtonRow("Preset")
        toggles.add_buttons("A", "B", "C")
        self.assertTrue(all(b.objectName() == "BoxflatToggleSegment" for b in toggles._buttons))
        toggles.set_value(1)
        self.assertEqual(toggles.get_value(), 1)

        # -1 clears all selections
        toggles.set_value(-1)
        self.assertTrue(all(not b.isChecked() for b in toggles._buttons))

    def test_level_and_min_max_level_rows(self):
        clicks = []
        row = BoxflatMinMaxLevelRow("Throttle", lambda fn, cmd, mm: clicks.append((round(fn(), 2), cmd, mm)), "pedals-throttle", max_value=1000)

        # Min/Max capture the live pedal position, so they must stay clickable
        # at rest (0%), mid-range, and full travel (100%), even after capture
        # collapses the live bar back to 0%.
        self.assertTrue(row._min_button.get_sensitive())
        self.assertTrue(row._max_button.get_sensitive())
        row._min_button.click()
        self.assertEqual(clicks[-1], (0.0, "pedals-throttle", "min"))

        row.set_value(500)
        self.assertEqual(row.get_percent(), 50)
        self.assertTrue(row._min_button.get_sensitive())
        self.assertTrue(row._max_button.get_sensitive())

        row._min_button.click()
        row._max_button.click()
        self.assertEqual(clicks[1:], [(0.5, "pedals-throttle", "min"), (0.5, "pedals-throttle", "max")])

        row.set_value(1000)
        self.assertTrue(row._min_button.get_sensitive())
        self.assertTrue(row._max_button.get_sensitive())
        row._max_button.click()
        self.assertEqual(clicks[-1], (1.0, "pedals-throttle", "max"))

        # After clicking Min or Max the device may remap the current position to
        # 0%, but both buttons must remain active without pressing further.
        row.set_value(0)
        self.assertTrue(row._min_button.get_sensitive())
        self.assertTrue(row._max_button.get_sensitive())

        # Only the row/group enabled state controls availability (e.g. disconnected)
        row.set_active(0)
        self.assertFalse(row._min_button.isEnabled())
        self.assertFalse(row._max_button.isEnabled())
        row.set_active(1)
        self.assertTrue(row._min_button.isEnabled())
        self.assertTrue(row._max_button.isEnabled())

        lvl = BoxflatLevelRow("Brake", max_value=100)
        lvl.set_value(250)
        self.assertEqual(lvl.get_value(), 100)

    def test_equalizer_row_sliders_and_subscriptions(self):
        eq = BoxflatEqRow("FFB Equalizer", sliders_number=5, range_start=0, range_end=200, value=100, suffix="%")
        eq.add_labels("10Hz", "15Hz", "25Hz", "40Hz", "60Hz")
        eq.add_buttons("Flat", "GT", "Rally")

        single_events = []
        all_events = []
        eq.subscribe_slider(2, single_events.append)
        eq.subscribe_sliders(all_events.append)

        eq.set_sliders_value([10, 20, 30, 40, 50], mute=True)
        self.assertEqual(eq.get_sliders_value(), [10, 20, 30, 40, 50])
        self.assertEqual(single_events, [])

        # Unmuted user change triggers subscriptions and clears preset button selection
        eq.set_button_value(1)
        self.assertEqual(eq.get_button_value(), 1)
        eq._sliders[2].setValue(75)
        self.assertEqual(single_events, [75])
        self.assertEqual(all_events[-1], [10, 20, 75, 40, 50])

        # Empty-title EQ (used by Pedals curve) hides header widget to avoid dead space
        pedal_curve = BoxflatEqRow("", sliders_number=5, suffix="%")
        self.assertTrue(pedal_curve._header_widget.isHidden())
        # Custom vertical marks are stored accurately per slider (never approximated as 33%/66%)
        pedal_curve.add_marks(20, 40, 60, 80)
        pedal_curve.add_marks(10, index=0)
        self.assertEqual(sorted(pedal_curve._sliders[0]._marks), [0, 10, 20, 40, 60, 80, 100])
        self.assertEqual(sorted(pedal_curve._sliders[1]._marks), [0, 20, 40, 60, 80, 100])
        self.assertFalse(pedal_curve.grab().isNull())
        # Excessively tall GTK height hints (e.g. Base EQ 450px) are clamped for KDE layout balance
        pedal_curve.set_height(450)
        self.assertEqual(pedal_curve._sliders[0].minimumHeight(), 300)
        self.assertEqual(pedal_curve._sliders[0].maximumHeight(), 300)

    def test_color_pickers_and_dialog_row(self):
        picker = BoxflatColorPickerRow("Button Color")
        picker.set_value(3)
        self.assertEqual(picker.get_value(), 3)

        rgb_picker = BoxflatNewColorPickerRow("RPM LEDs", pickers=4)
        rgb_picker.set_led_value([10, 20, 30], 2)
        self.assertEqual(rgb_picker.get_value(2), [10, 20, 30])

        # Empty-title color picker row hides empty header and stops blinking on shutdown
        headless_picker = BoxflatNewColorPickerRow("", pickers=4, blinking=True)
        self.assertTrue(headless_picker._header_widget.isHidden())
        headless_picker._shutdown = True
        headless_picker._blinking_event[0].set()
        headless_picker._button_blinking(0)  # Must return immediately when _shutdown is True

        events = []
        rgb_picker.subscribe("color", events.append)
        rgb_picker._colors[1].set_rgb([255, 128, 0], emit=True)
        self.assertEqual(events, [[1, 255, 128, 0]])

        dlg_row = BoxflatDialogRow("Key Combinations")
        dlg_row.add_switches("Shift+A", "Shift+B")
        self.assertEqual(dlg_row.get_count(), 2)
        dlg_row.set_value([True, False])
        self.assertEqual(dlg_row.get_value(), [1, 0])

    def test_preferences_group_bars_and_row_lifecycle(self):
        group = BoxflatPreferencesGroup("Steering", alt_level_bar=True)
        group.set_bar_max(500)
        group.set_alt_bar_level(-200)
        self.assertEqual(group._center_bar.left_value(), 200)
        self.assertEqual(group._center_bar.right_value(), 0)
        self.assertEqual(group._alt_bar_value_label.text(), "-40%")
        group.set_alt_bar_level(350)
        self.assertEqual(group._center_bar.left_value(), 0)
        self.assertEqual(group._center_bar.right_value(), 350)
        self.assertEqual(group._alt_bar_value_label.text(), "+70%")
        self.assertFalse(group._center_bar.grab().isNull())

        # Max-right steering overflow (e.g. 65535 - 32767 = 32768) clamps to +max instead of dropping,
        # and sub-pixel steering noise renders identically to dead-center 0
        steer_group = BoxflatPreferencesGroup("Core settings", alt_level_bar=True)
        steer_group.set_bar_max(32767)
        steer_group.set_offset(-32767)
        steer_group._center_bar.resize(220, 18)
        steer_group.set_alt_bar_level(65535)
        self.assertEqual(steer_group._center_bar.right_value(), 32767)
        self.assertEqual(steer_group._alt_bar_value_label.text(), "+100%")
        steer_group.set_alt_bar_level(32767)
        steer_zero = steer_group._center_bar.grab().toImage()
        steer_group.set_alt_bar_level(32775)
        steer_fuzz = steer_group._center_bar.grab().toImage()
        self.assertEqual(steer_zero, steer_fuzz)

        # Level bar clamping works without querying deleted C++ widget on worker threads
        lvl_group = BoxflatPreferencesGroup("Throttle", level_bar=True)
        lvl_group.set_bar_max(100)
        lvl_group.set_bar_level(150)
        self.assertEqual(lvl_group.get_bar_level(), 100)
        self.assertEqual(lvl_group._bar_value_label.text(), "100%")
        self.assertFalse(lvl_group._bar.grab().isNull())
        self.assertEqual(lvl_group._bar.height(), group._center_bar.height())

        # Sub-1% resting sensor noise must render identically to 0 (no residual dot)
        fuzz_group = BoxflatPreferencesGroup("Pedal", level_bar=True)
        fuzz_group.set_bar_max(65534)
        fuzz_group.set_bar_width(240)
        fuzz_group.set_bar_level(0)
        img_zero = fuzz_group._bar.grab().toImage()
        for resting_noise in (8, 650):
            fuzz_group.set_bar_level(resting_noise)
            img_fuzz = fuzz_group._bar.grab().toImage()
            self.assertEqual(img_zero, img_fuzz)
            self.assertEqual(fuzz_group._bar._display_value, 0.0)

        # Above the deadzone the bar becomes visible (and its raw value stays exact)
        fuzz_group.set_bar_level(1200)
        self.assertEqual(fuzz_group.get_bar_level(), 1200)
        self.assertNotEqual(img_zero, fuzz_group._bar.grab().toImage())

        # Live bar display smooths noisy jumps, while raw value/get_fraction stay exact
        smooth_row = BoxflatLevelRow("Noisy axis", max_value=65534)
        smooth_row._bar.resize(210, 18)
        smooth_row.set_value(10000)
        self.assertEqual(smooth_row._bar._display_value, 10000.0)
        smooth_row.set_value(60000)
        self.assertEqual(smooth_row.get_value(), 60000)
        self.assertTrue(smooth_row._bar._smooth_timer.isActive())
        smooth_row._bar._step_display()
        smoothed = smooth_row._bar._display_value
        self.assertGreater(smoothed, 10000.0)
        self.assertLess(smoothed, 60000.0)
        for _ in range(80):
            smooth_row._bar._step_display()
        self.assertAlmostEqual(smooth_row._bar._display_value, 60000.0, places=1)
        self.assertFalse(smooth_row._bar._smooth_timer.isActive())
        # Returning into the resting deadzone snaps to zero with no decaying tail
        smooth_row.set_value(500)
        self.assertEqual(smooth_row._bar._display_value, 0.0)
        self.assertFalse(smooth_row._bar._smooth_timer.isActive())
        smooth_row._bar.deleteLater()
        # Identical 120Hz polls must be deduplicated without re-posting UI updates
        applied_calls = 0
        orig_apply = fuzz_group._apply_bar_level

        def _counting_apply(clamped: int, pct: int) -> None:
            nonlocal applied_calls
            applied_calls += 1
            orig_apply(clamped, pct)

        fuzz_group._apply_bar_level = _counting_apply  # type: ignore[method-assign]
        fuzz_group.set_bar_level(32767)
        fuzz_group.set_bar_level(32767)
        fuzz_group.set_bar_level(32767)
        self.assertEqual(applied_calls, 1)
        lvl_group.set_bar_level(-20)
        self.assertEqual(lvl_group.get_bar_level(), 0)
        self.assertEqual(lvl_group._bar_value_label.text(), "0%")
        lvl_group._bar.deleteLater()
        self._drain()
        # Must not raise RuntimeError when C++ QProgressBar is already destroyed
        lvl_group.set_bar_level(50)

        row1 = BoxflatLabelRow("A")
        row2 = BoxflatLabelRow("B")
        row3 = BoxflatLabelRow("C")
        self.assertTrue(group._card.isHidden())

        group.add(row1)
        group.add(row2)
        group.add(row3)
        self.assertFalse(group._card.isHidden())
        self.assertEqual(len(group._rows), 3)
        self.assertTrue(group._dividers[row1].isHidden())
        self.assertFalse(group._dividers[row2].isHidden())
        self.assertFalse(group._dividers[row3].isHidden())

        # Hiding trailing row hides its divider so no phantom line appears at card bottom
        row3.set_present(0)
        self.assertTrue(group._dividers[row3].isHidden())

        # Hiding first row hides divider above second row (now visually first)
        row1.set_present(0)
        self.assertTrue(group._dividers[row2].isHidden())

        # Hiding all rows hides the empty card frame
        row2.set_present(0)
        self.assertTrue(group._card.isHidden())

        # Showing row2 restores card without leading divider
        row2.set_present(1)
        self.assertFalse(group._card.isHidden())
        self.assertTrue(group._dividers[row2].isHidden())

        group.remove(row2)
        self.assertEqual(len(group._rows), 2)

        # None inputs to set_active / set_present must be ignored safely
        group.set_active(None)
        group.set_present(None)

    def test_compat_shims_and_tooltip_formatting(self):
        entry = QtEntryRow(title="Preset Name")
        lengths = []
        entry.connect("notify::text-length", lambda e: lengths.append(e.get_text_length()))
        entry.set_text("GT3")
        self.assertEqual(entry.get_text(), "GT3")
        self.assertEqual(lengths[-1], 3)

        exp = QtExpanderRow(title="Include Devices")
        exp.add_row(BoxflatSwitchRow("Base"))
        exp.set_expanded(True)
        self.assertTrue(exp._expanded)
        exp.set_expanded(False)
        self.assertFalse(exp._expanded)

        btn_row = QtButtonRow(title="Save")
        clicked = []
        btn_row.connect("activated", lambda r: clicked.append(r))
        btn_row._button.click()
        self.assertEqual(len(clicked), 1)

        adv = BoxflatAdvanceRow("About")
        adv_calls = []
        adv.subscribe(adv_calls.append)
        adv.activated.emit(adv)
        self.assertEqual(len(adv_calls), 1)

        formatted = BoxflatRow._format_description({"description": "Desc", "range": "0-100", "default": "50"})
        self.assertIn("Desc", formatted)
        self.assertIn("Range: 0-100", formatted)
        self.assertIn("Default: 50", formatted)

        about = QtAboutDialog()
        about.set_application_name("Boxflat")
        about.set_version("v1.37.2")
        about.set_website("https://github.com/Lawstorant/boxflat")
        about.add_link("FFB Driver", "https://github.com/JacKeTUs/universal-pidff")
        about._build()
        self.assertEqual(about.windowTitle(), "About Boxflat-Qt")

    def test_preset_dialog_save_and_delete(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            preset_file = Path(tmpdir) / "acc.yml"
            preset_file.write_text(
                yaml.safe_dump({"linked-process": "AC2-Win64-Shipping", "is-default": False}),
                encoding="utf-8",
            )

            dialog = BoxflatPresetDialog(tmpdir, "acc.yml")
            saved = []
            deleted = []
            dialog.subscribe("save", saved.append)
            dialog.subscribe("delete", deleted.append)

            self.assertEqual(dialog._name_row.get_text(), "acc")
            self.assertEqual(dialog._auto_apply_name.get_label(), "AC2-Win64-Shipping")

            dialog._default.set_value(1)
            dialog._notify_save()
            self.assertEqual(saved, ["acc"])

            data = yaml.safe_load(preset_file.read_text(encoding="utf-8"))
            self.assertTrue(data["is-default"])

            # Path-traversal rename attempts must be sanitized to stay strictly inside tmpdir
            dialog._name_row.set_text("../../evil/name")
            dialog._notify_save()
            saved_name = saved[-1]
            self.assertNotIn("/", saved_name)
            self.assertNotIn("\\", saved_name)
            self.assertFalse(saved_name.startswith("."))
            created = Path(tmpdir) / f"{saved_name}.yml"
            self.assertTrue(created.is_file())
            self.assertEqual(created.resolve().parent, Path(tmpdir).resolve())

            dialog._notify_delete()
            self.assertEqual(deleted[-1], "acc")


if __name__ == "__main__":
    unittest.main()
