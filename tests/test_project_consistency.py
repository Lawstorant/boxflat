import configparser
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import tools.check_project as check_project


ROOT = Path(__file__).resolve().parents[1]


class TestProjectConsistency(unittest.TestCase):
    def test_required_files_exist(self):
        self.assertEqual(check_project.check_required_files(), [])

    def test_version_sync_between_data_and_metainfo(self):
        self.assertEqual(check_project.check_version_sync(), [])

    def test_shell_scripts_have_valid_syntax(self):
        self.assertEqual(check_project.check_shell_scripts(), [])

    def test_core_backend_and_pure_panels_have_no_direct_ui_imports(self):
        self.assertEqual(check_project.check_architecture_purity(), [])

    def test_yaml_data_files_are_valid(self):
        self.assertEqual(check_project.check_yaml_data(), [])

    def test_desktop_entry_contains_expected_fields(self):
        desktop_path = ROOT / "io.github.lawstorant.boxflat.desktop"
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(desktop_path, encoding="utf-8")

        self.assertIn("Desktop Entry", parser)
        entry = parser["Desktop Entry"]
        self.assertEqual(entry.get("Type"), "Application")
        self.assertEqual(entry.get("Name"), "Boxflat")
        self.assertEqual(entry.get("Exec"), "boxflat")
        self.assertEqual(entry.get("Icon"), "io.github.lawstorant.boxflat")
        self.assertEqual(entry.get("StartupWMClass"), "io.github.lawstorant.boxflat")

    def test_qt_desktop_entry_and_autostart_contain_expected_fields(self):
        from boxflat.ui_qt.branding import APP_NAME, QT_APP_ID

        qt_desktop = ROOT / f"{QT_APP_ID}.desktop"
        self.assertTrue(qt_desktop.is_file(), f"Missing {qt_desktop.name}")
        self.assertTrue(qt_desktop.stat().st_mode & 0o111, f"{qt_desktop.name} must be executable")
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(qt_desktop, encoding="utf-8")

        self.assertIn("Desktop Entry", parser)
        entry = parser["Desktop Entry"]
        self.assertEqual(entry.get("Type"), "Application")
        self.assertEqual(entry.get("Name"), APP_NAME)
        self.assertEqual(entry.get("Exec"), "boxflat-qt")
        self.assertEqual(entry.get("Icon"), "boxflat-qt")
        self.assertEqual(entry.get("StartupWMClass"), QT_APP_ID)
        self.assertIn("Qt", entry.get("Categories", ""))
        self.assertIn("KDE", entry.get("Categories", ""))

        qt_autostart = ROOT / "data" / "autostart-qt.desktop"
        auto_parser = configparser.ConfigParser(interpolation=None)
        auto_parser.read(qt_autostart, encoding="utf-8")
        self.assertEqual(auto_parser["Desktop Entry"].get("Name"), APP_NAME)
        self.assertEqual(auto_parser["Desktop Entry"].get("Icon"), "boxflat-qt")
        self.assertEqual(auto_parser["Desktop Entry"].get("Exec"), "boxflat-qt --autostart")

    def test_boxflat_qt_wrapper_is_executable_and_passes_ui_qt(self):
        script = ROOT / "boxflat-qt.sh"
        self.assertTrue(script.is_file())
        self.assertTrue(script.stat().st_mode & 0o111, "boxflat-qt.sh must be executable")
        content = script.read_text(encoding="utf-8")
        self.assertIn("--ui qt", content)

    def test_autostart_desktop_entry_contains_autostart_flag(self):
        autostart_path = ROOT / "data" / "autostart.desktop"
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(autostart_path, encoding="utf-8")

        self.assertIn("Desktop Entry", parser)
        self.assertIn("--autostart", parser["Desktop Entry"].get("Exec", ""))

    def test_udev_rules_include_moza_vid_and_uinput(self):
        rules = (ROOT / "udev" / "99-boxflat.rules").read_text(encoding="utf-8")
        self.assertIn('ATTRS{idVendor}=="346e"', rules)
        self.assertIn("ttyACM*", rules)
        self.assertIn('KERNEL=="uinput"', rules)

    def test_metainfo_id_matches_desktop_launchable(self):
        tree = ET.parse(ROOT / "io.github.lawstorant.boxflat.metainfo.xml")
        root = tree.getroot()
        app_id = root.findtext("id")
        launchable = root.findtext("launchable")
        self.assertEqual(app_id, "io.github.lawstorant.boxflat")
        self.assertEqual(launchable, f"{app_id}.desktop")

    def test_tracked_urls_use_https(self):
        url_count, errors = check_project.audit_urls()
        self.assertGreater(url_count, 0)
        self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
