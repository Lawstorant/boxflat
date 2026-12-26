# Copyright (c) 2025, Tomasz Pakuła Using Arch BTW

from boxflat.connection_manager import MozaConnectionManager
from boxflat.settings_handler import SettingsHandler
from boxflat.panels import SettingsPanel
from boxflat.widgets import *
from boxflat.bitwise import *
from threading import Thread, Event
from os import makedirs, remove, environ
from os.path import dirname, join, expanduser
from shutil import copy2

if environ.get("BOXFLAT_UI") != "qt":
    from gi.repository import Gtk, Gio

    # Portal stuff for flatpak autostart
    if environ.get("BOXFLAT_FLATPAK_EDITION") == "true":
        import gi
        gi.require_version("Xdp", "1.0")
        gi.require_version("XdpGtk4", "1.0")
        from gi.repository import Xdp, XdpGtk4


class OtherSettings(SettingsPanel):
    def __init__(self, button_callback,
        cm: MozaConnectionManager,
        hid_handler,
        settings: SettingsHandler,
        version: str,
        application: Adw.Application,
        data_path: str,
        description_handler=None
    ):
        self._version = version
        self._settings = settings
        self._brake_row = None
        self._data_path = data_path

        super().__init__("Other", button_callback,
            connection_manager=cm,
            hid_handler=hid_handler,
            description_handler=description_handler)
        self._application = application


    def prepare_ui(self):
        self.add_preferences_group("Other settings")
        self._add_row(BoxflatSwitchRow("Base Bluetooth", "For the mobile app"),
            "main-set-ble-mode")
        self._current_row.reverse_values()
        self._current_row.set_expression("*85")
        self._current_row.set_reverse_expression("/85")
        self._current_row.subscribe(self._cm.set_setting, "main-set-ble-mode")
        self._cm.subscribe("main-get-ble-mode", self._current_row.set_value)
        self._cm.subscribe_connected("base-limit", self._current_row.set_active)

        self._add_row(BoxflatSwitchRow("Base FH5 compatibility mode", "Please, disable this on Linux"),
            "main-set-compat-mode")
        self._current_row.subscribe(self._cm.set_setting, "main-set-compat-mode")
        self._cm.subscribe("main-get-compat-mode", self._current_row.set_value)
        self._cm.subscribe_connected("main-get-compat-mode", self._current_row.set_present, +1)

        self._add_row(BoxflatSwitchRow("Pedals FH5 compatibility mode", "Please, disable this on Linux"),
            "pedals-compat-mode")
        self._current_row.subscribe(self._cm.set_setting, "pedals-compat-mode")
        self._cm.subscribe("pedals-compat-mode", self._current_row.set_value)
        self._cm.subscribe_connected("pedals-compat-mode", self._current_row.set_present, +1)


        self.add_preferences_group("Application settings")

        self._add_row(BoxflatSwitchRow("Load default preset on application startup"),
            description={
                "description": "Automatically load the default preset when Boxflat starts.",
                "default": "Off",
                "recommended": "Enable if you want your default preset applied at startup."
            })
        self._current_row.set_value(self._settings.read_setting("default-preset-on-startup") or 0)
        self._current_row.subscribe(self._settings.write_setting, "default-preset-on-startup")

        brake_row = BoxflatSwitchRow("Enable Brake Calibration", "Do it at your own risk")
        self._brake_row = brake_row
        self._add_row(brake_row,
            description={
                "description": "Expose brake calibration controls in the Pedals panel.",
                "default": "Off",
                "recommended": "Only enable if you need to recalibrate brake limits; use with care."
            })

        self._register_event("brake-calibration-enabled")
        brake_row.subscribe(self._settings.write_setting, "brake-calibration-enabled")
        brake_row.subscribe(lambda v: self._dispatch("brake-calibration-enabled", v))
        brake_row.set_value(self._settings.read_setting("brake-calibration-enabled"))

        fix_row = BoxflatSwitchRow("Enable Moza detection fixes", "Not needed with Proton 10+")
        self._fix_row = fix_row
        self._add_row(fix_row,
            description={
                "description": "Apply workarounds so some games detect MOZA devices correctly.",
                "default": "Off",
                "recommended": "Disable with Proton 10+ or Wine 10+; enable only if a game still fails to detect the wheel."
            })

        self._register_event("moza-detection-fix-enabled")
        fix_row.subscribe(self._settings.write_setting, "moza-detection-fix-enabled")
        fix_row.subscribe(lambda v: self._dispatch("moza-detection-fix-enabled", v))
        fix_row.subscribe(self._hid_handler.set_detection_fix_enabled)
        fix_row.set_value(self._settings.read_setting("moza-detection-fix-enabled"))

        # Autostart and background stuff
        hidden = BoxflatSwitchRow("Start hidden")
        hidden.set_value(self._settings.read_setting("autostart-hidden") or 0)
        hidden.subscribe(self._settings.write_setting, "autostart-hidden")
        hidden.set_active(False)

        if self._settings.read_setting("background") == None:
            self._settings.write_setting(1, "background")

        background = BoxflatSwitchRow("Run in the background")
        startup = BoxflatSwitchRow("Run on startup")

        background.subscribe(lambda v: hidden.set_active(v + startup.get_value(), offset=-1))
        startup.subscribe(lambda v: hidden.set_active(v + background.get_value(), offset=-1))

        background.set_value(self._settings.read_setting("background") or 0)
        background.subscribe(self._settings.write_setting, "background")
        background.subscribe(lambda v: self._application.hold() if v else self._application.release())

        startup.subscribe(self._handle_autostart)
        startup.subscribe(self._settings.write_setting, "autostart")
        startup.set_value(self._settings.read_setting("autostart") or 0, mute=False)


        self.add_preferences_group("Background settings")
        self._add_row(background,
            description={
                "description": "Keep Boxflat running in the background after the window is closed.",
                "default": "On",
                "recommended": "Enable to keep presets and device handling active."
            })
        self._add_row(startup,
            description={
                "description": "Start Boxflat automatically when you log in.",
                "default": "Off",
                "recommended": "Enable if you want Boxflat available without manually launching it."
            })
        self._add_row(hidden,
            description={
                "description": "Start Boxflat without showing the main window.",
                "default": "Off",
                "recommended": "Enable only when running on startup with background mode active."
            })


    def get_brake_valibration_enabled(self) -> int:
        return self._settings.read_setting("brake-calibration-enabled") or 0


    def enable_custom_commands(self):
        self.add_preferences_group("Custom command")
        self._command = Adw.EntryRow()
        self._command.set_title("Command name")

        self._value = Adw.EntryRow()
        self._value.set_title("Value")

        commands_url = self._version.removesuffix("-flatpak")
        #commands_url = "https://raw.githubusercontent.com/Lawstorant/boxflat/refs/heads/main/data/serial.yml"
        commands_url = f"https://raw.githubusercontent.com/Lawstorant/boxflat/refs/tags/{commands_url}/data/serial.yml"
        #commands_url = f"https://github.com/Lawstorant/boxflat/blob/{commands_url}/data/serial.yml"

        read = BoxflatButtonRow("Execute command")
        read.add_button("Read", self._read_custom)
        read.add_button("Write", self._write_custom)
        read.add_button("Database", self.open_url, commands_url)

        self._add_row(self._command,
            description={
                "description": "Serial command name to read or write.",
                "recommended": "Use names from the serial command database."
            })
        self._add_row(self._value,
            description={
                "description": "Value to send with the write command.",
                "recommended": "Enter a number; click Read first to see the current value."
            })
        self._add_row(read,
            description={
                "description": "Read the current value, write a new value, or open the command database.",
                "recommended": "Use only if you know what the command does."
            })


    def _read_custom(self, *args):
        out = self._cm.get_setting(self._command.get_text())
        if out == -1:
            out = "Error/Command not found"
        self._value.set_text(str(out))


    def _write_custom(self, *args):
        com = self._command.get_text()
        val = eval(self._value.get_text())
        self._cm.set_setting(val, com)


    def _handle_autostart(self, enabled: int) -> None:
        if environ["BOXFLAT_FLATPAK_EDITION"] == "true":
            self._autostart_flatpak(enabled)
            return

        self._autostart_native(enabled)


    def _autostart_native(self, enabled: bool) -> None:
        is_qt = environ.get("BOXFLAT_UI") == "qt"
        src_name = "autostart-qt.desktop" if is_qt else "autostart.desktop"
        dst_name = "boxflat-qt.desktop" if is_qt else "boxflat.desktop"
        autostart_path = expanduser(f"~/.config/autostart/{dst_name}")
        if enabled:
            makedirs(dirname(autostart_path), exist_ok=True)
            copy2(join(self._data_path, src_name), autostart_path)
            # Prevent both GTK and Qt Boxflat from autostarting simultaneously on /dev/ttyACM0.
            if is_qt:
                from boxflat.ui_qt.conflicts import cleanup_conflicting_autostart_files
                cleanup_conflicting_autostart_files(is_qt=True)
            else:
                for other_name in ("boxflat-qt.desktop", "io.github.sexol123.boxflat-qt.desktop"):
                    try:
                        remove(expanduser(f"~/.config/autostart/{other_name}"))
                    except OSError:
                        pass
        else:
            try:
                remove(autostart_path)
            except OSError:
                pass


    def _autostart_flatpak(self, enabled: bool) -> None:
        Xdp.Portal().request_background(
            None,
            "Run Boxflat on startup",
            ["boxflat", "--autostart"],
            Xdp.BackgroundFlags.AUTOSTART if enabled else Xdp.BackgroundFlags.NONE,
            None,
            lambda p, t: p.request_background_finish(t)
        )
