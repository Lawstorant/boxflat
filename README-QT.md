# Boxflat-Qt (KDE Plasma / Qt6 Edition)

**Boxflat-Qt** is a **Qt6 / KDE Plasma 6** fork of [Boxflat](https://github.com/Lawstorant/boxflat) by Tomasz Pakuła (GPL-3.0-only) that reuses 100% of upstream's Moza Racing protocol backend and all 14 device panels.

## Key Features
- **Native KDE Plasma 6 / Breeze look:** Uses system Qt6 Widgets (`QPalette`, Breeze `QStyle`, `QIcon.fromTheme`, FormCard-style grouped panels) — automatically follows Breeze Light, Breeze Dark, and custom KDE accent colors.
- **Native KDE tray & Wayland support:** Uses `QSystemTrayIcon` (KDE StatusNotifierItem via D-Bus) and `setDesktopFileName("io.github.sexol123.boxflat-qt")` for proper Wayland taskbar icons without requiring `trayer`.
- **Conflict-safe coexistence with GTK Boxflat:** Automatically detects if classic GTK `boxflat` is running simultaneously or has conflicting `~/.config/autostart/*.desktop` entries, and offers one-click cleanup so both frontends never fight over `/dev/ttyACM*`.
- **100% shared hardware logic:** All 14 upstream panels (`Home`, `Base`, `Dash`, `Wheel`, `Wheel Old`, `Pedals`, `H-Pattern Shifter`, `Sequential Shifter`, `Handbrake`, `Multifunction Stalks`, `Universal Hub`, `Presets`, `Generic Devices`, `Other`) work identically on real Moza hardware.
- **Clean separation from GTK:** `boxflat` (and the original `io.github.lawstorant.boxflat.desktop`) keeps launching the original GTK4/Libadwaita UI by default, while `boxflat-qt` (and `io.github.sexol123.boxflat-qt.desktop`) launches the Qt6/KDE UI with its own blue icon. You can also pass `--ui qt`, `--ui gtk`, or `--ui auto`.

## Dependencies

> **Important for KDE Plasma:** Install **system** PyQt6 packages rather than PyPI wheels so Qt6 loads KDE's native `KDEPlatformTheme6` and Breeze theme plugins.

### Debian / PikaOS / Ubuntu
```bash
sudo apt install python3-pyqt6 python3-serial python3-yaml python3-evdev python3-psutil
```

### Arch Linux
```bash
sudo pacman -S python-pyqt6 python-pyserial python-yaml python-evdev python-psutil
```

### Fedora
```bash
sudo dnf install python3-pyqt6 python3-pyserial python3-pyyaml python3-evdev python3-psutil
```

## Running Locally

```bash
# Run Qt/KDE edition locally
python3 entrypoint.py --local --ui qt

# Preview all 14 panels without connected Moza hardware
python3 entrypoint.py --local --ui qt --dry-run --demo

# Run original GTK4/Libadwaita frontend (default for `boxflat`)
python3 entrypoint.py --local
```

## System Installation

### Qt / KDE only (recommended)
```bash
sudo ./install.sh --qt-only
```
Installs only `boxflat-qt`, `io.github.sexol123.boxflat-qt.desktop`, the blue KDE icon, shared Moza backend/data, bundled presets (`Default` and `Moza R3 - ETS2`), and `udev/99-boxflat.rules` — without installing the GTK4 launcher or desktop entry.

### Side-by-side (both GTK `boxflat` and Qt `boxflat-qt`)
```bash
sudo ./install.sh
```
Installs both `boxflat` (original GTK4 `.desktop`) and `boxflat-qt` (dedicated `Boxflat-Qt` `.desktop` with blue KDE icon).

### Uninstall
```bash
# Remove only Boxflat-Qt (also removes shared files if GTK boxflat is not installed)
sudo ./install.sh --qt-only remove

# Remove everything (both GTK and Qt)
sudo ./install.sh remove
```

## Testing & Verification

Run the full consistency check and headless Qt6 test suite (no Moza hardware or display required):
```bash
python3 tools/check_project.py
```

## Syncing with Upstream

Keep `upstream` pointing to `https://github.com/Lawstorant/boxflat.git`:
```bash
git fetch upstream
git merge upstream/main
python3 tools/check_project.py
```
