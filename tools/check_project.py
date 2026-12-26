#!/usr/bin/env python3
"""Project consistency, static audit, and test verification gate for Boxflat Qt/KDE.

Checks:
1. Version sync between ``data/version`` and ``io.github.lawstorant.boxflat.metainfo.xml``.
2. Shell script syntax checks (``boxflat.sh``, ``install.sh``).
3. Python syntax compilation for ``entrypoint.py``, ``boxflat/``, ``tools/``, ``tests/``.
4. Architectural purity (core backend has zero UI toolkit imports; pure panels have no direct GTK/Qt imports).
5. YAML validity of ``data/serial.yml`` and ``data/descriptions.yml``.
6. Hardcoded URL inventory verification.
7. Full automated test suite under ``tests/`` (with ``QT_QPA_PLATFORM=offscreen``).

Exit codes:
    0 - all checks and tests passed
    1 - one or more checks or tests failed
"""

from __future__ import annotations

import ast
import os
import py_compile
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]

CORE_BACKEND_FILES = [
    "boxflat/bitwise.py",
    "boxflat/connection_manager.py",
    "boxflat/curve.py",
    "boxflat/description_handler.py",
    "boxflat/generic.py",
    "boxflat/hid_handler.py",
    "boxflat/moza_command.py",
    "boxflat/preset_handler.py",
    "boxflat/process_handler.py",
    "boxflat/serial_handler.py",
    "boxflat/settings_handler.py",
    "boxflat/subscription.py",
]

PURE_PANEL_FILES = [
    "boxflat/panels/base.py",
    "boxflat/panels/dash.py",
    "boxflat/panels/handbrake.py",
    "boxflat/panels/h_pattern.py",
    "boxflat/panels/hub.py",
    "boxflat/panels/pedals.py",
    "boxflat/panels/sequential.py",
    "boxflat/panels/stalks.py",
    "boxflat/panels/wheel.py",
    "boxflat/panels/wheel_old.py",
]

FORBIDDEN_UI_ROOTS = {"gi", "PyQt6", "PySide6", "cairo"}

SHELL_SCRIPTS = [
    ("sh", "boxflat.sh"),
    ("sh", "boxflat-qt.sh"),
    ("bash", "install.sh"),
]

REQUIRED_FILES = [
    "entrypoint.py",
    "boxflat.sh",
    "boxflat-qt.sh",
    "install.sh",
    "requirements-qt.txt",
    "README-QT.md",
    "data/version",
    "data/serial.yml",
    "data/descriptions.yml",
    "data/presets/Default.yml",
    "data/presets/Moza R3 - ETS2.yml",
    "data/autostart.desktop",
    "data/autostart-qt.desktop",
    "data/udev-warning-install.txt",
    "data/udev-warning-guide.txt",
    "io.github.lawstorant.boxflat.desktop",
    "io.github.sexol123.boxflat-qt.desktop",
    "io.github.lawstorant.boxflat.metainfo.xml",
    "icons/scalable/apps/io.github.lawstorant.boxflat.svg",
    "icons-qt/scalable/apps/boxflat-qt.svg",
    "udev/99-boxflat.rules",
    "boxflat/ui_qt/__init__.py",
    "boxflat/ui_qt/branding.py",
    "boxflat/ui_qt/conflicts.py",
    "boxflat/ui_qt/connection.py",
    "boxflat/ui_qt/presets_io.py",
    "boxflat/ui_qt/runtime.py",
    "boxflat/ui_qt/single_instance.py",
    "boxflat/ui_qt/widgets.py",
    "boxflat/ui_qt/settings_panel.py",
    "boxflat/ui_qt/app.py",
    ".agents/skills/boxflat-qt-workflow/SKILL.md",
    "AGENTS.md",
]

URL_SCAN_FILES = [
    "boxflat/app.py",
    "boxflat/ui_qt/app.py",
    "boxflat/ui_qt/branding.py",
    "boxflat/panels/home.py",
    "boxflat/panels/others.py",
    "io.github.lawstorant.boxflat.metainfo.xml",
    "README.md",
    "README-QT.md",
]

URL_PATTERN = re.compile(r"https?://[^\s\"'<>)]+")


def imported_root_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def check_required_files() -> list[str]:
    errors: list[str] = []
    for rel in REQUIRED_FILES:
        if not (ROOT / rel).is_file():
            errors.append(f"Missing required file: {rel}")
    return errors


def check_version_sync() -> list[str]:
    errors: list[str] = []
    version_file = ROOT / "data" / "version"
    metainfo_file = ROOT / "io.github.lawstorant.boxflat.metainfo.xml"

    version = version_file.read_text(encoding="utf-8").strip()
    if not re.match(r"^v\d+\.\d+\.\d+(?:[-+][A-Za-z0-9._-]+)?$", version):
        errors.append(f"Unexpected version format in data/version: {version!r}")

    tree = ET.parse(metainfo_file)
    releases = tree.getroot().findall("./releases/release")
    if not releases:
        errors.append("No <release> entries found in metainfo.xml")
    else:
        top_release = releases[0].attrib.get("version", "").strip()
        if top_release != version:
            errors.append(
                f"Version mismatch: data/version={version!r} vs metainfo.xml top release={top_release!r}"
            )
    return errors


def check_shell_scripts() -> list[str]:
    errors: list[str] = []
    for shell, rel in SHELL_SCRIPTS:
        script_path = ROOT / rel
        proc = subprocess.run(
            [shell, "-n", str(script_path)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            errors.append(f"Shell syntax error in {rel}: {proc.stderr.strip()}")
    return errors


def check_python_syntax() -> list[str]:
    errors: list[str] = []
    py_files: list[Path] = [ROOT / "entrypoint.py"]
    for folder in ("boxflat", "tools", "tests"):
        folder_path = ROOT / folder
        if folder_path.exists():
            py_files.extend(sorted(folder_path.rglob("*.py")))

    for path in py_files:
        try:
            py_compile.compile(str(path), doraise=True)
        except py_compile.PyCompileError as exc:
            errors.append(f"Python syntax error in {path.relative_to(ROOT)}: {exc}")
    return errors


def check_architecture_purity() -> list[str]:
    errors: list[str] = []
    for rel in CORE_BACKEND_FILES:
        path = ROOT / rel
        bad = imported_root_modules(path) & FORBIDDEN_UI_ROOTS
        if bad:
            errors.append(f"Core backend module {rel} imports forbidden UI toolkit(s): {sorted(bad)}")

    for rel in PURE_PANEL_FILES:
        path = ROOT / rel
        bad = imported_root_modules(path) & FORBIDDEN_UI_ROOTS
        if bad:
            errors.append(f"Pure panel {rel} imports direct UI toolkit(s): {sorted(bad)}")
    return errors


def check_yaml_data() -> list[str]:
    errors: list[str] = []
    yaml_targets = ["data/serial.yml", "data/descriptions.yml"]
    presets_dir = ROOT / "data" / "presets"
    if presets_dir.is_dir():
        yaml_targets.extend(
            str(p.relative_to(ROOT)) for p in sorted(presets_dir.glob("*.yml"))
        )
    for rel in yaml_targets:
        path = ROOT / rel
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not data:
                errors.append(f"YAML file {rel} did not parse to a non-empty mapping")
        except Exception as exc:
            errors.append(f"Invalid YAML in {rel}: {exc}")
    return errors


def check_qt_security() -> list[str]:
    """Static AST security audit for our Qt/KDE layer (boxflat/ui_qt/)."""
    errors: list[str] = []
    forbidden_calls = {"eval", "exec"}
    qt_dir = ROOT / "boxflat" / "ui_qt"
    for path in sorted(qt_dir.glob("*.py")):
        rel = path.relative_to(ROOT)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name) and node.func.id in forbidden_calls:
                    errors.append(f"Forbidden call {node.func.id}() in {rel}:{node.lineno}")
                elif isinstance(node.func, ast.Attribute):
                    if node.func.attr == "load" and isinstance(node.func.value, ast.Name) and node.func.value.id == "yaml":
                        errors.append(f"Unsafe yaml.load() (use yaml.safe_load) in {rel}:{node.lineno}")
                    if node.func.attr == "loads" and isinstance(node.func.value, ast.Name) and node.func.value.id == "pickle":
                        errors.append(f"Unsafe pickle.loads() in {rel}:{node.lineno}")
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            errors.append(f"Unsafe shell=True in {rel}:{node.lineno}")
    return errors


def check_bundled_presets_against_serial() -> list[str]:
    """Ensure every command in bundled presets exists and is writable in data/serial.yml."""
    errors: list[str] = []
    serial_data = yaml.safe_load((ROOT / "data" / "serial.yml").read_text(encoding="utf-8"))
    commands = serial_data.get("commands", {})
    meta_keys = {"BoxflatPresetVersion", "linked-process", "is-default", "hpattern", "stalks"}
    presets_dir = ROOT / "data" / "presets"
    if not presets_dir.is_dir():
        return errors

    for preset_file in sorted(presets_dir.glob("*.yml")):
        pdata = yaml.safe_load(preset_file.read_text(encoding="utf-8"))
        if not isinstance(pdata, dict):
            continue
        for section, values in pdata.items():
            if section in meta_keys:
                continue
            if section not in commands:
                errors.append(f"Unknown section '{section}' in {preset_file.name}")
                continue
            if not isinstance(values, dict):
                errors.append(f"Section '{section}' in {preset_file.name} must be a mapping")
                continue
            for cmd_key in values:
                if cmd_key not in commands[section]:
                    errors.append(f"Unknown command '{section}-{cmd_key}' in {preset_file.name}")
                elif int(commands[section][cmd_key].get("write", -1)) == -1:
                    errors.append(f"Non-writable command '{section}-{cmd_key}' in {preset_file.name}")
    return errors


def audit_urls() -> tuple[int, list[str]]:
    errors: list[str] = []
    total_urls = 0
    for rel in URL_SCAN_FILES:
        path = ROOT / rel
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        urls = URL_PATTERN.findall(text)
        total_urls += len(urls)
        for url in urls:
            if not url.startswith("https://"):
                errors.append(f"Non-HTTPS URL in {rel}: {url}")
    return total_urls, errors


def run_tests() -> list[str]:
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=str(ROOT),
        env=env,
    )
    if proc.returncode != 0:
        return [f"Unit test suite failed with exit code {proc.returncode}"]
    return []


def main() -> int:
    all_errors: list[str] = []

    checks = [
        ("Required files", check_required_files),
        ("Version sync", check_version_sync),
        ("Shell scripts syntax", check_shell_scripts),
        ("Python syntax", check_python_syntax),
        ("Architecture purity", check_architecture_purity),
        ("Qt security AST audit", check_qt_security),
        ("YAML data files", check_yaml_data),
        ("Bundled presets vs serial.yml", check_bundled_presets_against_serial),
    ]

    for name, fn in checks:
        errs = fn()
        if errs:
            print(f"[FAIL] {name}")
            for err in errs:
                print(f"  - {err}")
            all_errors.extend(errs)
        else:
            print(f"[PASS] {name}")

    url_count, url_errs = audit_urls()
    if url_errs:
        print(f"[FAIL] URL audit ({url_count} URLs scanned)")
        for err in url_errs:
            print(f"  - {err}")
        all_errors.extend(url_errs)
    else:
        print(f"[PASS] URL audit ({url_count} HTTPS URLs scanned across {len(URL_SCAN_FILES)} files)")

    print("\n--- Running unit tests ---")
    test_errs = run_tests()
    all_errors.extend(test_errs)

    if all_errors:
        print(f"\nFAIL: {len(all_errors)} issue(s) found.")
        return 1

    print("\nPASS: all consistency checks and tests succeeded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
