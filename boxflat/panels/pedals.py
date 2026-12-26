# Copyright (c) 2025, Tomasz Pakuła Using Arch BTW

from boxflat.panels.settings_panel import SettingsPanel
from boxflat.connection_manager import MozaConnectionManager
from boxflat.widgets import *
from boxflat.hid_handler import MozaAxis, AxisData
from boxflat.curve import CurveGuard

class PedalsSettings(SettingsPanel):
    def __init__(self, button_callback, connection_manager: MozaConnectionManager, hid_handler, description_handler=None):
        self._brake_calibration_row = None
        self._curve_rows: dict[str, BoxflatEqRow] = {}
        self._curve_guards: dict[str, CurveGuard] = {}

        self._presets = [
            [20, 40, 60, 80, 100], # Linear
            [ 8, 24, 76, 92, 100], # S Curve
            [ 6, 14, 28, 54, 100], # Exponential
            [46, 72, 86, 94, 100]  # Parabolic
        ]

        super().__init__("Pedals", button_callback, connection_manager, hid_handler, description_handler)
        self._cm.subscribe_connected("pedals-throttle-dir", self.active)


    def set_brake_calibration_active(self, active: int):
        self._brake_calibration_row.set_active(active)


    def prepare_ui(self):
        self.add_view_stack()
        for pedal in [MozaAxis.THROTTLE, MozaAxis.BRAKE, MozaAxis.CLUTCH]:
            self._prepare_pedal(pedal)


    def _prepare_pedal(self, pedal: AxisData):
        self.add_preferences_page(pedal.name.title())
        self.add_preferences_group(f"{pedal.name.title()} Curve", level_bar=1)
        self._current_group.set_bar_max(65_534)
        self._hid_handler.subscribe(pedal.name, self._current_group.set_bar_level)

        self._curve_rows[pedal.name] = BoxflatEqRow("", 5, suffix="%")
        self._curve_guards[pedal.name] = CurveGuard()
        self._add_row(self._curve_rows[pedal.name],
            description={
                "description": f"{pedal.name.title()} response curve from raw input to game output.",
                "recommended": "Linear for a 1:1 response; use other presets only if you need a specific feel."
            })
        self._current_row.add_marks(20, 40, 60, 80)
        self._current_row.add_labels("20%", "40%", "60%", "80%", "100%")
        self._current_row.set_height(280)
        self._current_row.add_buttons("Linear", "S Curve", "Exponential", "Parabolic")
        # self._current_row.set_button_value(-1)
        self._curve_rows[pedal.name].set_height(290)
        self._current_row.subscribe(self._set_curve_preset, pedal.name)
        for i in range(5):
            command = f"pedals-{pedal.name}-y{i+1}"
            self._curve_rows[pedal.name].subscribe_slider(i, self._set_curve_point, i, pedal.name)
            self._cm.subscribe(command, self._get_curve, i, pedal.name)
            self._curve_rows[pedal.name].set_slider_tooltip_from_description(
                i, self._description_handler.get_description(command))

        self.add_preferences_group(f"{pedal.name.title()} Range")
        self._add_row(BoxflatSliderRow("Range Start", suffix="%"),
            f"pedals-{pedal.name}-min")
        self._current_row.add_marks(20, 40, 60, 80)
        self._current_row.set_slider_width(380)
        self._current_row.subscribe(self._cm.set_setting, f"pedals-{pedal.name}-min")
        self._cm.subscribe(f"pedals-{pedal.name}-min", self._current_row.set_value)

        self._add_row(BoxflatSliderRow("Range End", suffix="%"),
            f"pedals-{pedal.name}-max")
        self._current_row.add_marks(20, 40, 60, 80)
        self._current_row.set_slider_width(380)
        self._current_row.subscribe(self._cm.set_setting, f"pedals-{pedal.name}-max")
        self._cm.subscribe(f"pedals-{pedal.name}-max", self._current_row.set_value)

        if pedal == MozaAxis.BRAKE:
            self._add_row(BoxflatSliderRow("Sensor ratio", suffix="%", subtitle="0% = Only Angle Sensor\n100% = Only Load Cell"),
                "pedals-brake-angle-ratio")
            self._current_row.add_marks(25, 50, 75)
            self._current_row.subscribe(self._cm.set_setting, "pedals-brake-angle-ratio")
            self._cm.subscribe("pedals-brake-angle-ratio", self._current_row.set_value)

        self.add_preferences_group("Misc")
        self._add_row(BoxflatSwitchRow("Reverse Direction"),
            f"pedals-{pedal.name}-dir")
        self._current_row.subscribe(self._cm.set_setting, f"pedals-{pedal.name}-dir")
        self._cm.subscribe(f"pedals-{pedal.name}-dir", self._current_row.set_value)

        self._add_row(BoxflatCalibrationRow("Calibration", f"Fully depress {pedal.name} once"),
            description={
                "description": f"Calibrate the {pedal.name} pedal input range.",
                "recommended": "Fully depress the pedal once, then press Calibrate."
            })
        self._current_row.subscribe("calibration-start", self._cm.set_setting, f"pedals-{pedal.name}-calibration-start", True)
        self._current_row.subscribe("calibration-stop", self._cm.set_setting, f"pedals-{pedal.name}-calibration-stop", True)
        if pedal == MozaAxis.BRAKE:
            self._brake_calibration_row = self._current_row

        self.add_preferences_group()
        self._add_row(BoxflatButtonRow("Restore default settings", "Reset"),
            description={
                "description": f"Reset the {pedal.name} pedal curve, range, direction, and sensor ratio to their default values.",
                "recommended": "Use this if the pedal response feels wrong after tuning."
            })
        self._current_row.subscribe(lambda v: self.reset(pedal.name))


    def _set_curve_preset(self, value: int, pedal: str):
        self._set_curve(self._presets[value], pedal)


    def _set_curve_point(self, value: int, index: int, pedal: str):
        row = self._curve_rows[pedal]
        clamped = self._curve_guards[pedal].clamp_local_point(
            index, value, row.get_sliders_value()
        )
        if clamped != int(value):
            row.set_slider_value(clamped, index, mute=True)

        self._cm.set_setting(clamped, f"pedals-{pedal}-y{index+1}")


    def _set_curve(self, values: list, pedal: str):
        normalized = self._curve_guards[pedal].apply_local_curve(values)
        self._curve_rows[pedal].set_sliders_value(normalized, mute=True)
        for index, value in enumerate(normalized):
            self._cm.set_setting(value, f"pedals-{pedal}-y{index+1}")


    def _get_curve(self, value: int, sindex: int, pedal: str):
        guard = self._curve_guards[pedal]
        result = guard.receive(sindex, value)
        if not result.accepted:
            return

        row = self._curve_rows[pedal]
        if result.repaired_values is not None:
            for index, new_value in result.repair_writes:
                self._cm.set_setting(new_value, f"pedals-{pedal}-y{index+1}")
            row.set_sliders_value(result.repaired_values, mute=True)
            if hasattr(self, "show_toast"):
                self.show_toast(f"Repaired non-monotonic {pedal} response curve", 2)
        else:
            row.set_slider_value(result.value, sindex)

        values = result.complete_values
        index = self._presets.index(values) if values in self._presets else -1
        row.set_button_value(index)


    def reset(self, pedal: str, *_) -> None:
        self._set_curve_preset(0, pedal)

        self._cm.set_setting(0, f"pedals-{pedal}-min")
        self._cm.set_setting(100, f"pedals-{pedal}-max")
        self._cm.set_setting(0, f"pedals-{pedal}-dir")
        if pedal == MozaAxis.BRAKE.name:
            self._cm.set_setting(50, "pedals-brake-angle-ratio")
