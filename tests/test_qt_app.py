import os
import signal
import subprocess
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BOXFLAT_UI"] = "qt"
os.environ["BOXFLAT_FLATPAK_EDITION"] = "false"

from boxflat.ui_qt.app import MyApp, format_connection_status


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = str(ROOT / "data")


class TestQtAppIntegration(unittest.TestCase):
    def test_demo_mode_loads_and_switches_all_14_panels(self):
        with tempfile.TemporaryDirectory() as cfg:
            app = MyApp(
                DATA_PATH,
                cfg,
                dry_run=True,
                custom=True,
                autostart=False,
                demo=True,
                enable_tray=False,
            )
            try:
                win = app.on_activate()
                self.assertIsNotNone(win)
                self.assertEqual(win.windowTitle(), "Boxflat-Qt")
                self.assertEqual(len(app._panels), 14)

                # Every panel is active in demo mode and switches cleanly
                for name, panel in app._panels.items():
                    self.assertTrue(panel._active, f"Panel {name} should be active in demo mode")
                    app.switch_panel(panel.button)
                    self.assertIs(app._stack.currentWidget(), panel.content)

                # Multi-tab panel (Base) exposes a QTabBar with multiple tabs
                base_panel = app._panels["Base"]
                self.assertIsNotNone(base_panel._tab_bar)
                self.assertGreaterEqual(base_panel._tab_bar.count(), 2)

                # About lives in the left sidebar menu (not as a card on Home) and opens cleanly
                home_row_titles = [
                    r.get_title()
                    for g in app._panels["Home"]._groups
                    for r in g._rows
                    if hasattr(r, "get_title")
                ]
                self.assertNotIn("About", home_row_titles)
                self.assertIsNotNone(win._about_button)
                self.assertEqual(win._about_button.text(), "About")
                win._about_button.click()

                # Bundled R3 ETS2 preset is seeded and listed with Load/Settings + Import controls
                presets_panel = app._panels["Presets"]
                row_titles = [
                    r.get_title()
                    for r in presets_panel._presets_list_group._rows
                    if hasattr(r, "get_title")
                ]
                self.assertIn("Preset files", row_titles)
                self.assertIn("Default", row_titles)
                self.assertIn("Moza R3 - ETS2", row_titles)

                # Banner & toast operations work cleanly
                base_panel.set_banner_title("Disconnected")
                base_panel.set_banner_label("Dismiss")
                base_panel.show_banner(True)
                self.assertFalse(base_panel._banner.isHidden())
                base_panel.hide_banner()
                self.assertTrue(base_panel._banner.isHidden())
                base_panel.show_toast("Saved", timeout=1)
                self.assertFalse(base_panel._toast_label.isHidden())

                win.close()
                saved_state = app._settings.read_setting("window_state")
                self.assertIsInstance(saved_state, dict)
                self.assertIn("width", saved_state)
                self.assertIn("height", saved_state)
            finally:
                app._shutdown()

    def test_default_mode_activates_only_core_panels_without_hardware(self):
        with tempfile.TemporaryDirectory() as cfg:
            app = MyApp(
                DATA_PATH,
                cfg,
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
            )
            try:
                always_active = {"Home", "Presets", "Generic Devices", "Other"}
                for name, panel in app._panels.items():
                    if name in always_active:
                        self.assertTrue(panel._active, f"{name} should be active by default")
                    else:
                        self.assertFalse(panel._active, f"{name} should be inactive without hardware")

                # Background hold/release toggles quitOnLastWindowClosed
                app.hold()
                self.assertFalse(app._qt_app.quitOnLastWindowClosed())
                app.release()
                self.assertTrue(app._qt_app.quitOnLastWindowClosed())

                # Signal handler install/restore works cleanly
                orig_sigint = signal.getsignal(signal.SIGINT)
                app._install_signal_handlers()
                self.assertIsNotNone(app._signal_timer)
                self.assertNotEqual(signal.getsignal(signal.SIGINT), orig_sigint)
                app._restore_signal_handlers()
                self.assertIsNone(app._signal_timer)
                self.assertEqual(signal.getsignal(signal.SIGINT), orig_sigint)
            finally:
                app._shutdown()

    def test_hidden_autostart_does_not_expose_sidebar_buttons_as_windows(self):
        with tempfile.TemporaryDirectory() as cfg:
            app = MyApp(
                DATA_PATH,
                cfg,
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
            )
            try:
                app._settings.write_setting(1, "autostart-hidden")
                app._settings.write_setting(1, "background")
                app._autostart = True
                app._qt_app.processEvents()

                self.assertIsNone(app.on_activate())
                app._qt_app.processEvents()

                top_levels = set(app._qt_app.topLevelWidgets())
                for name, panel in app._panels.items():
                    self.assertNotIn(panel.button, top_levels, f"{name} button became a top-level window")
                    self.assertFalse(panel.button.isWindow(), f"{name} button has a window flag")
                    self.assertFalse(panel.button.isVisible(), f"{name} button is visible during hidden startup")
            finally:
                app._shutdown()

    def test_install_script_prefix_install_and_remove(self):
        with tempfile.TemporaryDirectory() as prefix:
            install_proc = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "add-prefix", prefix, "no-udev"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(install_proc.returncode, 0, install_proc.stderr)

            base = Path(prefix)
            self.assertTrue((base / "usr/bin/boxflat").is_file())
            self.assertTrue((base / "usr/bin/boxflat-qt").is_file())
            self.assertTrue((base / "usr/share/boxflat/entrypoint.py").is_file())
            self.assertTrue((base / "usr/share/boxflat/boxflat/ui_qt/app.py").is_file())
            self.assertTrue((base / "usr/share/icons/hicolor/scalable/apps/boxflat-qt.svg").is_file())
            self.assertTrue((base / "usr/share/applications/io.github.lawstorant.boxflat.desktop").is_file())
            self.assertTrue((base / "usr/share/applications/io.github.sexol123.boxflat-qt.desktop").is_file())
            self.assertTrue((base / "usr/lib/udev/rules.d/99-boxflat.rules").is_file())

            remove_proc = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "add-prefix", prefix, "remove"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(remove_proc.returncode, 0, remove_proc.stderr)
            self.assertFalse((base / "usr/bin/boxflat").exists())
            self.assertFalse((base / "usr/bin/boxflat-qt").exists())
            self.assertFalse((base / "usr/share/boxflat").exists())
            self.assertFalse((base / "usr/share/applications/io.github.sexol123.boxflat-qt.desktop").exists())
            self.assertFalse((base / "usr/share/icons/hicolor/scalable/apps/boxflat-qt.svg").exists())
            self.assertFalse((base / "usr/share/icons/hicolor/scalable/apps/io.github.lawstorant.boxflat.svg").exists())

    def test_install_script_qt_only_install_and_remove(self):
        with tempfile.TemporaryDirectory() as prefix:
            base = Path(prefix)

            # 1. --qt-only installs only Boxflat-Qt + shared backend + udev, skipping GTK launcher/icon/desktop/metainfo
            install_proc = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--qt-only", "add-prefix", prefix, "no-udev"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(install_proc.returncode, 0, install_proc.stderr)
            self.assertTrue((base / "usr/bin/boxflat-qt").is_file())
            self.assertTrue((base / "usr/share/boxflat/entrypoint.py").is_file())
            self.assertTrue((base / "usr/share/boxflat/boxflat/ui_qt/app.py").is_file())
            self.assertTrue((base / "usr/share/boxflat/icons-qt/scalable/apps/boxflat-qt.svg").is_file())
            self.assertTrue((base / "usr/share/icons/hicolor/scalable/apps/boxflat-qt.svg").is_file())
            self.assertTrue((base / "usr/share/applications/io.github.sexol123.boxflat-qt.desktop").is_file())
            self.assertTrue((base / "usr/lib/udev/rules.d/99-boxflat.rules").is_file())

            self.assertFalse((base / "usr/bin/boxflat").exists())
            self.assertFalse((base / "usr/share/applications/io.github.lawstorant.boxflat.desktop").exists())
            self.assertFalse((base / "usr/share/icons/hicolor/scalable/apps/io.github.lawstorant.boxflat.svg").exists())
            self.assertFalse((base / "usr/share/metainfo/io.github.lawstorant.boxflat.metainfo.xml").exists())

            # 2. --qt-only remove cleans everything when GTK boxflat is not installed
            remove_proc = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "--qt-only", "add-prefix", prefix, "remove"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(remove_proc.returncode, 0, remove_proc.stderr)
            self.assertFalse((base / "usr/bin/boxflat-qt").exists())
            self.assertFalse((base / "usr/share/boxflat").exists())
            self.assertFalse((base / "usr/share/applications/io.github.sexol123.boxflat-qt.desktop").exists())
            self.assertFalse((base / "usr/share/icons/hicolor/scalable/apps/boxflat-qt.svg").exists())
            self.assertFalse((base / "usr/lib/udev/rules.d/99-boxflat.rules").exists())

            # 3. When both GTK and Qt are installed, --qt-only remove keeps GTK intact
            full_proc = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "add-prefix", prefix, "no-udev"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(full_proc.returncode, 0, full_proc.stderr)
            qt_only_remove = subprocess.run(
                ["bash", str(ROOT / "install.sh"), "add-prefix", prefix, "remove", "--qt-only"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            self.assertEqual(qt_only_remove.returncode, 0, qt_only_remove.stderr)
            self.assertFalse((base / "usr/bin/boxflat-qt").exists())
            self.assertFalse((base / "usr/share/applications/io.github.sexol123.boxflat-qt.desktop").exists())
            self.assertFalse((base / "usr/share/icons/hicolor/scalable/apps/boxflat-qt.svg").exists())
            self.assertTrue((base / "usr/bin/boxflat").is_file())
            self.assertTrue((base / "usr/share/boxflat/entrypoint.py").is_file())
            self.assertTrue((base / "usr/share/applications/io.github.lawstorant.boxflat.desktop").is_file())

    def test_tray_menu_shows_presets_submenu_and_tracks_active_preset(self):
        with tempfile.TemporaryDirectory() as cfg:
            app = MyApp(
                DATA_PATH,
                cfg,
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
            )
            try:
                presets_dir = Path(cfg) / "presets"
                (presets_dir / "ACC GT3.yml").write_text(
                    "BoxflatPresetVersion: '1'\nbase:\n  limit: 450\n",
                    encoding="utf-8",
                )

                app._build_tray_menu()
                # Single dynamic window toggle item switches between Show Window and Hide Window
                self.assertEqual(app._tray_toggle_action.text(), "Show Window")
                app.on_activate()
                self.assertEqual(app._tray_toggle_action.text(), "Hide Window")
                app.hide_window()
                self.assertEqual(app._tray_toggle_action.text(), "Show Window")
                app.show_window()
                self.assertEqual(app._tray_toggle_action.text(), "Hide Window")
                # Toggling a minimized window restores it instead of hiding it
                from PyQt6.QtCore import Qt
                app._window.setWindowState(Qt.WindowState.WindowMinimized)
                app.toggle_window()
                self.assertTrue(app._window.isVisible())
                self.assertFalse(app._window.isMinimized())
                app.hide_window()

                # Connection status starts Disconnected and transitions cleanly:
                # Disconnected (gray) -> Connecting... (yellow during initial probe) -> Connected (green)
                self.assertEqual(format_connection_status("disconnected"), "Disconnected")
                self.assertEqual(format_connection_status("connecting"), "Connecting...")
                self.assertEqual(format_connection_status("connected"), "Connected")
                def _status_dot_hex() -> str:
                    img = app._tray_status_action.icon().pixmap(16, 16).toImage()
                    return img.pixelColor(8, 8).name().lower()

                self.assertEqual(app._tray_status_action.text(), "Disconnected")
                self.assertTrue(app._tray_status_action.isEnabled())
                self.assertEqual(_status_dot_hex(), "#8c8c8c")

                app._panels["Base"].active(1)
                self.assertEqual(app.get_connection_state(), "connected")
                self.assertEqual(app._tray_status_action.text(), "Connected")
                self.assertEqual(_status_dot_hex(), "#2ecc71")

                app._panels["Pedals"].active(1)
                self.assertEqual(app._tray_status_action.text(), "Connected")

                app._panels["Base"].active(-1)
                app._panels["Pedals"].active(-1)
                self.assertEqual(app.get_connection_state(), "disconnected")
                self.assertEqual(app._tray_status_action.text(), "Disconnected")
                self.assertEqual(_status_dot_hex(), "#8c8c8c")

                # USB serial device attached -> yellow Connecting... until initial probe finishes
                from boxflat.connection_manager import MozaSerialDevice
                app._cm._initial_probe_done = False
                app._cm._serial_devices = {"base": MozaSerialDevice("base", "/dev/null")}
                app._cm._dispatch("device-connected", "base")
                self.assertEqual(app.get_connection_state(), "connecting")
                self.assertEqual(app._tray_status_action.text(), "Connecting...")
                self.assertEqual(_status_dot_hex(), "#f1c40f")

                # Once initial probe completes and panels activate -> green Connected
                app._panels["Wheel Old"].active(1)
                app._panels["Pedals"].active(1)
                self.assertEqual(app.get_connected_devices(), ["Base", "Wheel Old", "Pedals"])
                app._cm._initial_probe_done = True
                app._cm._dispatch("device-probe-done")
                self.assertEqual(app.get_connection_state(), "connected")
                self.assertEqual(app._tray_status_action.text(), "Connected")
                self.assertEqual(_status_dot_hex(), "#2ecc71")

                app._panels["Wheel Old"].active(-2)
                app._panels["Pedals"].active(-2)
                app._cm._serial_devices = {}
                app._cm._initial_probe_done = False
                app._cm._dispatch("device-disconnected", "base")
                self.assertEqual(app.get_connection_state(), "disconnected")
                self.assertEqual(app._tray_status_action.text(), "Disconnected")

                # Receiving base-limit immediately re-enables the Wheelbase card on Home
                home_panel = app._panels["Home"]
                home_panel._wheelbase_group.set_active(-1)
                self.assertFalse(home_panel._wheelbase_group.isEnabled())
                home_panel._get_rotation_limit(720)
                self.assertTrue(home_panel._wheelbase_group.isEnabled())

                self.assertTrue(app._tray_presets_action.isVisible())
                actions = app._tray_presets_menu.actions()
                self.assertEqual([a.text() for a in actions], ["ACC GT3", "Default", "Moza R3 - ETS2"])
                self.assertTrue(all(a.isCheckable() for a in actions))
                # Bundled Default preset is automatically marked active initially
                initial_checked = [a.text() for a in actions if a.isChecked()]
                self.assertEqual(initial_checked, ["Default"])

                # Activating a preset via tray marks it active and checked
                app.activate_preset("Moza R3 - ETS2")
                self.assertEqual(app._active_preset, "Moza R3 - ETS2")
                checked = [a.text() for a in app._tray_presets_menu.actions() if a.isChecked()]
                self.assertEqual(checked, ["Moza R3 - ETS2"])

                # Loading another preset from the panel updates the tray checkmark too
                app._panels["Presets"]._load_preset("ACC GT3.yml")
                checked = [a.text() for a in app._tray_presets_menu.actions() if a.isChecked()]
                self.assertEqual(checked, ["ACC GT3"])

                # Removing all presets hides the Presets submenu cleanly
                for f in presets_dir.glob("*.yml"):
                    f.unlink()
                app._panels["Presets"].list_presets()
                self.assertFalse(app._tray_presets_action.isVisible())
                self.assertIsNone(app._active_preset)

                # Teardown clears tray menu and status action cleanly
                app._teardown_tray()
                self.assertIsNone(app._tray_menu)
                self.assertIsNone(app._tray_status_action)
            finally:
                app._shutdown()

    def test_single_instance_blocks_duplicate_launch(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = str(Path(tmpdir) / "cfg")
            sock = str(Path(tmpdir) / "boxflat.sock")
            first = MyApp(
                DATA_PATH,
                cfg,
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
                single_instance=True,
                instance_socket=sock,
            )
            try:
                self.assertFalse(first._already_running)
                second = MyApp(
                    DATA_PATH,
                    cfg,
                    dry_run=True,
                    custom=False,
                    autostart=False,
                    demo=False,
                    enable_tray=False,
                    single_instance=True,
                    instance_socket=sock,
                )
                self.assertTrue(second._already_running)
                self.assertEqual(second.run(), 0)
            finally:
                first._shutdown()
                self.assertFalse(Path(sock).exists())

    def test_qt_autostart_replaces_conflicting_gtk_autostart(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fake_home = Path(tmpdir) / "home"
            autostart_dir = fake_home / ".config" / "autostart"
            autostart_dir.mkdir(parents=True)
            gtk_entry = autostart_dir / "boxflat.desktop"
            qt_entry = autostart_dir / "boxflat-qt.desktop"
            gtk_entry.write_text("[Desktop Entry]\nExec=boxflat --autostart\n", encoding="utf-8")

            prev_home = os.environ.get("HOME")
            os.environ["HOME"] = str(fake_home)
            try:
                app = MyApp(
                    DATA_PATH,
                    str(Path(tmpdir) / "cfg"),
                    dry_run=True,
                    custom=False,
                    autostart=False,
                    demo=False,
                    enable_tray=False,
                )
                try:
                    other = app._panels["Other"]
                    other._autostart_native(True)
                    self.assertTrue(qt_entry.is_file())
                    self.assertFalse(gtk_entry.exists())
                    self.assertIn("boxflat-qt --autostart", qt_entry.read_text(encoding="utf-8"))

                    other._autostart_native(False)
                    self.assertFalse(qt_entry.exists())
                finally:
                    app._shutdown()
            finally:
                if prev_home is None:
                    os.environ.pop("HOME", None)
                else:
                    os.environ["HOME"] = prev_home

    def test_quit_does_not_emit_background_notification_and_stops_observer(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app = MyApp(
                DATA_PATH,
                tmpdir,
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
            )
            try:
                app._settings.write_setting(1, "background")
                app._settings.write_setting(0, "background-notified")
                sent = []
                app.send_notification = lambda tag, n: sent.append((tag, n.title))  # type: ignore[method-assign]

                app.on_activate()
                app.quit()

                self.assertEqual(sent, [])
                self.assertTrue(app._panels["Presets"]._observer._shutdown.is_set())
            finally:
                app._shutdown()

    def test_closing_window_exits_when_background_mode_is_disabled(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app = MyApp(
                DATA_PATH,
                tmpdir,
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
            )
            try:
                win = app.on_activate()
                self.assertIsNotNone(win)
                self.assertTrue(app._held.is_set())

                # Toggle the real "Run in the background" switch off, then close
                # the window as the title-bar close button does.
                other = app._panels["Other"]
                background_row = next(
                    row
                    for group in other._groups
                    for row in group._rows
                    if getattr(row, "get_title", lambda: "")() == "Run in the background"
                )
                background_row._switch.setChecked(False)
                self._drain(app)
                self.assertEqual(app._settings.read_setting("background"), 0)
                self.assertFalse(app._held.is_set())

                win.close()
                self._drain(app)
                self.assertTrue(app._quitting)
                self.assertTrue(app._is_shut_down)
            finally:
                app._shutdown()

    def test_closing_window_keeps_running_when_background_mode_is_enabled(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            app = MyApp(
                DATA_PATH,
                tmpdir,
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
            )
            try:
                app._settings.write_setting(1, "background")
                app._settings.write_setting(1, "background-notified")
                win = app.on_activate()
                self.assertIsNotNone(win)
                win.close()
                self._drain(app)
                self.assertFalse(app._is_shut_down)
                self.assertFalse(app._quitting)
            finally:
                app._shutdown()

    @staticmethod
    def _drain(app) -> None:
        for _ in range(10):
            app._qt_app.processEvents()

    def test_preset_save_worker_marshals_list_presets_to_gui_thread(self):
        import time
        from PyQt6.QtWidgets import QApplication

        with tempfile.TemporaryDirectory() as tmpdir:
            app = MyApp(
                DATA_PATH,
                tmpdir,
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
            )
            try:
                presets = app._panels["Presets"]
                presets._name_row.set_text("My Saved Preset")
                # Uncheck all device includes so save finishes immediately without serial hardware
                presets._includes = {}
                presets._save_preset()

                deadline = time.monotonic() + 3.0
                target = Path(tmpdir) / "presets" / "My Saved Preset.yml"
                while time.monotonic() < deadline and not target.is_file():
                    QApplication.processEvents()
                    time.sleep(0.02)

                # Pump queued invoke_main events from worker thread onto GUI thread
                for _ in range(10):
                    QApplication.processEvents()
                    time.sleep(0.01)

                self.assertTrue(target.is_file())
                titles = [
                    r.get_title()
                    for r in presets._presets_list_group._rows
                    if hasattr(r, "get_title")
                ]
                self.assertIn("My Saved Preset", titles)
            finally:
                app._shutdown()


if __name__ == "__main__":
    unittest.main()
