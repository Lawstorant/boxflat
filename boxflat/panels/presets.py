# Copyright (c) 2025, Tomasz Pakuła Using Arch BTW

from .settings_panel import SettingsPanel
from .h_pattern import HPatternSettings
from .stalks import StalksSettings
from boxflat.connection_manager import MozaConnectionManager
from boxflat.widgets import *
from boxflat.preset_handler import MozaPresetHandler
from boxflat.settings_handler import SettingsHandler
import os
from threading import Thread
from time import sleep

if os.environ.get("BOXFLAT_UI") != "qt":
    from gi.repository.Gio import Notification, NotificationPriority

class PresetSettings(SettingsPanel):
    def __init__(self, button_callback, connection_manager: MozaConnectionManager, settings: SettingsHandler,
                 hpattern: HPatternSettings, stalks: StalksSettings, description_handler=None):
        self._settings = settings

        self._hpattern = hpattern
        self._stalks = stalks

        self._includes = {}
        self._name_row = Adw.EntryRow()
        self._name_row.set_title("Preset Name")

        self._save_row = None
        self._presets_path = os.path.join(self._settings.get_path(), "presets")
        self._presets_list_group = None
        self._presets = []
        self._default_preset = None
        super().__init__("Presets", button_callback, connection_manager, description_handler=description_handler)
        self.list_presets()

        if self._settings.read_setting("default-preset-on-startup"):
            Thread(target=self._load_default, args=[5], daemon=True).start()


    def prepare_ui(self):
        self.add_preferences_group("Saving")
        self._current_group.set_description("Doesn't overwrite unavailable devices")
        self._add_row(self._name_row,
            description={
                "description": "Name for the preset being saved.",
                "recommended": "Use a descriptive name that identifies the car or game."
            })

        expander = Adw.ExpanderRow(title="Include Devices")
        self._add_row(expander,
            description={
                "description": "Choose which device settings are included when saving or loading this preset.",
                "recommended": "Include only the devices you want the preset to control."
            })

        row = BoxflatSwitchRow("Base")
        expander.add_row(row)
        row.set_value(1)
        row.set_value(self._settings.read_setting("presets-include-base"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-base"))
        row.subscribe(self._settings.write_setting, "presets-include-base")
        self._cm.subscribe_connected("base-limit", row.set_active, 1, True)
        self._includes["base"] = row.get_value

        row = BoxflatSwitchRow("Dash")
        expander.add_row(row)
        row.set_value(1)
        row.set_value(self._settings.read_setting("presets-include-dash"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-dash"))
        row.subscribe(self._settings.write_setting, "presets-include-dash")
        self._cm.subscribe_connected("dash-rpm-indicator-mode", row.set_active, 1, True)
        self._includes["dash"] = row.get_value

        row = BoxflatSwitchRow("Dash Colors")
        expander.add_row(row)
        row.set_value(1)
        row.set_value(self._settings.read_setting("presets-include-dash-color"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-dash-color"))
        row.subscribe(self._settings.write_setting, "presets-include-dash-color")
        self._cm.subscribe_connected("dash-rpm-indicator-mode", row.set_active, 1, True)
        self._includes["dash-colors"] = row.get_value

        row = BoxflatSwitchRow("Wheel")
        expander.add_row(row)
        row.set_value(1)
        row.set_value(self._settings.read_setting("presets-include-wheel"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-wheel"))
        row.subscribe(self._settings.write_setting, "presets-include-wheel")
        self._cm.subscribe_connected("wheel-telemetry-mode", row.set_active, 1, True)
        self._includes["wheel"] = row.get_value

        row = BoxflatSwitchRow("Wheel Colors")
        expander.add_row(row)
        row.set_value(0)
        row.set_value(self._settings.read_setting("presets-include-wheel-colors"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-wheel-colors"))
        row.subscribe(self._settings.write_setting, "presets-include-wheel-colors")
        self._cm.subscribe_connected("wheel-telemetry-mode", row.set_active, 1, True)
        self._includes["wheel-colors"] = row.get_value

        row = BoxflatSwitchRow("Pedals")
        expander.add_row(row)
        row.set_value(1)
        row.set_value(self._settings.read_setting("presets-include-pedals"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-pedals"))
        row.subscribe(self._settings.write_setting, "presets-include-pedals")
        self._cm.subscribe_connected("pedals-throttle-dir", row.set_active, 1, True)
        self._includes["pedals"] = row.get_value

        row = BoxflatSwitchRow("H-Pattern Shifter")
        expander.add_row(row)
        row.set_value(0)
        row.set_active(0)
        row.set_value(self._settings.read_setting("presets-include-hpattern"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-hpattern"))
        row.subscribe(self._settings.write_setting, "presets-include-hpattern")
        self._hpattern.subscribe("active", row.set_active, 0, True)
        self._hpattern.subscribe("active", row.set_present)
        self._includes["hpattern"] = row.get_value

        row = BoxflatSwitchRow("Sequential Shifter")
        expander.add_row(row)
        row.set_value(1)
        row.set_value(self._settings.read_setting("presets-include-sequential"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-sequential"))
        row.subscribe(self._settings.write_setting, "presets-include-sequential")
        self._cm.subscribe_connected("sequential-output-y", row.set_active, 1, True)
        self._includes["sequential"] = row.get_value

        row = BoxflatSwitchRow("Handbrake")
        expander.add_row(row)
        row.set_value(1)
        row.set_value(self._settings.read_setting("presets-include-handbrake"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-handbrake"))
        row.subscribe(self._settings.write_setting, "presets-include-handbrake")
        self._cm.subscribe_connected("handbrake-direction", row.set_active, 1, True)
        self._includes["handbrake"] = row.get_value

        row = BoxflatSwitchRow("Multifunction Stalks")
        expander.add_row(row)
        row.set_value(0)
        row.set_active(0)
        row.set_value(self._settings.read_setting("presets-include-stalks"))
        row.set_tooltip_from_description(self._description_handler.get_description("presets-include-stalks"))
        row.subscribe(self._settings.write_setting, "presets-include-stalks")
        self._stalks.subscribe("active", row.set_active, 0, True)
        self._stalks.subscribe("active", row.set_present)
        self._includes["stalks"] = row.get_value

        self._observer = process_handler.ProcessObserver()
        self._observer.subscribe("no-games", self._load_default)

        if Adw.get_minor_version() >= 6:
            self._save_row = Adw.ButtonRow(title="Save")
            self._save_row.add_css_class("suggested-action")
            self._save_row.set_end_icon_name("document-save-symbolic")
            self._add_row(self._save_row,
                description={
                    "description": "Save the current device settings as a preset with the given name.",
                    "recommended": "Make sure the desired devices are included before saving."
                })
            self._save_row.connect("activated", self._save_preset)
            self._save_row.connect("activated", lambda v: expander.set_expanded(False))
            self._name_row.connect("notify::text-length", lambda e, *args: self._save_row.set_sensitive(e.get_text_length()))
            self._save_row.set_sensitive(False)

        # compatibility with libadwaita older than 1.6
        else:
            self._save_row = BoxflatButtonRow("Save preset", "Save")
            self._add_row(self._save_row,
                description={
                    "description": "Save the current device settings as a preset with the given name.",
                    "recommended": "Make sure the desired devices are included before saving."
                })
            self._current_row.subscribe(self._save_preset)
            self._current_row.subscribe(lambda v: expander.set_expanded(False))
            self._current_row.set_active(False)
            self._name_row.connect("notify::text-length", lambda e, *args: self._save_row.set_active(e.get_text_length()))



    def _save_preset(self, *rest):
        self.show_toast(f"Saving preset \"{self._name_row.get_text()}\"", 1.5)
        self._save_row.set_sensitive(False)

        pm = MozaPresetHandler(self._cm)
        pm.set_path(self._presets_path)
        pm.set_name(self._name_row.get_text())

        pm.subscribe(lambda *_: GLib.idle_add(self.list_presets))
        pm.subscribe(self._activate_save)

        for key, method in self._includes.items():
            if method():
                pm.add_device_settings(key)

        pm.set_hpattern_settings(self._hpattern.get_settings())
        pm.set_stalks_settings(self._stalks.get_settings())

        pm.save_preset()


    def _activate_save(self, *rest):
        GLib.idle_add(self._save_row.set_sensitive, True)


    def _load_preset(self, preset_name: str, automatic=False, default=False):
        preset_name = preset_name.removesuffix(".yml")
        print(f"Loading preset \"{preset_name}\"")

        GLib.idle_add(self._name_row.set_text, preset_name)
        pm = MozaPresetHandler(self._cm)
        pm.set_path(self._presets_path)
        pm.set_name(preset_name)
        pm.load_preset(self._hpattern, self._stalks)

        if self._application is not None and hasattr(self._application, "set_active_preset"):
            self._application.set_active_preset(preset_name)

        if not automatic and not default:
            if os.environ.get("BOXFLAT_UI") == "qt":
                self.show_toast(f"Loaded preset \"{preset_name}\"", 2)
            return

        notif = Notification()
        app = self._application

        notif.set_title(f"Detected: {pm.get_linked_process()}" if automatic else "No games detected")
        notif.set_body(f"Loading {"default" if default else ""} preset: {preset_name}")
        notif.set_priority(NotificationPriority.NORMAL)

        app.send_notification("preset", notif)
        sleep(10)
        app.withdraw_notification("preset")


    def _delete_preset(self, preset_name: str, *args):
        filepath = os.path.join(self._presets_path, preset_name)

        if not os.path.isfile(filepath):
            filepath += ".yml"

        if not os.path.isfile(filepath):
            return

        os.remove(filepath)
        self.list_presets()


    def on_shown(self):
        # Reload presets from disk every time the panel is opened
        self.list_presets()


    def list_presets(self, *rest):
        self.remove_preferences_group(self._presets_list_group)

        self.add_preferences_group("Preset list")
        self._presets_list_group = self._current_group

        refresh = Gtk.Button()
        refresh.set_icon_name("view-refresh-symbolic")
        refresh.add_css_class("flat")
        refresh.set_valign(Gtk.Align.CENTER)
        refresh.set_tooltip_text("Reload presets from disk")
        refresh.connect("clicked", lambda *_: self.list_presets())
        self._presets_list_group.set_header_suffix(refresh)

        if os.environ.get("BOXFLAT_UI") == "qt":
            import_row = BoxflatButtonRow("Preset files", subtitle="Import a .yml preset from disk or open the presets folder")
            import_row.add_button("Import", self._import_preset_dialog, False)
            import_row.add_button("Open Folder", self._open_presets_folder)
            self._add_row(import_row,
                description={
                    "description": "Import a Boxflat .yml preset file from anywhere on your computer or open the presets folder.",
                    "recommended": "Import a shared .yml preset file and then click Load to apply it to your Moza hardware."
                })

        self._observer.deregister_all_processes()
        self._default_preset = None

        if not os.path.exists(self._presets_path):
            if os.environ.get("BOXFLAT_UI") == "qt":
                self._add_row(BoxflatLabelRow("No presets saved yet", "Save your current settings above or import a .yml preset"))
            return

        files = os.listdir(self._presets_path)
        files.sort()

        pm = MozaPresetHandler(None)
        pm.set_path(self._presets_path)

        preset_count = 0
        for file in files:
            filepath = os.path.join(self._presets_path, file)
            if not os.path.isfile(filepath):
                continue

            preset_count += 1
            preset_name = file.removesuffix(".yml")
            row = BoxflatButtonRow(preset_name)
            row.set_tooltip_from_description({
                "description": f"Load or configure the '{preset_name}' preset.",
                "recommended": "Load applies settings immediately; Settings changes the preset metadata."
            })
            load_btn = row.add_button("Load", self._load_preset, file)
            if os.environ.get("BOXFLAT_UI") == "qt":
                load_btn.add_css_class("suggested-action")
            row.add_button("Settings", self._show_preset_dialog, file)
            # row.add_button("Delete", self._delete_preset, file).add_css_class("destructive-action")
            self._add_row(row)

            pm.set_name(file)
            process = pm.get_linked_process()
            self._observer.register_process(process)
            self._observer.subscribe(process, self._load_preset, preset_name, True)

            if pm.is_default():
                print(f"Found default preset: {preset_name}")
                self._default_preset = preset_name
                self._presets_list_group.set_description(f"Default: {preset_name}")

        if preset_count == 0 and os.environ.get("BOXFLAT_UI") == "qt":
            self._add_row(BoxflatLabelRow("No presets saved yet", "Save your current settings above or import a .yml preset"))

        if self._application is not None and hasattr(self._application, "refresh_tray_presets"):
            GLib.idle_add(self._application.refresh_tray_presets)

    def _import_preset_dialog(self, load_after: bool = False):
        from PyQt6.QtWidgets import QFileDialog
        from boxflat.ui_qt.presets_io import import_preset_file

        file_path, _ = QFileDialog.getOpenFileName(
            self._content,
            "Import Boxflat Preset",
            os.path.expanduser("~"),
            "Boxflat Presets (*.yml *.yaml);;All Files (*)",
        )
        if not file_path:
            return
        try:
            dest = import_preset_file(file_path, self._presets_path)
        except Exception as exc:
            self.show_toast(f"Failed to import preset: {exc}", 3)
            return

        self.list_presets()
        preset_name = dest.stem
        if load_after:
            self._load_preset(dest.name)
            self.show_toast(f"Imported and loaded \"{preset_name}\"", 2)
        else:
            self.show_toast(f"Imported preset \"{preset_name}\"", 2)

    def _open_presets_folder(self):
        os.makedirs(self._presets_path, exist_ok=True)
        self.open_url(f"file://{os.path.abspath(self._presets_path)}")


    def _handle_preset_save(self, file_name: str):
        if not os.path.exists(self._presets_path):
            return

        files = os.listdir(self._presets_path)
        pm = MozaPresetHandler(None)
        pm.set_path(self._presets_path)
        pm.set_name(file_name)

        if not pm.is_default():
            self.list_presets()
            return

        for file in files:
            if file_name in file:
                continue

            filepath = os.path.join(self._presets_path, file)
            if not os.path.isfile(filepath):
                continue

            pm.set_name(file)
            pm.set_default(False)

        self.list_presets()


    def _show_preset_dialog(self, file_name: str):
        if not file_name:
            return

        if file_name == "":
            return

        dialog = BoxflatPresetDialog(self._presets_path, file_name)
        dialog.subscribe("save", self._handle_preset_save)
        dialog.subscribe("delete", self._delete_preset)
        dialog.present(self._content)


    def _load_default(self, delay: int=0) -> None:
        if not self._default_preset:
            print("No default preset to load")
            return

        if delay > 0:
            sleep(delay)

        print(f"Loading default preset: {self._default_preset}")
        self._load_preset(self._default_preset, default=True)
