# Copyright (c) 2026, Boxflat Qt/KDE contributors
# Based on Boxflat by Tomasz Pakuła (GPL-3.0-only)
"""Qt6 / KDE Plasma main window and application lifecycle for Boxflat."""

from __future__ import annotations

import atexit
import multiprocessing as mp
import os
import signal
import subprocess
from threading import Event, Thread
from typing import Any

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QAction, QActionGroup, QCloseEvent, QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from boxflat.description_handler import DescriptionHandler
from boxflat.hid_handler import HidHandler
from boxflat.panels import (
    BaseSettings,
    DashSettings,
    GenericSettings,
    HandbrakeSettings,
    HPatternSettings,
    HomeSettings,
    HubSettings,
    OldWheelSettings,
    OtherSettings,
    PedalsSettings,
    PresetSettings,
    SequentialSettings,
    SettingsPanel,
    StalksSettings,
    WheelSettings,
)
from boxflat.settings_handler import SettingsHandler
from boxflat.ui_qt.branding import APP_NAME, QT_APP_ID, UDEV_GUIDE_URL, format_version_label
from boxflat.ui_qt.conflicts import (
    cleanup_conflicting_autostart_files,
    find_conflicting_autostart_files,
    find_conflicting_gtk_processes,
    terminate_conflicting_processes,
)
from boxflat.ui_qt.connection import QtConnectionManager
from boxflat.ui_qt.presets_io import list_preset_names, seed_bundled_presets
from boxflat.ui_qt.runtime import (
    Notification,
    app_icon,
    build_kde_stylesheet,
    configure_icon_theme,
    ensure_qapplication,
    invoke_main,
    kde_icon,
    pango_to_qt_html,
    status_dot_icon,
)
from boxflat.ui_qt.single_instance import SingleInstanceGuard, default_socket_path


DEVICE_PANEL_NAMES = (
    "Base",
    "Dash",
    "Wheel",
    "Wheel Old",
    "Pedals",
    "H-Pattern Shifter",
    "Sequential Shifter",
    "Handbrake",
    "Multifunction Stalks",
    "Universal Hub",
)


SERIAL_DEVICE_DISPLAY_NAMES = {
    "base": "Base",
    "dash": "Dash",
    "wheel": "Wheel",
    "pedals": "Pedals",
    "hpattern": "H-Pattern Shifter",
    "sequential": "Sequential Shifter",
    "handbrake": "Handbrake",
    "stalks": "Multifunction Stalks",
    "hub": "Universal Hub",
    "estop": "E-Stop",
}


def format_connection_status(state: str | list[str]) -> str:
    """Format a concise connection status label for the KDE tray menu."""
    if isinstance(state, list):
        return "Connected" if state else "Disconnected"
    key = str(state).strip().lower()
    if key == "connected":
        return "Connected"
    if key == "connecting":
        return "Connecting..."
    return "Disconnected"


class MainWindow(QMainWindow):
    """Native KDE Plasma 6 main window with sidebar navigation and stacked panels."""

    def __init__(
        self,
        sidebar_buttons: list[Any],
        content_stack: QStackedWidget,
        settings: SettingsHandler,
        version: str = "",
        data_path: str | None = None,
        on_close_callback=None,
        on_about_callback=None,
    ) -> None:
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(app_icon(data_path))
        self.setMinimumSize(860, 620)

        self._data_path = data_path
        self._spawn = ["flatpak-spawn", "--host"]
        self._settings = settings
        self._on_close_callback = on_close_callback

        central = QWidget(self)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        # Left KDE navigation sidebar
        sidebar = QFrame(central)
        sidebar.setObjectName("BoxflatSidebar")
        sidebar.setFixedWidth(226)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(10, 14, 10, 12)
        sidebar_layout.setSpacing(6)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(6, 0, 6, 8)
        brand_row.setSpacing(10)

        brand_icon = QLabel(sidebar)
        brand_icon.setPixmap(app_icon(data_path).pixmap(28, 28))
        brand_row.addWidget(brand_icon)

        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(0)
        title_lbl = QLabel(f"<b>{APP_NAME}</b>", sidebar)
        subtitle_lbl = QLabel(format_version_label(version), sidebar)
        subtitle_lbl.setObjectName("BoxflatSubtitle")
        brand_text.addWidget(title_lbl)
        brand_text.addWidget(subtitle_lbl)
        brand_row.addLayout(brand_text, 1)
        sidebar_layout.addLayout(brand_row)

        nav_scroll = QScrollArea(sidebar)
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        nav_host = QWidget(nav_scroll)
        nav_layout = QVBoxLayout(nav_host)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(4)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)
        for btn in sidebar_buttons:
            self._nav_group.addButton(btn)
            nav_layout.addWidget(btn)
        nav_layout.addStretch(1)

        nav_scroll.setWidget(nav_host)
        sidebar_layout.addWidget(nav_scroll, 1)

        self._about_button: QPushButton | None = None
        if on_about_callback is not None:
            sep = QFrame(sidebar)
            sep.setObjectName("BoxflatRowDivider")
            sep.setFrameShape(QFrame.Shape.HLine)
            sidebar_layout.addWidget(sep)

            about_btn = QPushButton("About", sidebar)
            about_btn.setObjectName("BoxflatSidebarButton")
            about_btn.setIcon(kde_icon("help-about", "dialog-information"))
            about_btn.setToolTip(f"About {APP_NAME}")
            about_btn.clicked.connect(lambda _checked=False: on_about_callback())
            sidebar_layout.addWidget(about_btn)
            self._about_button = about_btn

        root_layout.addWidget(sidebar)
        root_layout.addWidget(content_stack, 1)
        self.setCentralWidget(central)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._on_close_callback is not None:
            self._on_close_callback(self)
        super().closeEvent(event)

    def check_udev(self, data_path: str) -> None:
        self._data_path = data_path
        is_flatpak = os.environ.get("BOXFLAT_FLATPAK_EDITION") == "true"
        rules_version = self._settings.read_setting("rules-version") or 0

        udev_exists = self._check_flatpak() if is_flatpak else self._check_native()

        if udev_exists and rules_version < 2:
            content = self._get_installed_rules_content(is_flatpak)
            if content and "uinput" in content:
                rules_version = 2
                self._settings.write_setting(2, "rules-version")

        if udev_exists and rules_version >= 2:
            return

        pkexec_found = self._check_pkexec(is_flatpak)

        install_button_label = "Install"
        if not udev_exists:
            filename = "udev-warning-install.txt" if pkexec_found else "udev-warning-guide.txt"
            with open(os.path.join(data_path, filename), "r", encoding="utf-8") as file:
                body_html = pango_to_qt_html(file.read())
            heading = "No udev rules detected!"
        else:
            body_html = (
                "<p>Boxflat needs to update udev rules.</p>"
                "<p>Restart your PC if you encounter any issues with detection fixes.</p>"
            )
            install_button_label = "Update"
            heading = "Rules update"

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(heading)
        box.setText(f"<b>{heading}</b>")
        box.setInformativeText(body_html)
        box.setTextFormat(Qt.TextFormat.RichText)

        primary_btn = None
        if pkexec_found:
            primary_btn = box.addButton(install_button_label, QMessageBox.ButtonRole.AcceptRole)
        else:
            primary_btn = box.addButton("Guide", QMessageBox.ButtonRole.AcceptRole)

        box.addButton("Close", QMessageBox.ButtonRole.RejectRole)
        box.exec()

        if box.clickedButton() is primary_btn:
            if pkexec_found:
                Thread(target=self._install_rules, args=[is_flatpak], daemon=True).start()
            else:
                QDesktopServices.openUrl(QUrl(UDEV_GUIDE_URL))
                self._settings.write_setting(2, "rules-version")

    def _check_native(self) -> bool:
        return os.path.isfile("/etc/udev/rules.d/99-boxflat.rules") or os.path.isfile(
            "/usr/lib/udev/rules.d/99-boxflat.rules"
        )

    def _check_flatpak(self) -> bool:
        try:
            command = [*self._spawn, "ls", "/etc/udev/rules.d"]
            rules = subprocess.check_output(command).decode()
            return "99-boxflat.rules" in rules
        except Exception:
            return False

    def _get_installed_rules_content(self, is_flatpak: bool) -> str | None:
        if is_flatpak:
            try:
                command = [*self._spawn, "cat", "/etc/udev/rules.d/99-boxflat.rules"]
                return subprocess.check_output(command).decode()
            except Exception:
                return None

        for path in ("/etc/udev/rules.d/99-boxflat.rules", "/usr/lib/udev/rules.d/99-boxflat.rules"):
            if os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8") as file:
                        return file.read()
                except Exception:
                    pass
        return None

    def _install_rules(self, is_flatpak: bool) -> None:
        with open(os.path.join(self._data_path, "../udev/99-boxflat.rules"), "r", encoding="utf-8") as file:
            udev = file.read().strip()

        command = ["pkexec", "tee", "/etc/udev/rules.d/99-boxflat.rules"]
        if is_flatpak:
            command = [*self._spawn, *command]

        proc = subprocess.run(command, input=udev + "\n", text=True, stdout=subprocess.DEVNULL)
        if proc.returncode == 0:
            self._settings.write_setting(2, "rules-version")

    def _check_pkexec(self, is_flatpak: bool) -> bool:
        try:
            command = ["whereis", "-b", "pkexec"]
            if is_flatpak:
                command = [*self._spawn, *command]
            output = subprocess.check_output(command).decode().strip().split()
            return len(output) > 1
        except Exception:
            return False


class MyApp:
    """Qt6 / KDE Plasma application controller compatible with upstream MyApp."""

    def __init__(
        self,
        data_path: str,
        config_path: str,
        dry_run: bool,
        custom: bool,
        autostart: bool,
        application_id: str = QT_APP_ID,
        demo: bool = False,
        enable_tray: bool = True,
        single_instance: bool = False,
        instance_socket: str | None = None,
    ) -> None:
        os.environ.setdefault("BOXFLAT_FLATPAK_EDITION", "false")
        os.environ["BOXFLAT_UI"] = "qt"

        self._application_id = application_id
        self._data_path = data_path
        self._config_path = config_path
        self._dry_run = dry_run
        self._custom = custom
        self._autostart = autostart
        self._demo = demo
        self._held = Event()
        self._window: MainWindow | None = None
        self._tray: QSystemTrayIcon | None = None
        self._tray_menu: QMenu | None = None
        self._tray_status_action: QAction | None = None
        self._tray_toggle_action: QAction | None = None
        self._last_tray_status: tuple[str, str] | None = None
        self._tray_presets_menu: QMenu | None = None
        self._tray_presets_action: QAction | None = None
        self._tray_presets_sep: QAction | None = None
        self._tray_preset_group: QActionGroup | None = None
        self._active_preset: str | None = None
        self._is_shut_down = False
        self._quitting = False
        self._already_running = False
        self._instance_guard: SingleInstanceGuard | None = None

        if single_instance:
            if instance_socket is not None:
                guard = SingleInstanceGuard(instance_socket)
            else:
                guard = SingleInstanceGuard(
                    default_socket_path(application_id),
                    legacy_socket_paths=[default_socket_path("io.github.lawstorant.boxflat")],
                )
            if not guard.acquire(lambda: invoke_main(self.show_window)):
                self._already_running = True
                return
            self._instance_guard = guard

        self._qt_app = ensure_qapplication()
        self._qt_app.setApplicationName("boxflat-qt")
        self._qt_app.setApplicationDisplayName(APP_NAME)
        self._qt_app.setDesktopFileName(application_id)
        self._qt_app.setWindowIcon(app_icon(data_path))
        self._apply_kde_palette()
        self._qt_app.paletteChanged.connect(lambda _pal: self._apply_kde_palette())
        self._qt_app.aboutToQuit.connect(self._shutdown)

        self._settings = SettingsHandler(config_path)
        if self._settings.read_setting("moza-detection-fix-enabled") is None:
            self._settings.write_setting(1, "moza-detection-fix-enabled")

        self._hid_handler = HidHandler()
        self._hid_handler.set_detection_fix_enabled(
            self._settings.read_setting("moza-detection-fix-enabled")
        )

        self._cm = QtConnectionManager(os.path.join(data_path, "serial.yml"), dry_run)
        self._description_handler = DescriptionHandler(data_path)
        self._cm.subscribe("hid-device-connected", self._hid_handler.add_device)
        self._cm.subscribe("hid-device-disconnected", self._hid_handler.remove_device)

        with open(os.path.join(data_path, "version"), "r", encoding="utf-8") as version_file:
            self._version = version_file.readline().strip()

        self._panels: dict[str, SettingsPanel] = {}
        self._stack = QStackedWidget()

        seed_bundled_presets(self._data_path, os.path.join(self._settings.get_path(), "presets"))
        self._prepare_settings()
        if custom:
            self._panels["Other"].enable_custom_commands()

        for panel in self._panels.values():
            self._stack.addWidget(panel.content)

        default_panel = self._activate_default()
        self._stack.setCurrentWidget(default_panel.content)

        self._cm.subscribe("estop-receive-status", self._cm.set_setting, "base-ffb-disable")
        self._cm.subscribe("device-connected", lambda _name: invoke_main(self.refresh_tray_status))
        self._cm.subscribe("device-disconnected", lambda _name: invoke_main(self.refresh_tray_status))
        self._cm.subscribe("device-probe-done", lambda: invoke_main(self.refresh_tray_status))

        for panel_name in DEVICE_PANEL_NAMES:
            panel = self._panels.get(panel_name)
            if panel is not None:
                panel.subscribe("active", lambda _state: invoke_main(self.refresh_tray_status))

        if enable_tray:
            self._setup_tray()

        self._signal_timer: QTimer | None = None
        self._status_tick = 0
        self._prev_signal_handlers: dict[int, Any] = {}
        atexit.register(self._shutdown)

    def _on_signal_timer_tick(self) -> None:
        self._status_tick += 1
        if self._status_tick >= 8:
            self._status_tick = 0
            self.refresh_tray_status()

    def _install_signal_handlers(self) -> None:
        """Install SIGINT/SIGTERM handlers so Ctrl+C shuts down Qt & serial workers cleanly."""
        def _handle_signal(_signum: int, _frame: Any) -> None:
            invoke_main(self.quit)

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                self._prev_signal_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, _handle_signal)
            except (ValueError, OSError):
                # Signal handlers can only be registered from the main Python thread.
                pass

        # Periodic Python wakeup so pending POSIX signals are processed while Qt exec() idles.
        timer = QTimer(self._qt_app)
        timer.setInterval(250)
        timer.timeout.connect(self._on_signal_timer_tick)
        timer.start()
        self._signal_timer = timer

    def _restore_signal_handlers(self) -> None:
        if self._signal_timer is not None:
            self._signal_timer.stop()
            self._signal_timer = None
        for sig, prev in self._prev_signal_handlers.items():
            try:
                signal.signal(sig, prev)
            except (ValueError, OSError):
                pass
        self._prev_signal_handlers.clear()

    def _apply_kde_palette(self) -> None:
        configure_icon_theme(self._qt_app.palette())
        self._qt_app.setStyleSheet(build_kde_stylesheet(self._qt_app.palette()))

    def _build_tray_menu(self) -> QMenu:
        menu = QMenu()

        self._tray_status_action = QAction(menu)
        self._tray_status_action.triggered.connect(self.show_window)
        menu.addAction(self._tray_status_action)
        menu.addSeparator()

        self._tray_toggle_action = QAction("Show Window", menu)
        self._tray_toggle_action.triggered.connect(self.toggle_window)
        menu.addAction(self._tray_toggle_action)

        self._tray_presets_sep = menu.addSeparator()
        self._tray_presets_menu = QMenu("Presets", menu)
        self._tray_presets_menu.setIcon(kde_icon("document-save-symbolic"))
        self._tray_presets_action = menu.addMenu(self._tray_presets_menu)

        menu.addSeparator()
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(self.quit)
        menu.addAction(quit_action)

        menu.aboutToShow.connect(self.refresh_tray_status)
        menu.aboutToShow.connect(self.refresh_tray_window_action)
        menu.aboutToShow.connect(self.refresh_tray_presets)
        self._tray_menu = menu
        self.refresh_tray_status()
        self.refresh_tray_window_action()
        self.refresh_tray_presets()
        return menu

    def refresh_tray_window_action(self) -> None:
        """Keep the single tray window item synced to 'Hide Window' or 'Show Window'."""
        if self._tray_toggle_action is None:
            return
        visible = self._window is not None and self._window.isVisible()
        new_text = "Hide Window" if visible else "Show Window"
        if self._tray_toggle_action.text() != new_text:
            self._tray_toggle_action.setText(new_text)
            if self._tray is not None and self._tray_menu is not None:
                self._tray.setContextMenu(self._tray_menu)

    def get_connected_devices(self) -> list[str]:
        """Return names of currently connected Moza devices in stable canonical order."""
        found: set[str] = set()
        for name in DEVICE_PANEL_NAMES:
            if name in self._panels and self._panels[name]._active:
                found.add(name)

        extra: list[str] = []
        serial_devices = getattr(self._cm, "_serial_devices", None)
        if isinstance(serial_devices, dict):
            for dev_key in serial_devices:
                label = SERIAL_DEVICE_DISPLAY_NAMES.get(dev_key, dev_key.title())
                if label in DEVICE_PANEL_NAMES:
                    found.add(label)
                elif label not in extra:
                    extra.append(label)

        ordered = [name for name in DEVICE_PANEL_NAMES if name in found]
        ordered.extend(extra)
        return ordered

    def get_connection_state(self) -> str:
        """Return 'connected', 'connecting', or 'disconnected' for the tray indicator."""
        active_panels = [
            name for name in DEVICE_PANEL_NAMES if name in self._panels and self._panels[name]._active
        ]
        serial_devices = getattr(self._cm, "_serial_devices", None)
        has_serial = isinstance(serial_devices, dict) and len(serial_devices) > 0

        if not active_panels and not has_serial:
            return "disconnected"

        if has_serial:
            probe_done = bool(getattr(self._cm, "_initial_probe_done", True))
            if not probe_done:
                return "connecting"
            return "connected"

        return "connected"

    def refresh_tray_status(self) -> None:
        """Update the tray menu connection status row (dot + concise label) and detailed tooltip."""
        state = self.get_connection_state()
        connected = self.get_connected_devices()
        status_text = format_connection_status(state)
        state_key = (state, status_text)
        changed = state_key != self._last_tray_status
        self._last_tray_status = state_key

        if self._tray_status_action is not None:
            self._tray_status_action.setText(status_text)
            self._tray_status_action.setIcon(status_dot_icon(state))

        if self._tray is not None:
            detail = (
                f"{status_text} ({', '.join(connected)})"
                if state == "connected" and connected
                else status_text
            )
            self._tray.setToolTip(
                f"{APP_NAME} ({format_version_label(self._version)})\n{detail}"
            )
            if changed and self._tray_menu is not None:
                # Re-export updated menu to KDE Plasma's StatusNotifierItem DBusMenu.
                self._tray.setContextMenu(self._tray_menu)

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(app_icon(self._data_path), self._qt_app)
        self._tray = tray
        tray.setContextMenu(self._build_tray_menu())
        tray.activated.connect(self._on_tray_activated)
        tray.show()

    def refresh_tray_presets(self) -> None:
        """Rebuild the tray Presets submenu from disk and reflect active selection."""
        if self._tray_presets_menu is None or self._tray_presets_action is None:
            return

        presets_path = os.path.join(self._settings.get_path(), "presets")
        names = list_preset_names(presets_path)

        if self._active_preset is None:
            presets_panel = self._panels.get("Presets")
            default_name = getattr(presets_panel, "_default_preset", None)
            if default_name and default_name in names:
                self._active_preset = default_name
        elif self._active_preset not in names:
            self._active_preset = None

        self._tray_presets_menu.clear()
        self._tray_preset_group = QActionGroup(self._tray_presets_menu)
        self._tray_preset_group.setExclusive(True)

        has_presets = len(names) > 0
        if self._tray_presets_sep is not None:
            self._tray_presets_sep.setVisible(has_presets)
        self._tray_presets_action.setVisible(has_presets)

        for name in names:
            action = QAction(name, self._tray_presets_menu)
            action.setCheckable(True)
            action.setChecked(name == self._active_preset)
            action.triggered.connect(lambda _checked=False, preset=name: self.activate_preset(preset))
            self._tray_preset_group.addAction(action)
            self._tray_presets_menu.addAction(action)

    def set_active_preset(self, preset_name: str | None) -> None:
        """Update the active preset checkmark in the tray menu."""
        clean = preset_name.removesuffix(".yml") if preset_name else None
        self._active_preset = clean
        invoke_main(self.refresh_tray_presets)

    def activate_preset(self, preset_name: str) -> None:
        """Load *preset_name* via the Presets panel and mark it active in the tray."""
        presets_panel = self._panels.get("Presets")
        if presets_panel is None:
            return
        self._active_preset = preset_name.removesuffix(".yml")
        presets_panel._load_preset(f"{self._active_preset}.yml")
        self.refresh_tray_presets()
        self.send_notification(
            "preset",
            Notification("Preset loaded", f"Active preset: {self._active_preset}"),
        )

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.toggle_window()

    def hold(self) -> None:
        if self._held.is_set():
            return
        self._held.set()
        if self._tray is not None or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            self._qt_app.setQuitOnLastWindowClosed(False)

    def release(self) -> None:
        if not self._held.is_set():
            return
        self._held.clear()
        self._qt_app.setQuitOnLastWindowClosed(True)

    def on_activate(self, *_args: Any) -> MainWindow | None:
        autostart = self._autostart
        self._autostart = False

        hidden = self._settings.read_setting("autostart-hidden") or 0
        background = self._settings.read_setting("background") or 0

        if background:
            self.hold()

        if autostart and hidden and background:
            if not self._demo and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
                self.check_conflicts(interactive=False)
            return None

        if self._window is not None:
            self._present_window()
            return self._window

        win = MainWindow(
            self._panel_buttons(),
            self._stack,
            self._settings,
            version=self._version,
            data_path=self._data_path,
            on_close_callback=self._on_window_close,
            on_about_callback=self._panels["Home"]._show_about_dialog,
        )
        self._window = win

        saved_state = self._settings.read_setting("window_state")
        if saved_state:
            width = max(860, int(saved_state.get("width", 1040)))
            height = max(620, int(saved_state.get("height", 820)))
            win.resize(width, height)
            if saved_state.get("maximized"):
                win.showMaximized()
            elif saved_state.get("fullscreen"):
                win.showFullScreen()
            else:
                win.show()
        else:
            win.resize(1040, 820)
            win.show()

        if not self._demo and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            win.check_udev(self._data_path)
            self.check_conflicts(interactive=True)

        self.refresh_tray_window_action()
        return win

    def check_conflicts(
        self,
        interactive: bool = True,
        autostart_dir: str | None = None,
        proc_iter: Any = None,
    ) -> dict[str, Any]:
        """Detect running classic GTK Boxflat processes or conflicting autostart entries."""
        procs = find_conflicting_gtk_processes(proc_iter=proc_iter)
        autostart_conflicts = find_conflicting_autostart_files(is_qt=True, autostart_dir=autostart_dir)

        qt_autostart_active = bool(self._settings.read_setting("autostart")) or os.path.isfile(
            os.path.join(
                autostart_dir or os.path.expanduser("~/.config/autostart"),
                "boxflat-qt.desktop",
            )
        )
        # Only flag autostart files if GTK Boxflat is currently running OR Qt autostart is also enabled.
        relevant_autostart = autostart_conflicts if (procs or qt_autostart_active) else []

        result: dict[str, Any] = {
            "processes": procs,
            "autostart_files": relevant_autostart,
            "stopped_pids": [],
            "removed_files": [],
        }
        if not procs and not relevant_autostart:
            return result

        if not interactive:
            if procs:
                pids_str = ", ".join(str(p.pid) for p in procs)
                self.send_notification(
                    "conflict",
                    Notification(
                        "Conflicting Boxflat instance detected",
                        f"Classic GTK Boxflat (PID {pids_str}) is running alongside {APP_NAME} "
                        "and may cause Moza disconnects. Open Boxflat-Qt to stop it.",
                    ),
                )
            return result

        details: list[str] = [
            f"<p>Running classic GTK Boxflat alongside <b>{APP_NAME}</b> causes both apps "
            "to compete for the same Moza USB serial port (<code>/dev/ttyACM*</code>), "
            "resulting in random <b>Device disconnected</b> flickers.</p>"
        ]
        if procs:
            proc_lines = "".join(
                f"<li>PID <code>{p.pid}</code>: <code>{p.command_display}</code></li>"
                for p in procs
            )
            details.append(f"<p><b>Running GTK Boxflat process(es):</b></p><ul>{proc_lines}</ul>")
        if relevant_autostart:
            file_lines = "".join(
                f"<li><code>{path.name}</code></li>"
                for path in relevant_autostart
            )
            details.append(
                "<p><b>Conflicting autostart entry(ies) in ~/.config/autostart:</b></p>"
                f"<ul>{file_lines}</ul>"
            )

        if procs and relevant_autostart:
            action_label = "Stop GTK Boxflat and Clean Autostart"
        elif procs:
            action_label = "Stop GTK Boxflat"
        else:
            action_label = "Remove Conflicting Autostart"

        box = QMessageBox(self._window)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Conflicting Boxflat instance detected")
        box.setText("<b>Conflicting Boxflat installation detected</b>")
        box.setInformativeText("".join(details))
        box.setTextFormat(Qt.TextFormat.RichText)

        resolve_btn = box.addButton(action_label, QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Ignore", QMessageBox.ButtonRole.RejectRole)
        box.exec()

        if box.clickedButton() is resolve_btn:
            if procs:
                stopped, _failed = terminate_conflicting_processes([p.pid for p in procs])
                result["stopped_pids"] = stopped
            if relevant_autostart:
                removed = cleanup_conflicting_autostart_files(is_qt=True, autostart_dir=autostart_dir)
                result["removed_files"] = removed
            home = self._panels.get("Home")
            if home is not None:
                home.show_toast("Conflicting GTK Boxflat cleaned up", 3)

        return result

    def _on_window_close(self, window: MainWindow) -> None:
        self._save_window_info(window)
        if self._quitting:
            return
        if not self._settings.read_setting("background"):
            # Explicitly tear down instead of relying only on Qt's
            # quitOnLastWindowClosed handling (which can stay alive on Wayland
            # with a tray icon registered).
            self._quitting = True
            QTimer.singleShot(0, self._finish_quit)
            return
        self._show_bg_notification()
        invoke_main(self.refresh_tray_window_action)

    def _finish_quit(self) -> None:
        if self._is_shut_down:
            return
        self._shutdown()
        self._qt_app.quit()

    def _save_window_info(self, window: MainWindow) -> None:
        size = window.normalGeometry() if (window.isMaximized() or window.isFullScreen()) else window.geometry()
        self._settings.write_setting(
            {
                "width": size.width(),
                "height": size.height(),
                "maximized": window.isMaximized(),
                "fullscreen": window.isFullScreen(),
            },
            "window_state",
        )

    def _show_bg_notification(self) -> None:
        if self._settings.read_setting("background-notified") == 1:
            return
        if not self._settings.read_setting("background"):
            return

        self._settings.write_setting(1, "background-notified")
        notif = Notification(
            "Running in the background",
            "You can disable this behavior in Other settings",
        )
        self.send_notification("background", notif)

    def send_notification(self, _tag: str, notification: Notification) -> None:
        if self._tray is not None and self._tray.supportsMessages():
            invoke_main(
                self._tray.showMessage,
                notification.title,
                notification.body,
                QSystemTrayIcon.MessageIcon.Information,
                6000,
            )

    def withdraw_notification(self, _tag: str) -> None:
        pass

    def switch_panel(self, button: Any) -> None:
        new_title = button.get_child().get_label()
        panel = self._panels.get(new_title)
        if panel is None:
            return
        if self._stack.currentWidget() is panel.content:
            return
        self._stack.setCurrentWidget(panel.content)
        panel.on_shown()

    def _prepare_settings(self) -> None:
        self._panels["Home"] = HomeSettings(
            self.switch_panel,
            self._dry_run,
            self._cm,
            self._hid_handler,
            self._version,
            self._description_handler,
        )
        self._panels["Base"] = BaseSettings(
            self.switch_panel, self._cm, self._hid_handler, self._description_handler
        )
        self._panels["Dash"] = DashSettings(
            self.switch_panel, self._cm, self._hid_handler, self._settings, self._description_handler
        )
        self._panels["Wheel"] = WheelSettings(
            self.switch_panel, self._cm, self._hid_handler, self._settings, self._description_handler
        )
        self._panels["Wheel Old"] = OldWheelSettings(
            self.switch_panel, self._cm, self._hid_handler, self._settings, self._description_handler
        )
        self._panels["Pedals"] = PedalsSettings(
            self.switch_panel, self._cm, self._hid_handler, self._description_handler
        )
        self._panels["H-Pattern Shifter"] = HPatternSettings(
            self.switch_panel, self._cm, self._settings, self._hid_handler, self._description_handler
        )
        self._panels["Sequential Shifter"] = SequentialSettings(
            self.switch_panel, self._cm, self._hid_handler, self._description_handler
        )
        self._panels["Handbrake"] = HandbrakeSettings(
            self.switch_panel, self._cm, self._hid_handler, self._description_handler
        )
        self._panels["Multifunction Stalks"] = StalksSettings(
            self.switch_panel, self._cm, self._hid_handler, self._settings, self._description_handler
        )
        self._panels["Universal Hub"] = HubSettings(
            self.switch_panel, self._cm, self._description_handler
        )

        self._panels["Presets"] = PresetSettings(
            self.switch_panel,
            self._cm,
            self._settings,
            self._panels["H-Pattern Shifter"],
            self._panels["Multifunction Stalks"],
            self._description_handler,
        )
        self._panels["Presets"].set_application(self)
        self._panels["Generic Devices"] = GenericSettings(
            self.switch_panel, self._settings, self._description_handler
        )

        self._panels["Other"] = OtherSettings(
            self.switch_panel,
            self._cm,
            self._hid_handler,
            self._settings,
            self._version,
            self,
            self._data_path,
            self._description_handler,
        )

        self._panels["Other"].subscribe(
            "brake-calibration-enabled", self._panels["Pedals"].set_brake_calibration_active
        )
        self._panels["Pedals"].set_brake_calibration_active(
            self._panels["Other"].get_brake_valibration_enabled()
        )

        if self._demo:
            for panel in self._panels.values():
                panel.active(-2)
                panel.active(100)
        else:
            for panel in self._panels.values():
                panel.active(-2)

            self._panels["Home"].active(1)
            self._panels["Other"].active(1)
            self._panels["Presets"].active(1)
            self._panels["Generic Devices"].active(1)

        if self._dry_run:
            print("Dry run")
            return

        self._cm.set_write_active()

    def _teardown_tray(self) -> None:
        """Unregister and destroy the KDE StatusNotifierItem cleanly before process exit."""
        tray = self._tray
        self._tray = None
        if tray is not None:
            try:
                tray.hide()
                tray.setContextMenu(None)
                tray.setParent(None)
                tray.deleteLater()
            except RuntimeError:
                pass

        menu = self._tray_menu
        self._tray_menu = None
        self._tray_status_action = None
        self._tray_toggle_action = None
        self._tray_presets_menu = None
        self._tray_presets_action = None
        self._tray_presets_sep = None
        self._tray_preset_group = None
        if menu is not None:
            try:
                menu.close()
                menu.deleteLater()
            except RuntimeError:
                pass

        if hasattr(self, "_qt_app"):
            try:
                self._qt_app.processEvents()
            except RuntimeError:
                pass

    @staticmethod
    def _reap_child_processes(timeout: float = 0.3) -> None:
        """Ensure forked SerialHandler child processes exit so they never hold D-Bus FDs open."""
        for child in mp.active_children():
            child.join(timeout=timeout)
        for child in mp.active_children():
            if child.is_alive():
                try:
                    child.terminate()
                except Exception:
                    pass
                child.join(timeout=0.3)
        for child in mp.active_children():
            if child.is_alive():
                try:
                    child.kill()
                except Exception:
                    pass
                child.join(timeout=0.3)

    def _shutdown(self, *_args: Any) -> None:
        if self._is_shut_down:
            return
        self._is_shut_down = True
        self._restore_signal_handlers()
        if self._instance_guard is not None:
            self._instance_guard.release()
            self._instance_guard = None
        if hasattr(self, "_hid_handler"):
            self._hid_handler.stop()
            for ev in list(getattr(self._hid_handler, "_shutdowns", {}).values()):
                ev.set()
        if hasattr(self, "_panels"):
            presets_panel = self._panels.get("Presets")
            observer = getattr(presets_panel, "_observer", None)
            obs_shutdown = getattr(observer, "_shutdown", None)
            if obs_shutdown is not None:
                obs_shutdown.set()
            generic_panel = self._panels.get("Generic Devices")
            for dev in list(getattr(generic_panel, "_fixed_devices", {}).values()):
                if hasattr(dev, "shutdown"):
                    dev.shutdown()
            for panel in self._panels.values():
                panel.shutdown()
        if hasattr(self, "_cm"):
            for dev in list(getattr(self._cm, "_serial_devices", {}).values()):
                handler = getattr(dev, "serial_handler", None)
                if handler is not None and hasattr(handler, "stop"):
                    handler.stop()
            self._cm.shutdown()
        self._teardown_tray()
        self._reap_child_processes()

    def _activate_default(self) -> SettingsPanel:
        self._panels["Home"].button.set_active(True)
        return self._panels["Home"]

    def _panel_buttons(self) -> list[Any]:
        return [panel.button for panel in self._panels.values()]

    def _present_window(self) -> None:
        if self._window is None:
            return
        if self._window.isMinimized():
            self._window.setWindowState(
                (self._window.windowState() & ~Qt.WindowState.WindowMinimized)
                | Qt.WindowState.WindowActive
            )
        self._window.show()
        self._window.raise_()
        self._window.activateWindow()

    def toggle_window(self) -> None:
        if self._window is None:
            self.on_activate()
            return
        if self._window.isVisible() and not self._window.isMinimized():
            self._window.hide()
        else:
            self._present_window()
        self.refresh_tray_window_action()

    def show_window(self) -> None:
        if self._window is None:
            self.on_activate()
            return
        self._present_window()
        self.refresh_tray_window_action()

    def hide_window(self) -> None:
        if self._window is not None:
            self._window.hide()
        self.refresh_tray_window_action()

    def quit(self) -> None:
        self._quitting = True
        if self._window is not None:
            self._window.close()
        self._shutdown()
        self._qt_app.quit()

    def run(self) -> int:
        if self._already_running:
            return 0
        self._install_signal_handlers()
        self.on_activate()
        try:
            return self._qt_app.exec()
        finally:
            self._shutdown()
