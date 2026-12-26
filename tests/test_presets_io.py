import os
import tempfile
import unittest
from pathlib import Path

import yaml

from boxflat.preset_handler import MozaDevicePresetSettings
from boxflat.ui_qt.presets_io import (
    import_preset_file,
    list_preset_names,
    seed_bundled_presets,
    validate_preset_file,
)


ROOT = Path(__file__).resolve().parents[1]
BUNDLED_DEFAULT = ROOT / "data" / "presets" / "Default.yml"
BUNDLED_ETS2 = ROOT / "data" / "presets" / "Moza R3 - ETS2.yml"


class TestPresetsIO(unittest.TestCase):
    def test_bundled_default_preset_schema_and_values(self):
        data = validate_preset_file(BUNDLED_DEFAULT)
        self.assertEqual(data["BoxflatPresetVersion"], "1")
        self.assertTrue(data["is-default"])
        self.assertEqual(data["linked-process"], "")
        self.assertEqual(data["base"]["limit"], 450)
        self.assertEqual(data["base"]["max-angle"], 450)

        valid_base = {s.split("-", 1)[1] for s in MozaDevicePresetSettings["base"]}
        valid_main = {s.split("-", 1)[1] for s in MozaDevicePresetSettings["main"]}
        valid_pedals = {s.split("-", 1)[1] for s in MozaDevicePresetSettings["pedals"]}
        self.assertTrue(set(data["base"].keys()).issubset(valid_base))
        self.assertTrue(set(data["main"].keys()).issubset(valid_main))
        self.assertTrue(set(data["pedals"].keys()).issubset(valid_pedals))

    def test_bundled_r3_ets2_preset_schema_and_values(self):
        data = validate_preset_file(BUNDLED_ETS2)
        self.assertEqual(data["BoxflatPresetVersion"], "1")
        self.assertEqual(data["linked-process"], "eurotrucks2")
        self.assertEqual(data["base"]["limit"], 720)
        self.assertEqual(data["base"]["max-angle"], 720)
        self.assertEqual(data["base"]["torque"], 100)

        # Every key inside base/main must be a known MozaDevicePresetSettings entry
        valid_base = {s.split("-", 1)[1] for s in MozaDevicePresetSettings["base"]}
        valid_main = {s.split("-", 1)[1] for s in MozaDevicePresetSettings["main"]}
        self.assertTrue(set(data["base"].keys()).issubset(valid_base))
        self.assertTrue(set(data["main"].keys()).issubset(valid_main))

    def test_seed_bundled_presets_copies_without_overwriting_user_changes(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            presets_dir = Path(tmpdir) / "presets"
            copied = seed_bundled_presets(ROOT / "data", presets_dir)
            self.assertIn("Default.yml", copied)
            self.assertIn("Moza R3 - ETS2.yml", copied)

            user_copy = presets_dir / "Moza R3 - ETS2.yml"
            self.assertTrue(user_copy.is_file())

            # Modify user copy and re-run seeding: must NOT overwrite user edits
            modified = yaml.safe_load(user_copy.read_text(encoding="utf-8"))
            modified["base"]["ffb-strength"] = 650
            user_copy.write_text(yaml.safe_dump(modified), encoding="utf-8")

            copied_again = seed_bundled_presets(ROOT / "data", presets_dir)
            self.assertEqual(copied_again, [])
            reloaded = yaml.safe_load(user_copy.read_text(encoding="utf-8"))
            self.assertEqual(reloaded["base"]["ffb-strength"], 650)

    def test_import_preset_file_validates_and_handles_collisions(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            src_dir = Path(tmpdir) / "src"
            dst_dir = Path(tmpdir) / "presets"
            src_dir.mkdir()

            valid_src = src_dir / "My R3 ETS2.yaml"
            valid_src.write_text(BUNDLED_ETS2.read_text(encoding="utf-8"), encoding="utf-8")

            first = import_preset_file(valid_src, dst_dir)
            self.assertEqual(first.name, "My R3 ETS2.yml")
            self.assertTrue(first.is_file())

            # Importing a second time with same name creates a non-destructive numbered copy
            second = import_preset_file(valid_src, dst_dir)
            self.assertEqual(second.name, "My R3 ETS2 (2).yml")
            self.assertTrue(second.is_file())

            # Invalid files raise ValueError
            bad_yaml = src_dir / "broken.yml"
            bad_yaml.write_text("not_a_preset: 123\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                import_preset_file(bad_yaml, dst_dir)

            empty_file = src_dir / "empty.yml"
            empty_file.write_text("", encoding="utf-8")
            with self.assertRaises(ValueError):
                import_preset_file(empty_file, dst_dir)

            with self.assertRaises(FileNotFoundError):
                import_preset_file(src_dir / "missing.yml", dst_dir)

    def test_list_preset_names_filters_and_sorts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = Path(tmpdir) / "nope"
            self.assertEqual(list_preset_names(missing), [])

            presets_dir = Path(tmpdir) / "presets"
            presets_dir.mkdir()
            self.assertEqual(list_preset_names(presets_dir), [])

            (presets_dir / "Zeta.yml").write_text("base: {}\n", encoding="utf-8")
            (presets_dir / "Alpha.yml").write_text("base: {}\n", encoding="utf-8")
            (presets_dir / "notes.txt").write_text("ignore me", encoding="utf-8")
            (presets_dir / "subdir").mkdir()

            self.assertEqual(list_preset_names(presets_dir), ["Alpha", "Zeta"])


if __name__ == "__main__":
    unittest.main()
