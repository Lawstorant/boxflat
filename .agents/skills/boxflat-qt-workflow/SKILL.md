---
name: boxflat-qt-workflow
description: >-
  Development, architecture, version/URL/script inventory, testing, upstream
  sync, and release verification workflow for the Boxflat Qt/KDE fork
  (/home/serhii/Boxflat-qt). Use before making changes, adding Qt UI modules,
  updating versions/URLs/scripts, syncing upstream, or preparing commits.
---

# Boxflat Qt/KDE — Project Workflow & Consistency Reference

## 1. Canonical Repositories, Remotes & Upstream Sync

- **Upstream repository:** `https://github.com/Lawstorant/boxflat.git` (remote: `upstream`)
- **Upstream baseline:** `v1.37.2` (HEAD `b9cc6a0`, branch `main`)
- **Fork name & repository (`origin`):** `Boxflat-Qt` (`https://github.com/sexol123/boxflat-qt`, centralized in `boxflat/ui_qt/branding.py`, remote `origin` → `https://github.com/sexol123/boxflat-qt.git`)
- **License:** `GPL-3.0-only` (upstream copyright: Tomasz Pakuła; keep license and original copyright headers intact on modified files).
- **Upstream-friendly merge policy (CRITICAL):**
  - Keep **core backend modules** (`boxflat/*.py` except `app.py`) untouched unless strictly necessary.
  - Keep the **10 pure device panels** (`base.py`, `dash.py`, `handbrake.py`, `h_pattern.py`, `hub.py`, `pedals.py`, `sequential.py`, `stalks.py`, `wheel.py`, `wheel_old.py`) free of direct GTK/Qt imports so `git merge upstream/main` stays nearly conflict-free.
  - Put all new Qt/KDE code in isolated modules (e.g. `boxflat/ui_qt/`) and keep GTK code in `boxflat/widgets/` + `boxflat/app.py` working.

---

## 2. Simplest, Fastest, Most Reliable Qt/KDE Architecture

Audit of upstream codebase (`v1.37.2`) proved:
1. **11/11 core backend modules** (`bitwise.py`, `connection_manager.py`, `description_handler.py`, `generic.py`, `hid_handler.py`, `moza_command.py`, `preset_handler.py`, `process_handler.py`, `serial_handler.py`, `settings_handler.py`, `subscription.py`) have **ZERO** GTK/Adw/GLib dependencies.
2. **10/14 panels** (~2,700 LOC of Moza hardware logic) have **ZERO** direct GTK/Adw/GLib imports — they only use `SettingsPanel` and `Boxflat*Row` widgets.
3. Only **4 panels** (`home.py`, `generic.py`, `others.py`, `presets.py`) touch GTK/Adw directly, and only for ~5 primitives (`EntryRow`, `ExpanderRow`, `ButtonRow`, `AboutDialog`, `Button`, `Notification`, `Xdp`, `GLib.idle_add`).

**Target strategy:**
- **Toolkit:** **Qt6 Widgets** via system **`PyQt6`** (`python3-pyqt6`, 6.11.0 on PikaOS 4 / Debian) or system **`PySide6`** (`python3-pyside6.qtwidgets`, 6.10.3).
- **Why system Qt6 Widgets (NOT pip wheel, NOT QML/Kirigami for MVP):**
  - System Qt6 automatically loads KDE Plasma 6's `KDEPlatformTheme6` and **Breeze** `QStyle` (native light/dark palette, accent colors, fonts, icons, dialogs). PyPI wheels bundle an isolated Qt binary that breaks KDE theme integration.
  - `Qt Widgets` maps 1:1 onto Boxflat's `SettingsPanel` + 18 `Boxflat*Row` widgets (~1,440 LOC total), letting **all 14 existing panels run natively on Qt6/KDE without duplicating hardware logic**.
- **UI selection:** `boxflat` / `io.github.lawstorant.boxflat.desktop` defaults to upstream GTK4 (`--ui gtk`); `boxflat-qt` / `io.github.sexol123.boxflat-qt.desktop` launches Qt6/KDE (`--ui qt`); `--ui auto` auto-detects KDE Plasma.

---

## 3. Synchronized Versions Inventory

Track and verify all version locations together:

| # | File | Purpose | Current Baseline |
|---|------|---------|------------------|
| 1 | `data/version` | Runtime app version read by `app.py` and `others.py` | `v1.37.2` |
| 2 | `io.github.lawstorant.boxflat.metainfo.xml` | AppStream top `<release version="...">` | `v1.37.2` |
| 3 | `boxflat/app.py` (`rules-version`) | Installed udev rules schema version (`>= 2` requires `uinput`) | `2` |
| 4 | `.python-version` | Target Python version | `3.14` |
| 5 | `requirements.txt` | Upstream GTK/core pinned dependencies | `pyserial==3.5`, etc. |
| 6 | `requirements-qt.txt` | Qt/KDE + core Python dependencies | `PyQt6>=6.6.0`, `pyserial>=3.5`, etc. |
| 7 | `boxflat/ui_qt/branding.py` | Fork name (`Boxflat-Qt`), `QT_PORT_VERSION`, author, and About/repo URLs | `0.1.0` |

> **GOTCHA (`boxflat/panels/others.py:167`):** `others.py` builds a GitHub raw URL directly from `data/version`:
> `https://raw.githubusercontent.com/Lawstorant/boxflat/refs/tags/{version}/data/serial.yml`
> If the fork changes `data/version` to a custom tag not present in `Lawstorant/boxflat`, that link will 404 unless updated or separated into an upstream version vs fork edition version!

---

## 4. Complete Inventory of Scripts, Entrypoints & Packaging Files

### Executable scripts & entrypoints
- `entrypoint.py` — main CLI entrypoint (`--local`, `--dry-run`, `--data-path`, `--flatpak`, `--custom`, `--autostart`, `--ui auto|qt|gtk`, `--demo`)
- `boxflat/ui_qt/` — native Qt6 / KDE Plasma UI layer (`branding.py`, `conflicts.py`, `connection.py`, `presets_io.py`, `runtime.py`, `single_instance.py`, `widgets.py`, `settings_panel.py`, `app.py`)
- `boxflat.sh` — installed wrapper (`/usr/bin/boxflat`); switches between `/usr/share/boxflat/entrypoint.py` and `/app/share/boxflat/entrypoint.py --flatpak` when `$FLATPAK_ID = "io.github.lawstorant.boxflat"`
- `boxflat-qt.sh` — explicit Qt/KDE installed wrapper (`/usr/bin/boxflat-qt`) forcing `--ui qt`
- `install.sh` — system installer/uninstaller (`--qt-only`, `add-prefix <DIR>`, `remove`, `no-udev`, `--help`); full mode installs both `boxflat` and `boxflat-qt`, while `--qt-only` installs/removes only Boxflat-Qt (`boxflat-qt`, `icons-qt/`, `io.github.sexol123.boxflat-qt.desktop`, shared backend/data/presets, `udev/99-boxflat.rules`) without touching GTK launchers/icons/metainfo
- `README-QT.md` — Qt/KDE fork installation, usage, testing, and upstream sync documentation
- `tools/check_tooltips.py` — upstream AST tooltip verifier (baseline: 1 known upstream missing tooltip at `boxflat/panels/wheel.py:141`)
- `tools/check_project.py` — **our mandatory project verification gate**

### Desktop, udev, icon & data files
- `io.github.lawstorant.boxflat.desktop` — upstream desktop entry (kept untouched)
- `io.github.sexol123.boxflat-qt.desktop` — dedicated Qt/KDE desktop entry (`Name=Boxflat-Qt`, `Exec=boxflat-qt`, `Icon=boxflat-qt`, `StartupWMClass=io.github.sexol123.boxflat-qt`)
- `io.github.lawstorant.boxflat.metainfo.xml` — AppStream metadata (ID, branding, screenshots, URLs, releases)
- `data/autostart.desktop` — upstream XDG autostart template (`Exec=boxflat --autostart`)
- `data/autostart-qt.desktop` — Qt/KDE XDG autostart template (`Exec=boxflat-qt --autostart`, `Icon=boxflat-qt`)
- `udev/99-boxflat.rules` — udev permissions for Moza `idVendor=="346e"` `ttyACM*` AND `uinput`
- `icons/scalable/apps/io.github.lawstorant.boxflat.svg` — upstream scalable app icon (kept untouched)
- `icons-qt/scalable/apps/boxflat-qt.svg` — blue KDE Plasma Boxflat-Qt scalable icon (used by Qt UI and installed to hicolor)
- `data/serial.yml` — Moza serial protocol command definitions
- `data/descriptions.yml` — tooltip descriptions keyed by command name
- `data/presets/Default.yml` — bundled factory-default Moza base/pedals preset (`is-default: true`, 900° rotation, auto-seeded without overwriting user edits)
- `data/presets/Moza R3 - ETS2.yml` — bundled Moza R3 preset for Euro Truck Simulator 2 (auto-seeded to `~/.config/boxflat/presets/` without overwriting user edits)
- `data/style.css` — GTK CSS (reference for LED/button colors `.c0`..`.c7`, `.level-offset` `#b8af38`, layout proportions)
- `data/udev-warning-install.txt` & `data/udev-warning-guide.txt` — udev dialog text (contains Pango `<span bgcolor="#242424"><tt>...</tt></span>`!)

---

## 5. Complete Inventory of External URLs & Hardcoded Addresses

Whenever fork branding, repository URLs, or release versions change, audit every entry below:

| File & Line | URL / Pattern | Notes |
|-------------|---------------|-------|
| `boxflat/app.py:130` | `https://github.com/Lawstorant/boxflat?tab=readme-ov-file#udev-rule-installation-for-flatpak` | Udev manual guide button (GTK) |
| `boxflat/ui_qt/branding.py` | `FORK_REPO_URL`, `FORK_ISSUES_URL`, `UPSTREAM_URL`, `UDEV_GUIDE_URL`, `FFB_DRIVER_URL` | Single source of truth for Qt About dialog & udev guide |
| `boxflat/panels/home.py:126` | `https://github.com/Lawstorant/boxflat/issues/new?...&title=[{self._version}]` | About dialog bug report link |
| `boxflat/panels/home.py:129` | `https://github.com/Lawstorant/boxflat` | About dialog website |
| `boxflat/panels/home.py:130` | `https://github.com/JacKeTUs/universal-pidff` | External FFB driver link |
| `boxflat/panels/home.py:133` | `https://github.com/Lawstorant/boxflat?tab=readme-ov-file#udev-rule-installation-for-flatpak` | About dialog udev link |
| `boxflat/panels/home.py:137` | `https://github.com/Lawstorant/boxflat/issues/new?...&template=feature_request.md` | About dialog feature request |
| `boxflat/panels/others.py:167` | `https://raw.githubusercontent.com/Lawstorant/boxflat/refs/tags/{commands_url}/data/serial.yml` | Custom commands reference URL (uses `data/version`) |
| `io.github.lawstorant.boxflat.metainfo.xml:77-102` | `https://github.com/Lawstorant/boxflat/raw/main/screens/flathub/*.png` | AppStream screenshots |
| `io.github.lawstorant.boxflat.metainfo.xml:105-108` | Homepage, vcs-browser, bugtracker, sponsors (`Lawstorant`) | AppStream links |
| `README.md:6-7,11,14,62,74` | Flathub, Sim Racing On Linux, `universal-pidff`, AUR `boxflat-git` | Documentation links |

---

## 6. Known Risks, Edge Cases & Mitigations

1. **Cross-thread UI updates (CRITICAL):** `MozaConnectionManager`, `HidHandler`, and `SerialHandler` invoke callbacks on worker threads. GTK used `GLib.idle_add`. Qt **will crash or misbehave** if widgets are mutated off the GUI thread.
   - *Mitigation:* Centralize a Qt main-thread invoker (`QObject` + `Qt.QueuedConnection`) and test thread marshaling explicitly in `tests/`.
2. **KDE Breeze integration vs PyPI Qt wheels:** PyPI `PyQt6`/`PySide6` bundles its own Qt libs that cannot load system `KDEPlatformTheme6.so` / Breeze.
   - *Mitigation:* Prefer distro system Qt6 packages (`python3-pyqt6` / `python3-pyside6.qtwidgets`) or a venv created with `--system-site-packages`, and never hardcode light/dark colors (always use `QPalette` / KDE system roles, except hardware LED indicator colors).
3. **Pango markup in `data/udev-warning-*.txt`:** Uses `<span bgcolor="#242424"><tt>...</tt></span>`, which is Pango markup, not standard HTML, and hardcodes dark background `#242424`.
   - *Mitigation:* Convert Pango tags via a small tested helper to theme-safe Qt HTML (`<code>...</code>`).
4. **Wayland taskbar & window icon:** On KDE Plasma 6 Wayland, `setWindowIcon` alone does not set the taskbar icon unless `QApplication.setDesktopFileName(...)` matches the installed `.desktop` file.
   - *Mitigation:* Always set `applicationName`, `applicationDisplayName`, `desktopFileName`, and fallback `QIcon` from `icons/scalable/apps/io.github.lawstorant.boxflat.svg` when running `--local`.
5. **Tray icon & background mode on KDE:** GTK uses `trayer` + `Gio.Notification` + `Adw.Application.hold()`.
   - *Mitigation:* Qt has native `QSystemTrayIcon` (KDE StatusNotifierItem via D-Bus) and `QApplication.setQuitOnLastWindowClosed(False)` when background mode is enabled.
6. **Autostart on native KDE vs Flatpak:** `others.py` imports `Xdp`/`XdpGtk4` conditionally for Flatpak and falls back to copying `data/autostart.desktop` into `~/.config/autostart/`.
   - *Mitigation:* Keep native `~/.config/autostart/` working cleanly in Qt without requiring `XdpGtk4`.
7. **Hardware-less & Headless development/testing:**
   - Tests MUST pass with `QT_QPA_PLATFORM=offscreen` and without real Moza devices (`--dry-run` / mocks).
   - Provide a `--demo` / `--show-all` preview option for visually inspecting all Qt panels on KDE Plasma without connected Moza hardware.
8. **Missing `pyserial` on local host:** Check `pyserial` (`python3-serial`) before running live/dry-run `MozaConnectionManager` paths; unit tests for pure logic should mock serial I/O where appropriate.
9. **Serial port contention & dual-autostart with classic GTK Boxflat:** Upstream `SerialHandler` opens `/dev/ttyACM*` with `exclusive=False`, so running classic GTK `boxflat` alongside `Boxflat-Qt` (or having both `boxflat.desktop` / `io.github.lawstorant.boxflat.desktop` and `boxflat-qt.desktop` in `~/.config/autostart/`) causes both apps to steal each other's Moza serial replies and flicker `"Device disconnected"`. Additionally, upstream `_polling_thread()` (~191 reads/2s) can collide with `_device_polling()` (50ms timeouts/3s).
   - *Mitigation:* `boxflat/ui_qt/connection.py` (`QtConnectionManager`) coordinates polling and debounces transient misses while USB is attached; `boxflat/ui_qt/conflicts.py` detects conflicting running GTK Boxflat processes and `~/.config/autostart/*.desktop` entries on startup (offering one-click Stop & Clean Up in GUI or desktop notification when started hidden); `others.py:_autostart_native()` automatically removes conflicting autostart entries when enabling autostart.

---

## 7. Mandatory Testing & Verification Gate

**Rule:** Every new module or helper we write (UI toolkit router, thread dispatcher, Pango-to-HTML converter, Qt widgets, Qt panels, Qt app lifecycle, udev/autostart helpers, installers) MUST have automated tests in `tests/`.

Run the verification gate before every commit:

```bash
python3 tools/check_project.py
```

`tools/check_project.py` checks:
1. Synchronized version consistency (`data/version` ↔ `metainfo.xml`).
2. Shell script syntax (`sh -n boxflat.sh`, `sh -n boxflat-qt.sh`, `bash -n install.sh`).
3. Python compilation of all `.py` files (`entrypoint.py`, `boxflat/`, `tools/`, `tests/`).
4. Architectural purity: core backend modules have zero UI imports; the 10 pure device panels have zero direct GTK/Qt imports.
5. **Security AST audit (`boxflat/ui_qt/`):** forbids `eval()`, `exec()`, `pickle.loads()`, unsafe `yaml.load()`, and `subprocess(..., shell=True)`.
6. YAML validity of `data/serial.yml`, `data/descriptions.yml`, and `data/presets/*.yml`, plus **bundled preset protocol audit** (all keys must exist and be writable in `data/serial.yml`).
7. Hardcoded URL audit across tracked files.
8. Full automated test suite (`python3 -m unittest discover -s tests -v`, with `QT_QPA_PLATFORM=offscreen`), including the **Virtual Moza Hardware Simulator** (`tests/test_hardware_simulation.py`: binary protocol + checksums, corrupted/truncated USB frames, hotplug/disconnect mid-FFB-write, `/dev/ttyACM*` path change, permission-denied/unresponsive ports, malformed presets, concurrent read/write + shutdown, and socket `0600` security).

Optional upstream tooltip check (note: upstream baseline has 1 pre-existing missing tooltip at `boxflat/panels/wheel.py:141`):
```bash
python3 tools/check_tooltips.py
```
