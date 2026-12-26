import os
import tempfile
import threading
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QThread
from PyQt6.QtGui import QColor, QIcon, QPalette

from boxflat.ui_qt.runtime import (
    Notification,
    NotificationPriority,
    PANEL_ICONS,
    app_icon,
    build_kde_stylesheet,
    configure_icon_theme,
    ensure_qapplication,
    find_installed_icon_theme,
    invoke_main,
    is_kde_desktop,
    kde_icon,
    panel_icon,
    pango_to_qt_html,
    resolve_ui_backend,
)


ROOT = Path(__file__).resolve().parents[1]


class TestQtRuntime(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt_app = ensure_qapplication([])

    def test_is_kde_desktop_detection(self):
        self.assertTrue(is_kde_desktop({"XDG_CURRENT_DESKTOP": "KDE"}))
        self.assertTrue(is_kde_desktop({"DESKTOP_SESSION": "plasma"}))
        self.assertTrue(is_kde_desktop({"KDE_FULL_SESSION": "true"}))
        self.assertFalse(is_kde_desktop({"XDG_CURRENT_DESKTOP": "GNOME"}))
        self.assertFalse(is_kde_desktop({}))

    def test_resolve_ui_backend_precedence(self):
        self.assertEqual(resolve_ui_backend("qt", env={"BOXFLAT_UI": "gtk"}), "qt")
        self.assertEqual(resolve_ui_backend("gtk", env={"BOXFLAT_UI": "qt"}), "gtk")
        self.assertEqual(resolve_ui_backend("auto", env={"BOXFLAT_UI": "qt"}), "qt")
        self.assertEqual(resolve_ui_backend("auto", env={"BOXFLAT_UI": "gtk"}), "gtk")

        # Auto-detection: KDE prefers Qt when Qt is available
        self.assertEqual(
            resolve_ui_backend("auto", env={"XDG_CURRENT_DESKTOP": "KDE"}, qt_available=True, gtk_available=True),
            "qt",
        )
        # Non-KDE prefers GTK when both exist, or Qt when GTK is absent
        self.assertEqual(
            resolve_ui_backend("auto", env={"XDG_CURRENT_DESKTOP": "GNOME"}, qt_available=True, gtk_available=True),
            "gtk",
        )
        self.assertEqual(
            resolve_ui_backend("auto", env={"XDG_CURRENT_DESKTOP": "GNOME"}, qt_available=True, gtk_available=False),
            "qt",
        )
        # Original boxflat default ('gtk') stays GTK even on KDE Plasma unless overridden
        self.assertEqual(
            resolve_ui_backend("gtk", env={"XDG_CURRENT_DESKTOP": "KDE"}, qt_available=True, gtk_available=True),
            "gtk",
        )

    def test_pango_to_qt_html_converts_real_udev_warning_files(self):
        install_raw = (ROOT / "data" / "udev-warning-install.txt").read_text(encoding="utf-8")
        install_html = pango_to_qt_html(install_raw)
        self.assertIn("<code>/dev/ttyACM*</code>", install_html)
        self.assertNotIn("bgcolor", install_html)
        self.assertNotIn("<tt>", install_html)
        self.assertIn("<p>", install_html)

        guide_raw = (ROOT / "data" / "udev-warning-guide.txt").read_text(encoding="utf-8")
        guide_html = pango_to_qt_html(guide_raw)
        self.assertIn("<code>pkexec</code>", guide_html)
        self.assertNotIn("bgcolor", guide_html)
        self.assertNotIn("<span", guide_html)

    def test_invoke_main_marshals_worker_thread_callback_to_gui_thread(self):
        done = threading.Event()
        result: dict[str, object] = {}

        def callback(val: int) -> None:
            result["value"] = val
            result["is_main_thread"] = QThread.currentThread() == self.qt_app.thread()
            done.set()

        worker = threading.Thread(target=lambda: invoke_main(callback, 123), daemon=True)
        worker.start()
        worker.join(timeout=2.0)

        for _ in range(50):
            self.qt_app.processEvents()
            if done.is_set():
                break

        self.assertTrue(done.is_set(), "Queued main-thread callback did not execute")
        self.assertEqual(result.get("value"), 123)
        self.assertTrue(result.get("is_main_thread"))

    def test_build_kde_stylesheet_adapts_to_light_and_dark_palettes(self):
        light = QPalette()
        light.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
        light.setColor(QPalette.ColorRole.Highlight, QColor("#3daee9"))
        light_css = build_kde_stylesheet(light)
        self.assertIn("#ffffff", light_css)
        self.assertIn("#3daee9", light_css)

        dark = QPalette()
        dark.setColor(QPalette.ColorRole.Base, QColor("#1b1e20"))
        dark.setColor(QPalette.ColorRole.Highlight, QColor("#2980b9"))
        dark_css = build_kde_stylesheet(dark)
        self.assertIn("#1b1e20", dark_css)
        self.assertIn("#2980b9", dark_css)
        self.assertIn('[boxflatRole="suggested"]:disabled', dark_css)
        self.assertIn("QLabel#BoxflatSubtitle:disabled", dark_css)
        self.assertIn("outline: none;", dark_css)

    def test_icons_and_notification_shim(self):
        from boxflat.ui_qt.runtime import status_dot_icon

        for state, expected_rgb in (
            ("connected", (0x2E, 0xCC, 0x71)),
            ("connecting", (0xF1, 0xC4, 0x0F)),
            ("disconnected", (0x8C, 0x8C, 0x8C)),
        ):
            dot_img = status_dot_icon(state, 16).pixmap(16, 16).toImage()
            center = dot_img.pixelColor(8, 8)
            self.assertEqual((center.red(), center.green(), center.blue()), expected_rgb)

        icon = app_icon(str(ROOT / "data"))
        self.assertFalse(icon.isNull())
        # Verify the blue Boxflat-Qt icon renders to a non-empty pixmap with blue dominance
        pix = icon.pixmap(64, 64)
        self.assertFalse(pix.isNull())
        img = pix.toImage()
        sample = img.pixelColor(16, 16)
        self.assertGreater(sample.blue(), sample.red(), "Qt icon background should be blue-toned")
        self.assertFalse(kde_icon("go-next-symbolic").isNull())
        self.assertFalse(panel_icon("Home").isNull())

        # Every panel uses a unique primary icon name so sidebar entries stay distinct
        primary_icons = [names[0] for names in PANEL_ICONS.values()]
        self.assertEqual(len(primary_icons), len(set(primary_icons)))

        notif = Notification()
        notif.set_title("Preset loaded")
        notif.set_body("ACC GT3")
        notif.set_priority(NotificationPriority.NORMAL)
        self.assertEqual(notif.title, "Preset loaded")
        self.assertEqual(notif.body, "ACC GT3")
        self.assertEqual(notif.priority, NotificationPriority.NORMAL)

    def test_icon_theme_fallback_picks_installed_theme_and_survives_missing_theme(self):
        orig_theme = QIcon.themeName()
        orig_fallback = QIcon.fallbackThemeName()
        try:
            with tempfile.TemporaryDirectory() as tmpdir:
                breeze_dark = Path(tmpdir) / "breeze-dark"
                breeze_dark.mkdir()
                (breeze_dark / "index.theme").write_text("[Icon Theme]\nName=Breeze Dark\n", encoding="utf-8")

                breeze = Path(tmpdir) / "breeze"
                breeze.mkdir()
                (breeze / "index.theme").write_text("[Icon Theme]\nName=Breeze\n", encoding="utf-8")

                # Missing theme triggers fallback to installed theme matching palette brightness
                QIcon.setThemeName("AdwaitaLegacy")
                dark_pal = QPalette()
                dark_pal.setColor(QPalette.ColorRole.Window, QColor("#202020"))
                cur, fb = configure_icon_theme(dark_pal, search_paths=[tmpdir])
                self.assertEqual(cur, "breeze-dark")
                self.assertEqual(fb, "breeze-dark")

                QIcon.setThemeName("NonExistentTheme")
                light_pal = QPalette()
                light_pal.setColor(QPalette.ColorRole.Window, QColor("#f5f5f5"))
                cur, fb = configure_icon_theme(light_pal, search_paths=[tmpdir])
                self.assertEqual(cur, "breeze")
                self.assertEqual(fb, "breeze")

                # Even with empty theme search, kde_icon falls back to Qt standard icons
                self.assertEqual(find_installed_icon_theme(("AdwaitaLegacy",), search_paths=[tmpdir]), "")
                QIcon.setThemeName("NonExistentTheme")
                QIcon.setFallbackThemeName("NonExistentTheme")
                self.assertFalse(kde_icon("go-next-symbolic").isNull())
                self.assertFalse(kde_icon("document-save-symbolic").isNull())
        finally:
            QIcon.setThemeName(orig_theme)
            QIcon.setFallbackThemeName(orig_fallback)


    def test_entrypoint_cli_routing_and_gtk_conflict_guard(self):
        import subprocess
        import sys
        from unittest import mock

        repo_root = Path(__file__).resolve().parents[1]
        help_res = subprocess.run(
            [sys.executable, str(repo_root / "entrypoint.py"), "--help"],
            capture_output=True,
            text=True,
            cwd=str(repo_root),
        )
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("--ui", help_res.stdout)
        self.assertIn("--demo", help_res.stdout)

        import entrypoint

        # 1. --ui qt routes to Qt MyApp with QT_APP_ID and single_instance=True
        fake_qt_instance = mock.MagicMock()
        fake_qt_instance.run.return_value = 0
        with (
            mock.patch.object(sys, "argv", ["entrypoint.py", "--local", "--ui", "qt", "--dry-run"]),
            mock.patch("boxflat.ui_qt.app.MyApp", return_value=fake_qt_instance) as mock_qt_app,
        ):
            rc = entrypoint.main()
            self.assertEqual(rc, 0)
            mock_qt_app.assert_called_once()
            kwargs = mock_qt_app.call_args.kwargs
            self.assertTrue(kwargs["single_instance"])
            self.assertEqual(kwargs["application_id"], "io.github.sexol123.boxflat-qt")

        # 2. Default GTK mode checks resolve_gtk_launch_conflict and aborts cleanly (rc=0) if blocked
        with (
            mock.patch.object(sys, "argv", ["entrypoint.py", "--local", "--ui", "gtk", "--autostart"]),
            mock.patch("boxflat.ui_qt.conflicts.resolve_gtk_launch_conflict", return_value=False) as mock_guard,
        ):
            rc = entrypoint.main()
            self.assertEqual(rc, 0)
            mock_guard.assert_called_once()
            self.assertTrue(mock_guard.call_args.kwargs["autostart"])


if __name__ == "__main__":
    unittest.main()
