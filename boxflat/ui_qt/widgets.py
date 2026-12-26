# Copyright (c) 2026, Boxflat Qt/KDE contributors
# Based on Boxflat by Tomasz Pakuła (GPL-3.0-only)
"""Qt6 / KDE Plasma native implementations of Boxflat widgets."""

from __future__ import annotations

import ast
import operator
import re
from math import ceil, floor
from threading import Event, Lock, Thread
from time import sleep
from typing import Any, Callable

from PyQt6.QtCore import QEvent, QSize, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QDesktopServices, QPainter, QPalette, QPen
from PyQt6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QStyle,
    QStyleOptionSlider,
    QVBoxLayout,
    QWidget,
)

from boxflat import process_handler
from boxflat.preset_handler import MozaPresetHandler
from boxflat.subscription import EventDispatcher, SimpleEventDispatcher, SubscriptionList
from boxflat.ui_qt.branding import (
    APP_LICENSE,
    APP_NAME,
    FFB_DRIVER_URL,
    FORK_AUTHOR,
    FORK_COPYRIGHT,
    FORK_ISSUES_URL,
    FORK_REPO_URL,
    UDEV_GUIDE_URL,
    UPSTREAM_AUTHOR,
    UPSTREAM_COPYRIGHT,
    UPSTREAM_URL,
    format_version_label,
)
from boxflat.ui_qt.runtime import (
    Notification,
    NotificationPriority,
    app_icon,
    invoke_main,
    kde_icon,
)


PICKER_COLORS = 8
MOZA_RPM_LEDS = 10
MOZA_RGB_BUTTONS = 10
MOZA_FLAG_LEDS = 6

# Exact Moza wheel button palette from upstream data/style.css (.c0 .. .c7)
BUTTON_PALETTE_HEX = [
    "#cf2727",
    "#dfa500",
    "#dfdf3a",
    "#3a903a",
    "#00d0d0",
    "#3a3aff",
    "#802080",
    "#dddddd",
]


_SAFE_BIN_OPS: dict[type[ast.operator], Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}
_SAFE_UNARY_OPS: dict[type[ast.unaryop], Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def _eval_arithmetic_ast(node: ast.AST, value: float) -> float:
    if isinstance(node, ast.Expression):
        return _eval_arithmetic_ast(node.body, value)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.Name) and node.id == "value":
        return value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY_OPS:
        return _SAFE_UNARY_OPS[type(node.op)](_eval_arithmetic_ast(node.operand, value))
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BIN_OPS:
        left = _eval_arithmetic_ast(node.left, value)
        right = _eval_arithmetic_ast(node.right, value)
        return _SAFE_BIN_OPS[type(node.op)](left, right)
    raise ValueError(f"Unsupported AST node in transform expression: {type(node).__name__}")


def _safe_eval_expr(value: Any, expr: str) -> float:
    """Safely evaluate upstream Boxflat arithmetic transforms without eval().

    Supports both simple ('/2', '*10', '+1') and compound panel expressions
    such as '*(400/9)-(400/9)+100', '*22+56', '*4 + 10', and '*-1 +20'.
    """
    num = float(value)
    try:
        tree = ast.parse(f"value{expr}", mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid transform expression: {expr!r}") from exc
    return _eval_arithmetic_ast(tree, num)


class QtToggleSwitch(QAbstractButton):
    """Compact KDE Breeze palette-aware toggle switch."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(42, 22)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self) -> QSize:
        return QSize(42, 22)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        palette = self.palette()
        enabled = self.isEnabled()
        checked = self.isChecked()
        if not enabled:
            painter.setOpacity(0.45)

        track_color = palette.color(
            QPalette.ColorGroup.Active if enabled else QPalette.ColorGroup.Disabled,
            QPalette.ColorRole.Highlight if checked else QPalette.ColorRole.Mid,
        )
        thumb_color = palette.color(
            QPalette.ColorGroup.Active if enabled else QPalette.ColorGroup.Disabled,
            QPalette.ColorRole.Base,
        )
        border_color = palette.color(
            QPalette.ColorGroup.Active if enabled else QPalette.ColorGroup.Disabled,
            QPalette.ColorRole.Dark,
        )

        rect = self.rect().adjusted(1, 1, -1, -1)
        radius = rect.height() / 2.0

        painter.setPen(QPen(border_color, 1))
        painter.setBrush(track_color)
        painter.drawRoundedRect(rect, radius, radius)

        margin = 3
        diameter = self.height() - margin * 2
        x = self.width() - diameter - margin if checked else margin
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(thumb_color)
        painter.drawEllipse(x, margin, diameter, diameter)
        painter.end()


class _LabelProxy:
    """Small proxy so ``button.get_child().get_label()`` works identically to GTK."""

    def __init__(self, button: QPushButton) -> None:
        self._button = button

    def get_label(self) -> str:
        return self._button.text()


class QtCompatButton(QPushButton):
    """QPushButton with GTK-compatible helper methods expected by Boxflat panels."""

    def __init__(self, label: str = "", parent: QWidget | None = None) -> None:
        super().__init__(label, parent)
        self._css_classes: set[str] = set()
        self._label_proxy = _LabelProxy(self)

    def get_child(self) -> _LabelProxy:
        return self._label_proxy

    def set_sensitive(self, sensitive: bool) -> None:
        invoke_main(self.setEnabled, bool(sensitive))

    def get_sensitive(self) -> bool:
        return self.isEnabled()

    def set_visible(self, visible: bool) -> None:
        invoke_main(self.setVisible, bool(visible))

    def get_visible(self) -> bool:
        return self.isVisible()

    def set_active(self, active: bool) -> None:
        invoke_main(self.setChecked, bool(active))

    def get_active(self) -> bool:
        return self.isChecked()

    def set_icon_name(self, icon_name: str) -> None:
        self.setIcon(kde_icon(icon_name))

    def set_valign(self, _align: Any) -> None:
        pass

    def set_tooltip_text(self, text: str) -> None:
        self.setToolTip(text or "")

    def set_size_request(self, width: int, height: int) -> None:
        if width > 0:
            self.setMinimumWidth(width)
        if height > 0:
            self.setMinimumHeight(height)

    def add_css_class(self, css_class: str) -> None:
        self._css_classes.add(css_class)
        if css_class == "flat":
            self.setFlat(True)
        elif css_class == "suggested-action":
            self.setProperty("boxflatRole", "suggested")
            self.style().unpolish(self)
            self.style().polish(self)
        elif css_class == "destructive-action":
            self.setProperty("boxflatRole", "destructive")
            self.style().unpolish(self)
            self.style().polish(self)

    def remove_css_class(self, css_class: str) -> None:
        self._css_classes.discard(css_class)
        if css_class == "flat":
            self.setFlat(False)
        elif css_class in ("suggested-action", "destructive-action"):
            self.setProperty("boxflatRole", None)
            self.style().unpolish(self)
            self.style().polish(self)

    def connect(self, signal_name: str, callback: Callable[..., Any], *args: Any) -> None:
        if signal_name == "clicked":
            self.clicked.connect(lambda _checked=False: callback(self, *args))
        elif signal_name == "toggled":
            self.toggled.connect(lambda _checked=False: callback(self, *args))


class BoxflatRow(QFrame, SimpleEventDispatcher):
    """Base row widget matching upstream BoxflatRow semantics with KDE FormCard layout."""

    activated = pyqtSignal(object)

    def __init__(self, title: str = "", subtitle: str = "", init_adw: bool = True) -> None:
        QFrame.__init__(self)
        SimpleEventDispatcher.__init__(self)

        self._cooldown = 0
        self._mute = Event()
        self._shutdown = False
        self._expression = "*1"
        self._reverse_expression = "*1"
        self._active = True
        self._cooldown_increment = 1
        self._activatable = False
        self._css_classes: set[str] = set()

        self.setObjectName("BoxflatRow")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self._outer_layout = QVBoxLayout(self)
        self._outer_layout.setContentsMargins(14, 10, 14, 10)
        self._outer_layout.setSpacing(8)

        self._header_widget = QWidget(self)
        self._header_layout = QHBoxLayout(self._header_widget)
        self._header_layout.setContentsMargins(0, 0, 0, 0)
        self._header_layout.setSpacing(12)

        self._text_box = QVBoxLayout()
        self._text_box.setContentsMargins(0, 0, 0, 0)
        self._text_box.setSpacing(2)

        self._title_label = QLabel(self._header_widget)
        self._title_label.setWordWrap(True)
        self._subtitle_label = QLabel(self._header_widget)
        self._subtitle_label.setObjectName("BoxflatSubtitle")
        self._subtitle_label.setWordWrap(True)
        self._subtitle_label.setVisible(False)

        self._text_box.addWidget(self._title_label)
        self._text_box.addWidget(self._subtitle_label)

        self._header_layout.addLayout(self._text_box, 1)

        self._suffix_layout = QHBoxLayout()
        self._suffix_layout.setContentsMargins(0, 0, 0, 0)
        self._suffix_layout.setSpacing(6)
        self._header_layout.addLayout(self._suffix_layout, 0)

        self._outer_layout.addWidget(self._header_widget)

        self.set_title(title)
        self.set_subtitle(subtitle)
        self.set_sensitive(True)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if (
            self._activatable
            and self.isEnabled()
            and event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.activated.emit(self)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def set_title(self, title: str) -> None:
        text = "" if title is None else str(title)
        invoke_main(self._apply_title, text)

    def _apply_title(self, text: str) -> None:
        self._title_label.setText(text)
        self._title_label.setVisible(bool(text))

    def get_title(self) -> str:
        return self._title_label.text()

    def set_subtitle(self, subtitle: str) -> None:
        text = "" if subtitle is None else str(subtitle)
        invoke_main(self._apply_subtitle, text)

    def _apply_subtitle(self, text: str) -> None:
        self._subtitle_label.setText(text)
        self._subtitle_label.setVisible(bool(text))

    def get_subtitle(self) -> str:
        return self._subtitle_label.text()

    def set_activatable(self, activatable: bool) -> None:
        self._activatable = bool(activatable)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if self._activatable
            else Qt.CursorShape.ArrowCursor
        )

    def set_sensitive(self, sensitive: bool) -> None:
        invoke_main(self.setEnabled, bool(sensitive))

    def get_sensitive(self) -> bool:
        return self.isEnabled()

    def set_visible(self, visible: bool) -> None:
        invoke_main(self.setVisible, bool(visible))

    def get_visible(self) -> bool:
        return self.isVisible()

    def add_css_class(self, css_class: str) -> None:
        self._css_classes.add(css_class)

    def remove_css_class(self, css_class: str) -> None:
        self._css_classes.discard(css_class)

    def set_size_request(self, width: int, height: int) -> None:
        if width > 0:
            self.setMinimumWidth(min(width, 520))
        if height > 0:
            self.setMinimumHeight(height)

    def set_width(self, width: int) -> None:
        if width > 0:
            self.setMinimumWidth(min(width, 520))
        else:
            self.setMinimumWidth(0)

    def get_active(self) -> bool:
        return self._active

    def disable_cooldown(self) -> None:
        self._cooldown_increment = 0

    def set_active(self, value: Any = 1, offset: int = 0, hide_inactive: bool = False) -> bool:
        if value is None:
            return False

        enabled = bool(int(value) + offset > 0)
        if enabled != self.get_active():
            self._active = enabled
            invoke_main(self.setEnabled, enabled)
            if hide_inactive:
                invoke_main(self.setVisible, enabled)
            return True
        return False

    def set_present(self, value: Any, offset: int = 0) -> None:
        if isinstance(value, list):
            value = value[0]
        if value is None:
            return
        invoke_main(self.setVisible, int(value) + offset > 0)

    def get_present(self) -> bool:
        return not self.isHidden()

    def mute(self, value: bool = True) -> None:
        if value:
            self._mute.set()
        else:
            self.unmute()

    def unmute(self) -> None:
        self._mute.clear()

    def get_value(self) -> int:
        return 0

    def get_raw_value(self) -> int:
        return self.get_value()

    def set_value(self, value: Any, mute: bool = True) -> None:
        if value is None:
            return
        if self.cooldown():
            return
        invoke_main(self.__set_value_helper, value, mute)

    def set_value_directly(self, value: Any) -> None:
        if value is None:
            return
        invoke_main(self.__set_value_helper, value, False)

    def __set_value_helper(self, value: Any, mute: bool = True) -> None:
        if mute:
            self._mute.set()
        try:
            self._set_value(value)
        finally:
            if mute:
                self._mute.clear()

    def _set_value(self, value: Any) -> None:
        pass

    def _set_widget(self, widget: QWidget) -> None:
        self.add_suffix(widget)

    def add_suffix(self, widget: QWidget) -> None:
        self._suffix_layout.addWidget(widget)

    def _notify(self, *rest: Any) -> None:
        if self._mute.is_set():
            return
        self._cooldown = self._cooldown_increment
        self._dispatch(self.get_value())

    def set_expression(self, expr: str) -> None:
        self._expression = expr

    def set_reverse_expression(self, expr: str) -> None:
        self._reverse_expression = expr

    def shutdown(self) -> None:
        self._shutdown = True

    @staticmethod
    def _format_description(description: dict) -> str:
        lines = [description.get("description", "")]
        for key in ("range", "default", "recommended"):
            if key in description:
                lines.append(f"{key.capitalize()}: {description[key]}")
        return "\n\n".join(line for line in lines if line)

    def set_tooltip_text(self, text: str) -> None:
        self.setToolTip(text or "")

    def set_tooltip_from_description(self, description: dict | None) -> None:
        if description:
            self.set_tooltip_text(self._format_description(description))

    def cooldown(self) -> bool:
        ret = self._cooldown != 0
        if self._cooldown > 0:
            self._cooldown -= 1
        return ret

    def connect(self, signal_name: str, callback: Callable[..., Any], *args: Any) -> None:
        if signal_name == "activated":
            self.activated.connect(lambda row: callback(row, *args))


class BoxflatLabelRow(BoxflatRow):
    def __init__(self, title: str, subtitle: str = "", value: str = "") -> None:
        super().__init__(title, subtitle)
        self._label = QLabel(str(value), self)
        self._label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._set_widget(self._label)
        self._suffix = ""
        self._last_label_key: tuple[Any, str, str] | None = None
        self.activated.connect(lambda *_: self._dispatch())

    def set_value(self, value: Any, mute: bool = True) -> None:
        if value is None:
            return
        key = (value, self._suffix, self._reverse_expression)
        if key == self._last_label_key:
            return
        self._last_label_key = key
        super().set_value(value, mute)

    def _set_value(self, value: Any) -> None:
        if self._reverse_expression == "*1" and isinstance(value, int) and not isinstance(value, bool):
            computed: int | float = value
        else:
            computed = round(_safe_eval_expr(value, self._reverse_expression), 1)
        text = str(computed) + self._suffix
        if text != self._label.text():
            self._label.setText(text)

    def set_label(self, label: Any) -> None:
        self._last_label_key = None
        invoke_main(self._label.setText, str(label) + self._suffix)

    def get_label(self) -> str:
        return self._label.text()

    def set_suffix(self, suffix: str) -> None:
        self._suffix = str(suffix)


class BoxflatButtonRow(BoxflatRow):
    def __init__(self, title: str, button_label: str | None = None, subtitle: str = "") -> None:
        super().__init__(title, subtitle)
        self._buttons_container = QWidget(self)
        self._buttons_layout = QHBoxLayout(self._buttons_container)
        self._buttons_layout.setContentsMargins(0, 0, 0, 0)
        self._buttons_layout.setSpacing(6)
        self._set_widget(self._buttons_container)

        if button_label:
            self.add_button(button_label)

    def get_value(self) -> int:
        return round(_safe_eval_expr(1, self._expression))

    def add_button(self, button_label: str, callback: Callable[..., Any] | None = None, *args: Any) -> QtCompatButton:
        button = QtCompatButton(button_label, self._buttons_container)
        self._buttons_layout.addWidget(button)
        if callback:
            button.clicked.connect(lambda _checked=False: callback(*args))
        else:
            button.clicked.connect(lambda _checked=False: self._notify())
        return button


class BoxflatSwitchRow(BoxflatRow):
    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__(title, subtitle)
        self._reverse = False
        self._value_store = None
        self._cooldown_increment = 2

        self._switch = QtToggleSwitch(self)
        self._switch.toggled.connect(lambda _checked: self._notify())
        self._set_widget(self._switch)

    def get_value(self) -> int:
        if not self.get_active():
            return 0
        val = self._switch.isChecked()
        if self._reverse:
            val = not val
        return round(_safe_eval_expr(int(val), self._expression))

    def reverse_values(self) -> None:
        self._reverse = True

    def _set_value(self, value: Any) -> None:
        if value < 0:
            return
        val = round(_safe_eval_expr(value, self._reverse_expression))
        if val < 0:
            val = 0
        if self._reverse:
            val = not bool(val)
        self._switch.setChecked(bool(val))

    def set_active(self, value: Any = 1, offset: int = 0, off_when_inactive: bool = False) -> bool:
        tmp = self.get_value()
        change = super().set_active(value, offset=offset, hide_inactive=off_when_inactive)
        if not change:
            return change

        if off_when_inactive and self._value_store is None:
            self._value_store = tmp
            self.set_value(0)
        elif off_when_inactive and self._value_store is not None:
            self.set_value(self._value_store)
            self._value_store = None
        return change


class _NoWheelSlider(QSlider):
    """QSlider that ignores wheel scroll when unfocused so page scrolling never alters FFB."""

    def __init__(self, orientation: Qt.Orientation, parent: QWidget | None = None) -> None:
        super().__init__(orientation, parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)


class _EqVerticalSlider(_NoWheelSlider):
    """Vertical QSlider that paints exact, symmetric custom tick marks on both sides."""

    def __init__(self, parent: QWidget | None = None, draw_marks: bool = True) -> None:
        super().__init__(Qt.Orientation.Vertical, parent)
        self._draw_marks = draw_marks
        self._marks: set[int] = set()
        self.setTickPosition(QSlider.TickPosition.NoTicks)
        if draw_marks:
            self.setFixedWidth(40)

    def add_marks(self, *marks: int) -> None:
        if not self._draw_marks:
            return
        for mark in marks:
            try:
                self._marks.add(int(mark))
            except (TypeError, ValueError):
                continue
        self.update()

    def clear_marks(self) -> None:
        self._marks.clear()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._draw_marks and self._marks and self.maximum() > self.minimum():
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            style = self.style()
            groove = style.subControlRect(
                QStyle.ComplexControl.CC_Slider,
                opt,
                QStyle.SubControl.SC_SliderGroove,
                self,
            )
            handle = style.subControlRect(
                QStyle.ComplexControl.CC_Slider,
                opt,
                QStyle.SubControl.SC_SliderHandle,
                self,
            )
            span = max(1, groove.height() - handle.height())
            y_top = groove.top() + handle.height() // 2
            cx = groove.center().x()
            inner = max(6, groove.width() // 2 + 4)
            outer = min(self.width() // 2 - 2, inner + 5)

            if outer > inner:
                painter = QPainter(self)
                pal = self.palette()
                active_color = QColor(pal.color(QPalette.ColorRole.Highlight))
                active_color.setAlpha(185 if self.isEnabled() else 70)
                idle_color = QColor(pal.color(QPalette.ColorRole.PlaceholderText))
                idle_color.setAlpha(105 if self.isEnabled() else 55)

                cur_val = self.value()
                lo = self.minimum()
                hi = self.maximum()
                for mark in sorted(self._marks):
                    if not (lo <= mark <= hi):
                        continue
                    pos = QStyle.sliderPositionFromValue(lo, hi, mark, span, upsideDown=True)
                    y = y_top + pos
                    painter.setPen(QPen(active_color if mark <= cur_val else idle_color, 1))
                    painter.drawLine(cx - outer, y, cx - inner, y)
                    painter.drawLine(cx + inner, y, cx + outer, y)
                painter.end()

        super().paintEvent(event)


class _NoWheelComboBox(QComboBox):
    """QComboBox that ignores wheel scroll when unfocused inside scrollable pages."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # noqa: N802
        if not self.hasFocus():
            event.ignore()
            return
        super().wheelEvent(event)


class _SliderMarksBar(QWidget):
    """Paints crisp, palette-aware tick labels aligned under a horizontal QSlider."""

    def __init__(self, range_start: int, range_end: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._range_start = int(range_start)
        self._range_end = int(range_end)
        self._marks: dict[int, str] = {}
        self.setFixedHeight(16)
        self.setVisible(False)

    def set_marks(self, marks: dict[int, str]) -> None:
        self._marks = dict(marks)
        self.setVisible(bool(self._marks))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._marks:
            return
        span = max(1, self._range_end - self._range_start)
        painter = QPainter(self)
        font = painter.font()
        font.setPointSizeF(max(7.5, font.pointSizeF() - 1.5))
        painter.setFont(font)
        painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))

        fm = painter.fontMetrics()
        usable_left = 8
        usable_width = max(1, self.width() - 16)
        last_right = -999

        for value in sorted(self._marks):
            label = self._marks[value].strip()
            if not label:
                continue
            ratio = (value - self._range_start) / span
            ratio = max(0.0, min(1.0, ratio))
            text_w = fm.horizontalAdvance(label)
            x = int(usable_left + ratio * usable_width - text_w / 2)
            x = max(0, min(self.width() - text_w, x))
            if x < last_right + 4:
                continue
            painter.drawText(x, fm.ascent() + 1, label)
            last_right = x + text_w
        painter.end()


class BoxflatSliderRow(BoxflatRow):
    def __init__(
        self,
        title: str = "",
        range_start: int = 0,
        range_end: int = 100,
        value: int = 0,
        increment: int = 1,
        subtitle: str = "",
        suffix: str = "",
        draw_value: bool = True,
        big: bool = False,
    ) -> None:
        super().__init__(title, subtitle)
        self._suffix = suffix
        self._increment = max(1, int(increment))
        self._range_start = int(range_start)
        self._range_end = int(range_end)
        self._marks: dict[int, str] = {}
        self._big = big

        self._slider = _NoWheelSlider(Qt.Orientation.Horizontal, self)
        self._slider.setRange(self._range_start, self._range_end)
        self._slider.setSingleStep(self._increment)
        self._slider.setPageStep(self._increment)
        self._slider.setTickPosition(QSlider.TickPosition.TicksBelow)
        self._slider.setValue(int(value))

        self._marks_bar = _SliderMarksBar(self._range_start, self._range_end, self)

        self._slider_container = QWidget(self)
        slider_col = QVBoxLayout(self._slider_container)
        slider_col.setContentsMargins(0, 0, 0, 0)
        slider_col.setSpacing(2)
        slider_col.addWidget(self._slider)
        slider_col.addWidget(self._marks_bar)

        self._value_label = QLabel(self._format_value(int(value)), self)
        self._value_label.setMinimumWidth(64)
        self._value_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._value_label.setVisible(draw_value or big)

        self._slider.valueChanged.connect(self._on_slider_changed)

        if big:
            self.add_suffix(self._value_label)
            self._outer_layout.addWidget(self._slider_container)
        else:
            self._slider_container.setMinimumWidth(240)
            self.add_suffix(self._value_label)
            self.add_suffix(self._slider_container)

        self.add_marks(self._range_start, self._range_end)

    def _format_value(self, val: int) -> str:
        clean_suffix = self._suffix.rstrip()
        return f"{val}{clean_suffix}" if clean_suffix else str(val)

    def _on_slider_changed(self, val: int) -> None:
        if not self._mute.is_set() and self._increment > 1:
            snapped = self._range_start + round((val - self._range_start) / self._increment) * self._increment
            snapped = max(self._range_start, min(self._range_end, int(snapped)))
            if snapped != val:
                self._slider.blockSignals(True)
                self._slider.setValue(snapped)
                self._slider.blockSignals(False)
                val = snapped
        self._value_label.setText(self._format_value(val))
        self._notify()

    def add_marks(self, *marks: int) -> None:
        for mark in marks:
            self.add_mark(mark, str(mark))

    def add_mark(self, value: int, text: str, clear: bool = False) -> None:
        if clear:
            self._marks.clear()
        clean_suffix = self._suffix.rstrip()
        clean_text = str(text).strip()
        # Avoid appending suffix to named wheel labels like "KS/GS" or "TSW"
        suffix_str = clean_suffix if clean_text.lstrip("-").isdigit() else ""
        self._marks[int(value)] = f"{clean_text}{suffix_str}"
        self._marks_bar.set_marks(self._marks)
        span = max(1, self._range_end - self._range_start)
        if len(self._marks) >= 2:
            self._slider.setTickInterval(max(1, span // max(1, len(self._marks) - 1)))

    def set_slider_width(self, width: int) -> None:
        if width > 0:
            self._slider_container.setMinimumWidth(min(width, 340))

    def get_value(self) -> int:
        return round(_safe_eval_expr(self._slider.value(), self._expression))

    def get_raw_value(self) -> int:
        return int(self._slider.value())

    def _set_value(self, value: Any) -> None:
        computed = round(_safe_eval_expr(value, self._reverse_expression))
        if computed < self._range_start:
            computed = self._range_start
        elif computed > self._range_end:
            computed = self._range_end
        self._slider.setValue(int(computed))
        self._value_label.setText(self._format_value(int(computed)))


class ComboRow:
    def __init__(self, text: str = "", value: Any = None) -> None:
        self.text = text
        self.value = value


class BoxflatComboRow(BoxflatRow):
    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__(title, subtitle)
        self._combo = _NoWheelComboBox(self)
        self._combo.setMinimumWidth(180)
        self._combo.currentIndexChanged.connect(lambda _idx: self._notify())
        self._set_widget(self._combo)

    def add_entry(self, text: str) -> None:
        if not text:
            return
        self.mute(True)
        try:
            self._combo.addItem(str(text))
        finally:
            self.mute(False)

    def add_entries(self, *entries: str) -> None:
        for entry in entries:
            self.add_entry(entry)

    def get_value(self) -> int:
        return max(0, self._combo.currentIndex())

    def _set_value(self, value: int) -> None:
        if value < 0:
            return
        if value < self._combo.count():
            self._combo.setCurrentIndex(int(value))


class BoxflatToggleButtonRow(BoxflatRow):
    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__(title, subtitle)
        self._buttons_container = QWidget(self)
        self._box_layout = QHBoxLayout(self._buttons_container)
        self._box_layout.setContentsMargins(0, 0, 0, 0)
        self._box_layout.setSpacing(4)
        self._set_widget(self._buttons_container)

        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)
        self._buttons: list[QtCompatButton] = []

    def add_buttons(self, *labels: str) -> None:
        for label in labels:
            button = QtCompatButton(str(label), self._buttons_container)
            button.setObjectName("BoxflatToggleSegment")
            button.setCheckable(True)
            self._box_layout.addWidget(button)
            self._button_group.addButton(button, len(self._buttons))
            self._buttons.append(button)
            button.toggled.connect(lambda checked, btn=button: self._on_button_toggled(btn, checked))

    def _on_button_toggled(self, button: QtCompatButton, checked: bool) -> None:
        if checked:
            self._notify(button)

    def get_value(self) -> int:
        val = 0
        for i, button in enumerate(self._buttons):
            if button.isChecked():
                val = i
                break
        return round(_safe_eval_expr(val, self._expression))

    def _set_value(self, value: int) -> None:
        if not self._buttons:
            return
        if value == -1:
            self._button_group.setExclusive(False)
            for button in self._buttons:
                button.setChecked(False)
            self._button_group.setExclusive(True)
            return

        computed = round(_safe_eval_expr(value, self._reverse_expression))
        if computed < 0:
            computed = 0
        elif computed >= len(self._buttons):
            computed = len(self._buttons) - 1
        self._buttons[computed].setChecked(True)

    def _notify(self, button: QtCompatButton | None = None) -> None:
        if button is None or button.isChecked():
            super()._notify()


class BoxflatAdvanceRow(BoxflatRow):
    def __init__(self, title: str = "", subtitle: str = "") -> None:
        super().__init__(title=title, subtitle=subtitle)
        self._icon_label = QLabel(self)
        icon = kde_icon("go-next-symbolic")
        if not icon.isNull():
            self._icon_label.setPixmap(icon.pixmap(16, 16))
        else:
            self._icon_label.setText("›")
        self._set_widget(self._icon_label)
        self.set_activatable(True)
        self.activated.connect(lambda *_: self._notify())

    def set_active(self, value: Any = 1, offset: int = 0) -> bool:
        return super().set_active(value=value, offset=offset)


class _AxisLevelBar(QProgressBar):
    """QProgressBar with deadzone and display smoothing for noisy live axes.

    QProgressBar's value stays exact (so Min/Max limits use raw hardware input),
    while the painted fill ignores sub-1% rest noise and follows rapid sensor
    jitter through a short low-pass filter.
    """

    _DEADZONE_RATIO = 0.01
    _SMOOTH_ALPHA = 0.35
    _SMOOTH_INTERVAL_MS = 16

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTextVisible(False)
        self.setFixedHeight(18)
        self._raw_value = 0
        self._display_value = 0.0
        self._display_target = 0.0
        self._smooth_timer = QTimer(self)
        self._smooth_timer.setInterval(self._SMOOTH_INTERVAL_MS)
        self._smooth_timer.timeout.connect(self._step_display)

    def _deadzone(self) -> float:
        span = max(0, self.maximum() - self.minimum())
        return span * self._DEADZONE_RATIO

    def setValue(self, value: int) -> None:
        lo = self.minimum()
        hi = self.maximum()
        raw = max(lo, min(hi, int(value)))
        if raw == self._raw_value:
            return
        self._raw_value = raw
        super().setValue(raw)

        if raw - lo <= self._deadzone():
            # Treat resting pedal/sensor noise below 1% as exact zero (no residual dot).
            self._display_value = 0.0
            self._display_target = 0.0
            self._smooth_timer.stop()
            self.update()
            return

        self._display_target = float(raw)
        if self._display_value <= self._deadzone():
            # Rising from rest: show the first real sample immediately.
            self._display_value = self._display_target
            self._smooth_timer.stop()
            self.update()
            return

        if abs(self._display_target - self._display_value) >= 1.0:
            if not self._smooth_timer.isActive():
                self._smooth_timer.start()
        else:
            self._display_value = self._display_target
            self._smooth_timer.stop()
            self.update()

    def _step_display(self) -> None:
        diff = self._display_target - self._display_value
        if abs(diff) <= 0.5:
            self._display_value = self._display_target
            self._smooth_timer.stop()
        else:
            self._display_value += diff * self._SMOOTH_ALPHA
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        pal = self.palette()
        enabled = self.isEnabled()
        w = self.width()
        h = self.height()
        track_h = 8
        track_y = (h - track_h) // 2
        radius = track_h / 2.0

        track_bg = QColor(pal.color(QPalette.ColorRole.Base))
        track_tint = QColor(pal.color(QPalette.ColorRole.Mid))
        track_tint.setAlpha(65 if enabled else 35)
        track_border = QColor(pal.color(QPalette.ColorRole.Mid))
        track_border.setAlpha(220 if enabled else 110)

        painter.setPen(QPen(track_border, 1))
        painter.setBrush(track_bg)
        painter.drawRoundedRect(1, track_y, max(2, w - 2), track_h, radius, radius)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_tint)
        painter.drawRoundedRect(2, track_y + 1, max(1, w - 4), track_h - 2, max(1.0, radius - 1.0), max(1.0, radius - 1.0))

        span = self.maximum() - self.minimum()
        if span > 0 and self._display_value > self.minimum():
            ratio = max(0.0, min(1.0, (self._display_value - self.minimum()) / float(span)))
            fill_w = (w - 4) * ratio
            if fill_w >= 1.0:
                accent = QColor(pal.color(QPalette.ColorRole.Highlight))
                if not enabled:
                    accent.setAlpha(90)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(accent)
                fill_r = min(3.0, fill_w / 2.0)
                painter.drawRoundedRect(2, track_y + 1, int(round(fill_w)), track_h - 2, fill_r, fill_r)

        painter.end()


class BoxflatLevelRow(BoxflatRow):
    def __init__(self, title: str, subtitle: str = "", max_value: int = 1000, append_widget: bool = True) -> None:
        super().__init__(title, subtitle)
        self._max_value = max(1, int(max_value))
        self._offset_percent = 0
        self._last_dispatched_value: int | None = None
        self._value_callbacks: list[Callable[[int], None]] = []

        self._bar = _AxisLevelBar(self)
        self._bar.setRange(0, self._max_value)
        self._bar.setValue(0)

        if append_widget:
            self._set_widget(self._bar)

        self.set_bar_width(260)
        self._present_cooldown = True

    def set_value(self, value: Any, mute: bool = True) -> None:
        if value is None:
            return
        clamped = max(0, min(self._max_value, int(value)))
        if clamped == self._last_dispatched_value:
            return
        self._last_dispatched_value = clamped
        super().set_value(clamped, mute)

    def _set_value(self, value: int) -> None:
        if not self.get_active():
            return
        clamped = max(0, min(self._max_value, int(value)))
        self._bar.setValue(clamped)
        for cb in self._value_callbacks:
            cb(clamped)

    def set_bar_max(self, value: int) -> None:
        self._max_value = max(1, int(value))
        invoke_main(self._bar.setMaximum, self._max_value)

    def set_bar_width(self, width: int) -> None:
        if width > 0:
            self._bar.setMinimumWidth(min(int(width), 280))

    def set_offset(self, value: int) -> None:
        self._offset_percent = int(value)

    def set_present(
        self,
        value: Any,
        additional: int = 0,
        skip_cooldown: bool = False,
        trigger_cooldown: bool = True,
    ) -> None:
        if self._present_cooldown and not skip_cooldown:
            self._present_cooldown = False
        else:
            self._present_cooldown = trigger_cooldown
            super().set_present(value, additional)

    def set_active(self, value: Any, offset: int = 0) -> bool:
        changed = super().set_active(value, offset)
        if changed:
            self._last_dispatched_value = 0
            invoke_main(self._bar.setValue, 0)
        return changed

    def get_value(self) -> int:
        return int(self._bar.value())

    def get_fraction(self) -> float:
        return self._bar.value() / max(1, self._bar.maximum())

    def get_percent(self) -> int:
        return round(self.get_fraction() * 100)

    def get_percent_floor(self) -> int:
        return floor(self.get_fraction() * 100)

    def get_percent_ceil(self) -> int:
        return ceil(self.get_fraction() * 100)


class BoxflatButtonLevelRow(BoxflatLevelRow):
    def __init__(self, title: str, subtitle: str = "", max_value: int = 1000) -> None:
        super().__init__(title, subtitle, max_value, append_widget=False)
        self._container = QWidget(self)
        self._container_layout = QHBoxLayout(self._container)
        self._container_layout.setContentsMargins(0, 0, 0, 0)
        self._container_layout.setSpacing(6)
        self._set_widget(self._container)
        self._bar_inserted = False

    def add_button(self, button_label: str, callback: Callable[..., Any], *args: Any) -> QtCompatButton:
        button = QtCompatButton(button_label, self._container)
        button.clicked.connect(lambda _checked=False: callback(*args))
        self._container_layout.addWidget(button)
        return button

    def insert_bar_now(self) -> None:
        if not self._bar_inserted:
            self._container_layout.addWidget(self._bar, 1)
            self._bar_inserted = True


class BoxflatMinMaxLevelRow(BoxflatButtonLevelRow):
    def __init__(
        self,
        title: str,
        callback: Callable[..., Any],
        command_prefix: str,
        subtitle: str = "",
        max_value: int = 1000,
    ) -> None:
        super().__init__(title, subtitle, max_value)
        self.set_bar_width(210)
        self._min_button = self.add_button("Min", callback, self.get_fraction, command_prefix, "min")
        self.insert_bar_now()
        self._max_button = self.add_button("Max", callback, self.get_fraction, command_prefix, "max")


class BoxflatCalibrationRow(EventDispatcher, BoxflatButtonRow):
    def __init__(self, title: str, subtitle: str = "", alternative: bool = False) -> None:
        BoxflatButtonRow.__init__(self, title, button_label="Calibrate", subtitle=subtitle)
        EventDispatcher.__init__(self)
        self._alternative = alternative
        self._register_events("calibration-start", "calibration-stop")

    def _notify(self, *rest: Any) -> None:
        original_subtitle = self.get_subtitle()
        Thread(daemon=True, target=self._calibration, args=(original_subtitle,)).start()

    def _calibration(self, original_subtitle: str = "") -> None:
        self.set_active(False)
        text = "Calibration in progress..."

        if self._alternative:
            self.set_subtitle("Press all paddles!")
            sleep(4)

        self._dispatch("calibration-start", 1)

        for i in reversed(range(3 if self._alternative else 7)):
            self.set_subtitle(f"{text} {i + 1}s")
            sleep(1)

        if self._alternative:
            self.set_subtitle("Release paddles")
            sleep(3)

        self._dispatch("calibration-stop", 0)
        self.set_subtitle(original_subtitle)
        self.set_active(True)


class BoxflatEqRow(BoxflatToggleButtonRow):
    def __init__(
        self,
        title: str,
        sliders_number: int,
        subtitle: str = "",
        draw_values: bool = True,
        range_start: int = 0,
        range_end: int = 100,
        value: int = 0,
        increment: int = 1,
        suffix: str = "",
        button_row: bool = True,
        draw_marks: bool = True,
        ignore_index: int = -1,
    ) -> None:
        super().__init__(title, subtitle)
        self._suffix = suffix
        self._slider_subs_list: list[SubscriptionList] = []
        self._sliders_subs = SubscriptionList()
        self._button_row = button_row
        self._draw_marks = draw_marks
        self._draw_values = draw_values
        self._ignore_index = ignore_index

        if button_row:
            self._buttons_container.setParent(self)
            self._outer_layout.addWidget(self._buttons_container)
        if not title and not subtitle:
            self._header_widget.setVisible(False)

        sliders_widget = QWidget(self)
        sliders_layout = QHBoxLayout(sliders_widget)
        sliders_layout.setContentsMargins(0, 6, 0, 0)
        sliders_layout.setSpacing(10)

        self._sliders: list[QSlider] = []
        self._slider_value_labels: list[QLabel] = []
        self._slider_labels: list[QLabel] = []

        for i in range(sliders_number):
            col = QVBoxLayout()
            col.setSpacing(4)
            col.setAlignment(Qt.AlignmentFlag.AlignHCenter)

            val_label = QLabel(f"{int(value)}{suffix}", sliders_widget)
            val_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            val_label.setVisible(draw_values)
            self._slider_value_labels.append(val_label)

            slider = _EqVerticalSlider(sliders_widget, draw_marks=draw_marks)
            slider.setRange(int(range_start), int(range_end))
            slider.setSingleStep(max(1, int(increment)))
            slider.setPageStep(max(1, int(increment)))
            slider.setValue(int(value))
            slider.setMinimumHeight(200)

            self._sliders.append(slider)
            self._slider_subs_list.append(SubscriptionList())

            slider.valueChanged.connect(lambda val, idx=i: self._on_eq_slider_changed(idx, val))

            bottom_label = QLabel("", sliders_widget)
            bottom_label.setObjectName("BoxflatSubtitle")
            bottom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._slider_labels.append(bottom_label)

            col.addWidget(val_label)
            col.addWidget(slider, 1, Qt.AlignmentFlag.AlignHCenter)
            col.addWidget(bottom_label)
            sliders_layout.addLayout(col, 1)

        self._outer_layout.addWidget(sliders_widget)
        self.add_marks(range_start, range_end)

    def _on_eq_slider_changed(self, index: int, val: int) -> None:
        self._slider_value_labels[index].setText(f"{val}{self._suffix}")
        if self._mute.is_set():
            return
        self._cooldown = 2
        self.set_value_directly(-1)
        self._slider_subs_list[index].call(self.get_slider_value(index))
        if index != self._ignore_index:
            self._sliders_subs.call(self.get_sliders_value())

    def add_marks(self, *marks: int, index: int = -1) -> None:
        if not self._draw_marks:
            return
        targets = [self._sliders[index]] if 0 <= index < len(self._sliders) else self._sliders
        for slider in targets:
            slider.add_marks(*marks)

    def add_label(self, text: str, index: int) -> None:
        if index is not None and isinstance(text, str) and 0 <= index < len(self._slider_labels):
            self._slider_labels[index].setText(text)

    def add_labels(self, *labels: str) -> None:
        if len(labels) != len(self._slider_labels):
            return
        for i, label in enumerate(labels):
            self.add_label(label, i)

    def add_buttons(self, *buttons: str) -> None:
        super().add_buttons(*buttons)
        if self._button_row:
            for button in self._buttons:
                button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_height(self, height: int) -> None:
        clamped = max(120, min(300, int(height)))
        for slider in self._sliders:
            slider.setMinimumHeight(clamped)
            slider.setMaximumHeight(clamped)

    def get_sliders_value(self) -> list[int]:
        return [round(slider.value()) for slider in self._sliders]

    def get_slider_value(self, index: int) -> int:
        return round(self._sliders[index].value())

    def set_sliders_value(self, values: list, mute: bool = True) -> None:
        if len(values) > len(self._sliders):
            return
        for i, value in enumerate(values):
            self.set_slider_value(value, i, mute)

    def set_slider_value(self, value: int, index: int, mute: bool = True) -> None:
        invoke_main(self._set_slider_value, value, index, mute)

    def _set_slider_value(self, value: int, index: int, mute: bool = True) -> None:
        if not 0 <= index < len(self._sliders):
            return
        self.mute(mute)
        try:
            self._sliders[index].setValue(int(value))
            self._slider_value_labels[index].setText(f"{int(value)}{self._suffix}")
        finally:
            self.unmute()

    def get_button_value(self) -> int:
        return super().get_value()

    def set_button_value(self, value: int, mute: bool = True) -> None:
        super().set_value(value, mute)

    def set_slider_tooltip_from_description(self, index: int, description: dict | None) -> None:
        if description and 0 <= index < len(self._sliders):
            self._sliders[index].setToolTip(self._format_description(description))

    def subscribe_slider(self, index: int, callback: Callable[..., Any], *args: Any) -> None:
        self._slider_subs_list[index].append(callback, *args)

    def subscribe_sliders(self, callback: Callable[..., Any], *args: Any) -> None:
        self._sliders_subs.append(callback, *args)

    def set_slider_active(self, active: bool, index: int) -> None:
        if 0 <= index < len(self._sliders):
            invoke_main(self._sliders[index].setEnabled, bool(active))

    def reconfigure(self, range_start: int = 0, range_end: int = 100, clear_marks: bool = True) -> None:
        def _apply() -> None:
            for slider in self._sliders:
                slider.setRange(int(range_start), int(range_end))
                if clear_marks:
                    slider.clear_marks()
        invoke_main(_apply)


class BoxflatColorPickerRow(BoxflatToggleButtonRow):
    def __init__(self, title: str, subtitle: str = "", alt_colors: bool = False) -> None:
        super().__init__(title, subtitle)
        for i in range(PICKER_COLORS):
            self.add_buttons("")
            btn = self._buttons[i]
            btn.setFixedSize(26, 26)
            color_hex = BUTTON_PALETTE_HEX[i]
            btn.setToolTip(f"Color {i + 1} ({color_hex})")
            btn.toggled.connect(lambda checked, b=btn, c=color_hex: self._style_swatch(b, c, checked))
            self._style_swatch(btn, color_hex, False)
        self.set_value(0)

    @staticmethod
    def _style_swatch(button: QtCompatButton, color_hex: str, checked: bool) -> None:
        border = "3px solid palette(window-text)" if checked else "1px solid palette(mid)"
        button.setStyleSheet(
            f"QPushButton {{ background-color: {color_hex}; border: {border}; border-radius: 13px; }}"
        )


class _ColorSwatchButton(QPushButton):
    """Circular RGB color picker button with optional hover-blink callbacks."""

    colorChanged = pyqtSignal(object)

    def __init__(self, index: int, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.index = index
        self._color = QColor(255, 0, 0)
        self._enter_cb: Callable[[int], None] | None = None
        self._leave_cb: Callable[[int], None] | None = None
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_style()
        self.clicked.connect(self._open_dialog)

    def set_hover_callbacks(self, on_enter: Callable[[int], None], on_leave: Callable[[int], None]) -> None:
        self._enter_cb = on_enter
        self._leave_cb = on_leave

    def enterEvent(self, event) -> None:  # noqa: N802
        if self._enter_cb:
            self._enter_cb(self.index)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._leave_cb:
            self._leave_cb(self.index)
        super().leaveEvent(event)

    def _open_dialog(self) -> None:
        chosen = QColorDialog.getColor(self._color, self, f"Select LED {self.index + 1} color")
        if chosen.isValid():
            self.set_rgb([chosen.red(), chosen.green(), chosen.blue()], emit=True)

    def get_rgb(self) -> list[int]:
        return [self._color.red(), self._color.green(), self._color.blue()]

    def set_rgb(self, rgb: list[int], emit: bool = False) -> None:
        self._color = QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]))
        self._refresh_style()
        if emit:
            self.colorChanged.emit(self)

    def _refresh_style(self) -> None:
        self.setStyleSheet(
            f"QPushButton {{ background-color: {self._color.name()}; "
            f"border: 1px solid palette(mid); border-radius: 14px; }}"
        )


class BoxflatNewColorPickerRow(EventDispatcher, BoxflatRow):
    def __init__(self, title: str = "", subtitle: str = "", blinking: bool = False, pickers: int = 10) -> None:
        BoxflatRow.__init__(self, title, subtitle)
        EventDispatcher.__init__(self)

        self._register_event("color")
        for i in range(pickers):
            self._register_event(f"color{i}")

        if not title and not subtitle:
            self._header_widget.setVisible(False)

        colors_widget = QWidget(self)
        colors_layout = QHBoxLayout(colors_widget)
        colors_layout.setContentsMargins(0, 6, 0, 6)
        colors_layout.setSpacing(12)
        colors_layout.addStretch(1)

        self._blinking_event: list[Event] = []
        self._value_lock = Lock()
        self._colors: list[_ColorSwatchButton] = []

        for i in range(pickers):
            btn = _ColorSwatchButton(i, colors_widget)
            btn.colorChanged.connect(self._notify)
            self._colors.append(btn)
            colors_layout.addWidget(btn)
            if blinking:
                self._blinking_event.append(Event())
                btn.set_hover_callbacks(self._enter_button, self._leave_button)

        colors_layout.addStretch(1)
        self._outer_layout.addWidget(colors_widget)

    def get_value(self, index: int) -> list[int] | None:
        if not 0 <= index < len(self._colors):
            return None
        return self._colors[index].get_rgb()

    def get_index(self, button: _ColorSwatchButton) -> int:
        return self._colors.index(button)

    def set_led_value(self, value: list, index: int, mute: bool = True) -> None:
        if not isinstance(value, list) or len(value) != 3:
            return
        if self._value_lock.locked():
            return
        if not 0 <= index < len(self._colors):
            return
        if self.cooldown():
            return
        invoke_main(self._set_led_value, list(value), index, mute)

    def _set_led_value(self, rgb: list[int], index: int, mute: bool) -> None:
        if mute:
            self._mute.set()
        try:
            self._colors[index].set_rgb(rgb, emit=False)
        finally:
            if mute:
                self._mute.clear()

    def _notify(self, button: _ColorSwatchButton, alt_value: list[int] | None = None) -> None:
        if self._mute.is_set():
            return
        if self._cooldown == 0:
            self._cooldown = 1
        index = self.get_index(button)
        value = alt_value if alt_value is not None else self.get_value(index)
        self._dispatch(f"color{index}", value)
        self._dispatch("color", [index] + list(value))

    def _enter_button(self, index: int) -> None:
        if not self._blinking_event[index].is_set():
            self._blinking_event[index].set()
            Thread(target=self._button_blinking, args=[index], daemon=True).start()

    def _leave_button(self, index: int) -> None:
        self._blinking_event[index].clear()

    def _button_blinking(self, index: int) -> None:
        with self._value_lock:
            self._cooldown = -1
            button = self._colors[index]
            value = self.get_value(index)
            iterations = 0
            while self._blinking_event[index].is_set() and not self._shutdown and iterations < 50:
                iterations += 1
                self._notify(button, alt_value=[0, 0, 0])
                sleep(0.4)
                self._notify(button, alt_value=value)
                sleep(0.4)
            self._blinking_event[index].clear()
            self._cooldown = 8


class BoxflatDialogRow(BoxflatRow):
    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__(title, subtitle)
        self._title = title
        self._switches: list[BoxflatSwitchRow] = []

        icon_label = QLabel(self)
        icon = kde_icon("go-next-symbolic")
        if not icon.isNull():
            icon_label.setPixmap(icon.pixmap(16, 16))
        else:
            icon_label.setText("›")
        self._set_widget(icon_label)
        self.set_activatable(True)
        self.activated.connect(self.show_dialog)

        self._dialog = QDialog(self)
        self._dialog.setWindowTitle(self._title)
        self._dialog.setMinimumWidth(420)
        layout = QVBoxLayout(self._dialog)
        self._group = BoxflatPreferencesGroup(self._title)
        layout.addWidget(self._group)
        close_btn = QtCompatButton("Close", self._dialog)
        close_btn.clicked.connect(self._dialog.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def show_dialog(self, *_args: Any) -> None:
        self._dialog.show()
        self._dialog.raise_()

    def add_switches(self, *switches: str) -> None:
        for switch in switches:
            self.add_switch(switch)

    def add_switch(self, title: str, subtitle: str = "") -> None:
        row = BoxflatSwitchRow(title, subtitle=subtitle)
        self._group.add(row)
        self._switches.append(row)
        row.subscribe(self._notify)

    def get_value(self) -> list[int]:
        return [switch.get_value() for switch in self._switches]

    def get_count(self) -> int:
        return len(self._switches)

    def _set_value(self, values: list[Any]) -> None:
        for i in range(min(self.get_count(), len(values))):
            self._switches[i].set_value(bool(values[i]))


class _CenterZeroBar(QWidget):
    """Unified center-zero horizontal axis gauge (e.g. live steering wheel position)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._value = 0
        self._maximum = 1000
        self.setFixedHeight(18)
        self.setMinimumWidth(180)
        self.setToolTip("Live steering axis position (center = 0%)")

    def set_maximum(self, maximum: int) -> None:
        self._maximum = max(1, int(maximum))
        self._value = max(-self._maximum, min(self._maximum, self._value))
        self.update()

    def set_signed_value(self, value: int) -> None:
        clamped = max(-self._maximum, min(self._maximum, int(value)))
        if clamped != self._value:
            self._value = clamped
            self.update()

    def value(self) -> int:
        return self._value

    def left_value(self) -> int:
        return abs(self._value) if self._value < 0 else 0

    def right_value(self) -> int:
        return self._value if self._value > 0 else 0

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        pal = self.palette()
        enabled = self.isEnabled()
        w = self.width()
        h = self.height()
        track_h = 8
        track_y = (h - track_h) // 2
        radius = track_h / 2.0
        cx = w / 2.0

        track_bg = QColor(pal.color(QPalette.ColorRole.Base))
        track_tint = QColor(pal.color(QPalette.ColorRole.Mid))
        track_tint.setAlpha(65 if enabled else 35)
        track_border = QColor(pal.color(QPalette.ColorRole.Mid))
        track_border.setAlpha(220 if enabled else 110)

        painter.setPen(QPen(track_border, 1))
        painter.setBrush(track_bg)
        painter.drawRoundedRect(1, track_y, max(2, w - 2), track_h, radius, radius)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_tint)
        painter.drawRoundedRect(2, track_y + 1, max(1, w - 4), track_h - 2, max(1.0, radius - 1.0), max(1.0, radius - 1.0))

        has_fill = False
        if self._value != 0 and self._maximum > 0:
            ratio = min(1.0, abs(self._value) / float(self._maximum))
            half_w = max(0.0, (w - 4) / 2.0)
            fill_w = half_w * ratio
            if fill_w >= 1.0:
                has_fill = True
                accent = QColor(pal.color(QPalette.ColorRole.Highlight))
                if not enabled:
                    accent.setAlpha(90)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(accent)
                fill_r = min(3.0, fill_w / 2.0)
                if self._value < 0:
                    painter.drawRoundedRect(
                        int(round(cx - fill_w)), track_y + 1, int(round(fill_w)), track_h - 2, fill_r, fill_r
                    )
                else:
                    painter.drawRoundedRect(
                        int(round(cx)), track_y + 1, int(round(fill_w)), track_h - 2, fill_r, fill_r
                    )

        # Crisp center-zero marker notch (stays highlighted while visually centered)
        center_color = QColor(
            pal.color(QPalette.ColorRole.Highlight if (not has_fill) and enabled else QPalette.ColorRole.WindowText)
        )
        center_color.setAlpha(210 if enabled else 90)
        painter.setPen(QPen(center_color, 2))
        notch_top = max(2, track_y - 3)
        notch_bot = min(h - 2, track_y + track_h + 3)
        painter.drawLine(int(round(cx)), notch_top, int(round(cx)), notch_bot)
        painter.end()


class BoxflatPreferencesGroup(QWidget, SimpleEventDispatcher):
    """KDE FormCard-style grouped preference section."""

    def __init__(
        self,
        title: str = "",
        level_bar: bool = False,
        alt_level_bar: bool = False,
        suffix: bool = False,
    ) -> None:
        QWidget.__init__(self)
        SimpleEventDispatcher.__init__(self)

        self._bar: QProgressBar | None = None
        self._bar_value_label: QLabel | None = None
        self._center_bar: _CenterZeroBar | None = None
        self._alt_bar_row: QWidget | None = None
        self._alt_bar_divider: QFrame | None = None
        self._alt_bar_value_label: QLabel | None = None
        self._box: QWidget | None = None
        self._max_value = 1000
        self._offset = 0
        self._last_bar_level: int | None = None
        self._last_bar_text: str = "0%"
        self._last_alt_level: int | None = None
        self._last_alt_text: str = "0%"
        self._rows: list[QWidget] = []
        self._dividers: dict[QWidget, QFrame] = {}

        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 6, 0, 10)
        self._outer.setSpacing(6)

        self._header_widget = QWidget(self)
        self._header_layout = QHBoxLayout(self._header_widget)
        self._header_layout.setContentsMargins(4, 0, 4, 0)
        self._header_layout.setSpacing(10)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)

        self._title_label = QLabel(self._header_widget)
        self._title_label.setObjectName("BoxflatGroupTitle")
        self._desc_label = QLabel(self._header_widget)
        self._desc_label.setObjectName("BoxflatSubtitle")
        self._desc_label.setWordWrap(True)
        self._desc_label.setVisible(False)
        text_col.addWidget(self._title_label)
        text_col.addWidget(self._desc_label)

        self._header_layout.addLayout(text_col, 1)

        self._suffix_slot = QHBoxLayout()
        self._suffix_slot.setContentsMargins(0, 0, 0, 0)
        self._header_layout.addLayout(self._suffix_slot, 0)
        self._outer.addWidget(self._header_widget)

        self._card = QFrame(self)
        self._card.setObjectName("BoxflatCard")
        self._card_layout = QVBoxLayout(self._card)
        self._card_layout.setContentsMargins(0, 0, 0, 0)
        self._card_layout.setSpacing(0)
        self._card.setVisible(False)
        self._outer.addWidget(self._card)

        self.set_title(title)

        if suffix:
            add_btn = QtCompatButton("", self)
            add_btn.set_icon_name("list-add-symbolic")
            if add_btn.icon().isNull():
                add_btn.setText("+")
            add_btn.add_css_class("flat")
            add_btn.clicked.connect(lambda _checked=False: self._dispatch())
            self.set_header_suffix(add_btn)

        if level_bar:
            bar_wrap = QWidget(self)
            bar_layout = QHBoxLayout(bar_wrap)
            bar_layout.setContentsMargins(0, 0, 0, 0)
            bar_layout.setSpacing(8)

            input_lbl = QLabel("Input", bar_wrap)
            input_lbl.setObjectName("BoxflatSubtitle")

            bar = _AxisLevelBar(bar_wrap)
            bar.setRange(0, 1000)
            bar.setValue(0)
            bar.setFixedWidth(200)

            pct_lbl = QLabel("0%", bar_wrap)
            pct_lbl.setObjectName("BoxflatSubtitle")
            pct_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            pct_lbl.setFixedWidth(44)

            bar_layout.addWidget(input_lbl)
            bar_layout.addWidget(bar, 1)
            bar_layout.addWidget(pct_lbl)
            self._bar = bar
            self._bar_value_label = pct_lbl
            self._box = bar_wrap
            self.set_header_suffix(bar_wrap)

        if alt_level_bar:
            alt_row = QWidget(self._card)
            alt_layout = QHBoxLayout(alt_row)
            alt_layout.setContentsMargins(16, 10, 16, 10)
            alt_layout.setSpacing(10)

            row_title = QLabel("Steering input", alt_row)
            left_lbl = QLabel("L", alt_row)
            left_lbl.setObjectName("BoxflatSubtitle")
            center_bar = _CenterZeroBar(alt_row)
            center_bar.setFixedWidth(220)
            right_lbl = QLabel("R", alt_row)
            right_lbl.setObjectName("BoxflatSubtitle")
            pct_lbl = QLabel("0%", alt_row)
            pct_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            pct_lbl.setFixedWidth(44)

            alt_layout.addWidget(row_title, 1)
            alt_layout.addWidget(left_lbl)
            alt_layout.addWidget(center_bar)
            alt_layout.addWidget(right_lbl)
            alt_layout.addWidget(pct_lbl)

            alt_divider = QFrame(self._card)
            alt_divider.setObjectName("BoxflatRowDivider")
            alt_divider.setFrameShape(QFrame.Shape.HLine)
            alt_divider.setVisible(False)

            self._card_layout.addWidget(alt_row)
            self._card_layout.addWidget(alt_divider)
            self._center_bar = center_bar
            self._alt_bar_row = alt_row
            self._alt_bar_divider = alt_divider
            self._alt_bar_value_label = pct_lbl

        self._update_header_visibility()

    def _update_header_visibility(self) -> None:
        has_header = bool(
            self._title_label.text()
            or self._desc_label.text()
            or self._suffix_slot.count() > 0
        )
        self._header_widget.setVisible(has_header)

    def set_title(self, title: str) -> None:
        text = "" if title is None else str(title)
        invoke_main(self._apply_title, text)

    def _apply_title(self, text: str) -> None:
        self._title_label.setText(text)
        self._title_label.setVisible(bool(text))
        self._update_header_visibility()

    def set_description(self, description: str) -> None:
        text = "" if description is None else str(description)
        invoke_main(self._apply_description, text)

    def _apply_description(self, text: str) -> None:
        self._desc_label.setText(text)
        self._desc_label.setVisible(bool(text))
        self._update_header_visibility()

    def set_header_suffix(self, widget: QWidget) -> None:
        while self._suffix_slot.count():
            item = self._suffix_slot.takeAt(0)
            if item and item.widget():
                item.widget().setParent(None)
        if widget is not None:
            self._suffix_slot.addWidget(widget)
        self._update_header_visibility()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched in self._rows and event.type() in (
            QEvent.Type.Show,
            QEvent.Type.Hide,
            QEvent.Type.ShowToParent,
            QEvent.Type.HideToParent,
        ):
            self._sync_dividers()
        return super().eventFilter(watched, event)

    def _sync_dividers(self) -> None:
        visible_count = 0
        for row in self._rows:
            row_visible = not row.isHidden()
            divider = self._dividers.get(row)
            if divider is not None:
                divider.setVisible(row_visible and visible_count > 0)
            if row_visible:
                visible_count += 1
        if self._alt_bar_divider is not None:
            self._alt_bar_divider.setVisible(visible_count > 0)
        self._card.setVisible(visible_count > 0)

    def add(self, row: QWidget) -> None:
        if row in self._rows:
            return
        divider = QFrame(self._card)
        divider.setObjectName("BoxflatRowDivider")
        divider.setFrameShape(QFrame.Shape.HLine)
        divider.setVisible(False)
        self._card_layout.addWidget(divider)
        self._dividers[row] = divider

        self._rows.append(row)
        self._card_layout.addWidget(row)
        row.installEventFilter(self)
        self._sync_dividers()

    def remove(self, row: QWidget) -> None:
        if row not in self._rows:
            return
        row.removeEventFilter(self)
        self._rows.remove(row)
        divider = self._dividers.pop(row, None)
        if divider is not None:
            self._card_layout.removeWidget(divider)
            divider.deleteLater()
        self._card_layout.removeWidget(row)
        row.setParent(None)
        self._sync_dividers()

    def set_bar_level(self, level: int) -> None:
        if self._bar is None:
            return
        level += self._offset
        clamped = max(0, min(self._max_value, int(level)))
        if clamped == self._last_bar_level:
            return
        self._last_bar_level = clamped
        pct = round((clamped / self._max_value) * 100) if self._max_value > 0 else 0
        invoke_main(self._apply_bar_level, clamped, pct)

    def _apply_bar_level(self, clamped: int, pct: int) -> None:
        if self._bar is not None:
            self._bar.setValue(clamped)
        if self._bar_value_label is not None:
            text = f"{pct}%"
            if text != self._last_bar_text:
                self._last_bar_text = text
                self._bar_value_label.setText(text)

    def set_alt_bar_level(self, level: int) -> None:
        if self._center_bar is None:
            return
        level += self._offset
        signed = max(-self._max_value, min(self._max_value, int(level)))
        if signed == self._last_alt_level:
            return
        self._last_alt_level = signed
        pct = round((signed / self._max_value) * 100) if self._max_value > 0 else 0
        invoke_main(self._apply_alt_bar_level, signed, pct)

    def _apply_alt_bar_level(self, signed: int, pct: int) -> None:
        if self._center_bar is not None:
            self._center_bar.set_signed_value(signed)
        if self._alt_bar_value_label is not None:
            text = f"+{pct}%" if pct > 0 else f"{pct}%"
            if text != self._last_alt_text:
                self._last_alt_text = text
                self._alt_bar_value_label.setText(text)

    def get_bar_level(self) -> int:
        return int(self._bar.value()) if self._bar is not None else 0

    def set_bar_width(self, width: int) -> None:
        clamped = max(80, int(width))
        if self._center_bar is not None:
            self._center_bar.setFixedWidth(min(clamped, 260))
        elif self._bar is not None:
            self._bar.setFixedWidth(min(clamped, 220))

    def set_bar_max(self, value: int) -> None:
        self._max_value = max(1, int(value))
        if self._center_bar is not None:
            invoke_main(self._center_bar.set_maximum, self._max_value)
        elif self._bar is not None:
            invoke_main(self._bar.setMaximum, self._max_value)

    def set_offset(self, value: int) -> None:
        self._offset = int(value)

    def set_active(self, value: Any, offset: int = 0) -> None:
        if value is None:
            return
        enabled = int(value + offset) > 0
        invoke_main(self.setEnabled, enabled)

    def set_present(self, value: Any, offset: int = 0) -> None:
        if value is None:
            return
        visible = int(value) + offset > 0
        invoke_main(self.setVisible, visible)

    def set_sensitive(self, sensitive: bool) -> None:
        invoke_main(self.setEnabled, bool(sensitive))

    def set_visible(self, visible: bool) -> None:
        invoke_main(self.setVisible, bool(visible))

    def set_size_request(self, width: int, height: int) -> None:
        if width > 0:
            self.setMinimumWidth(min(width, 540))
        if height > 0:
            self.setMinimumHeight(height)

    def set_margin_start(self, margin: int) -> None:
        m = self._outer.contentsMargins()
        self._outer.setContentsMargins(min(margin, 140), m.top(), m.right(), m.bottom())

    def set_margin_end(self, margin: int) -> None:
        m = self._outer.contentsMargins()
        self._outer.setContentsMargins(m.left(), m.top(), min(margin, 140), m.bottom())

    def set_vexpand(self, _expand: bool) -> None:
        pass


class QtEntryRow(BoxflatRow):
    """Drop-in Qt6 replacement for Adw.EntryRow."""

    textLengthChanged = pyqtSignal(object)

    def __init__(self, title: str = "", subtitle: str = "") -> None:
        super().__init__(title, subtitle)
        self._edit = QLineEdit(self)
        self._edit.setMinimumWidth(240)
        self._edit.textChanged.connect(lambda _t: self.textLengthChanged.emit(self))
        self._set_widget(self._edit)

    def set_text(self, text: str) -> None:
        invoke_main(self._edit.setText, "" if text is None else str(text))

    def get_text(self) -> str:
        return self._edit.text()

    def get_text_length(self) -> int:
        return len(self._edit.text())

    def connect(self, signal_name: str, callback: Callable[..., Any], *args: Any) -> None:
        if signal_name == "notify::text-length":
            self.textLengthChanged.connect(lambda row: callback(row, *args))
        else:
            super().connect(signal_name, callback, *args)


class QtExpanderRow(BoxflatRow):
    """Drop-in Qt6 replacement for Adw.ExpanderRow."""

    def __init__(self, title: str = "", subtitle: str = "") -> None:
        super().__init__(title, subtitle)
        self._expanded = False

        self._toggle_btn = QtCompatButton("▸", self)
        self._toggle_btn.setFlat(True)
        self._toggle_btn.setFixedWidth(28)
        self._toggle_btn.clicked.connect(lambda _checked=False: self.set_expanded(not self._expanded))
        self.add_suffix(self._toggle_btn)

        self._children_container = QWidget(self)
        self._children_layout = QVBoxLayout(self._children_container)
        self._children_layout.setContentsMargins(16, 4, 0, 0)
        self._children_layout.setSpacing(2)
        self._children_container.setVisible(False)
        self._outer_layout.addWidget(self._children_container)

    def add_row(self, row: QWidget) -> None:
        self._children_layout.addWidget(row)

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        invoke_main(self._apply_expanded, self._expanded)

    def _apply_expanded(self, expanded: bool) -> None:
        self._children_container.setVisible(expanded)
        self._toggle_btn.setText("▾" if expanded else "▸")


class QtButtonRow(BoxflatRow):
    """Drop-in Qt6 replacement for Adw.ButtonRow."""

    def __init__(self, title: str = "") -> None:
        super().__init__("", "")
        self._button = QtCompatButton(title, self)
        self._button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._button.clicked.connect(lambda _checked=False: self.activated.emit(self))
        self._outer_layout.addWidget(self._button)
        self._header_widget.setVisible(False)

    def set_end_icon_name(self, icon_name: str) -> None:
        self._button.set_icon_name(icon_name)

    def add_css_class(self, css_class: str) -> None:
        super().add_css_class(css_class)
        self._button.add_css_class(css_class)

    def set_sensitive(self, sensitive: bool) -> None:
        super().set_sensitive(sensitive)
        if hasattr(self, "_button"):
            self._button.set_sensitive(sensitive)


class QtAboutDialog(QDialog):
    """Native KDE/Qt About dialog compatible with Adw.AboutDialog API used in home.py."""

    def __init__(self) -> None:
        super().__init__()
        self._app_name = "Boxflat"
        self._version = ""
        self._developer = ""
        self._copyright = ""
        self._license = "GPL-3.0-only"
        self._comments = ""
        self._website = ""
        self._issue_url = ""
        self._links: list[tuple[str, str]] = []
        self._icon_name = "boxflat-qt"

    def set_application_name(self, name: str) -> None:
        self._app_name = name

    def set_application_icon(self, icon_name: str) -> None:
        self._icon_name = icon_name

    def set_version(self, version: str) -> None:
        self._version = version

    def set_developer_name(self, name: str) -> None:
        self._developer = name

    def set_copyright(self, text: str) -> None:
        self._copyright = text

    def set_license_type(self, license_type: Any) -> None:
        self._license = str(license_type)

    def set_issue_url(self, url: str) -> None:
        self._issue_url = url

    def set_website(self, url: str) -> None:
        self._website = url

    def add_link(self, title: str, url: str) -> None:
        self._links.append((title, url))

    def set_comments(self, comments: str) -> None:
        self._comments = comments

    def set_debug_info(self, _info: str) -> None:
        pass

    def _build(self) -> None:
        if self.layout() is not None:
            return
        self.setWindowTitle(f"About {APP_NAME}")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 16)
        layout.setSpacing(10)

        icon_label = QLabel(self)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setPixmap(app_icon().pixmap(64, 64))
        layout.addWidget(icon_label)

        version_text = format_version_label(self._version)
        title = QLabel(f"<b>{APP_NAME}</b>  {version_text}", self)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)

        if self._comments:
            comments = QLabel(self._comments, self)
            comments.setAlignment(Qt.AlignmentFlag.AlignCenter)
            comments.setWordWrap(True)
            layout.addWidget(comments)

        details = [
            f"Qt/KDE port: {FORK_AUTHOR}",
            f"Upstream Boxflat: {self._developer or UPSTREAM_AUTHOR}",
            f"License: {APP_LICENSE}",
            f"{FORK_COPYRIGHT}",
            f"{UPSTREAM_COPYRIGHT}",
        ]
        info = QLabel("\n".join(details), self)
        info.setObjectName("BoxflatSubtitle")
        info.setAlignment(Qt.AlignmentFlag.AlignCenter)
        info.setWordWrap(True)
        layout.addWidget(info)

        links_group = BoxflatPreferencesGroup("Links")
        link_items = [
            (f"{APP_NAME} repository", FORK_REPO_URL, FORK_REPO_URL),
            ("Report a Qt/KDE issue", "", FORK_ISSUES_URL),
            ("Upstream Boxflat", UPSTREAM_URL, UPSTREAM_URL),
            ("FFB Driver (universal-pidff)", "", FFB_DRIVER_URL),
            ("udev rules guide", "", UDEV_GUIDE_URL),
        ]
        for link_title, link_subtitle, link_url in link_items:
            row = BoxflatAdvanceRow(link_title, link_subtitle)
            row.subscribe(lambda *_a, u=link_url: QDesktopServices.openUrl(QUrl(u)))
            links_group.add(row)
        layout.addWidget(links_group)

        close_btn = QtCompatButton("Close", self)
        close_btn.clicked.connect(self.accept)
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    def present(self, parent: QWidget | None = None) -> None:
        self._build()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        if parent is not None:
            self.setParent(parent.window(), Qt.WindowType.Dialog)
        self.show()
        self.raise_()


class BoxflatPresetDialog(QDialog, EventDispatcher):
    """Qt6 / KDE preset configuration dialog with live process picker."""

    def __init__(self, presets_path: str, file_name: str) -> None:
        QDialog.__init__(self)
        EventDispatcher.__init__(self)

        self._process_list_group: BoxflatPreferencesGroup | None = None
        self._preset_handler = MozaPresetHandler(None)
        self._preset_handler.set_path(presets_path)
        self._preset_handler.set_name(file_name)

        self._register_events("save", "delete")

        self._initial_name = file_name.removesuffix(".yml")
        preset_name = file_name.removesuffix(".yml")
        self._preset_name = preset_name

        self.setWindowTitle("Preset settings")
        self.setMinimumSize(480, 460)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(16, 16, 16, 16)

        self._stack = QStackedWidget(self)
        root_layout.addWidget(self._stack)

        # Page 0: main preset settings
        main_page = QWidget(self)
        main_layout = QVBoxLayout(main_page)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(10)

        self._name_row = QtEntryRow(title="Preset name")
        self._name_row.set_text(preset_name)
        name_group = BoxflatPreferencesGroup()
        name_group.add(self._name_row)
        main_layout.addWidget(name_group)

        process_name = self._preset_handler.get_linked_process()
        self._auto_apply = BoxflatSwitchRow(
            "Apply automatically",
            "Apply when selected process is running",
        )
        self._auto_apply_name = BoxflatLabelRow("Process name")
        self._auto_apply_name.set_label(process_name)
        self._auto_apply_name.set_active(False)
        self._auto_apply.subscribe(self._auto_apply_name.set_active)

        self._auto_apply_select = BoxflatAdvanceRow("Select running process")
        self._auto_apply_select.set_active(False)
        self._auto_apply_select.subscribe(self._open_process_page)
        self._auto_apply.subscribe(self._auto_apply_select.set_active)

        self._auto_apply.set_value(len(process_name) > 0, mute=False)

        auto_group = BoxflatPreferencesGroup("Automatic activation")
        auto_group.add(self._auto_apply)
        auto_group.add(self._auto_apply_name)
        auto_group.add(self._auto_apply_select)
        main_layout.addWidget(auto_group)

        self._default = BoxflatSwitchRow(
            "Default preset",
            "Activate if no other automatic preset applies",
        )
        self._default.set_value(self._preset_handler.is_default())
        default_group = BoxflatPreferencesGroup()
        default_group.add(self._default)
        main_layout.addWidget(default_group)

        main_layout.addStretch(1)

        actions = QHBoxLayout()
        self._delete_row = QtCompatButton("Delete", main_page)
        self._delete_row.set_icon_name("user-trash-symbolic")
        self._delete_row.add_css_class("destructive-action")
        self._delete_row.clicked.connect(self._notify_delete)

        self._save_row = QtCompatButton("Save", main_page)
        self._save_row.set_icon_name("document-save-symbolic")
        self._save_row.add_css_class("suggested-action")
        self._save_row.clicked.connect(self._notify_save)
        self._name_row.connect(
            "notify::text-length",
            lambda e, *_a: self._save_row.set_sensitive(e.get_text_length() > 0),
        )

        actions.addWidget(self._delete_row)
        actions.addStretch(1)
        actions.addWidget(self._save_row)
        main_layout.addLayout(actions)

        self._stack.addWidget(main_page)

        # Page 1: process picker
        self._process_page = QWidget(self)
        self._process_layout = QVBoxLayout(self._process_page)
        self._process_layout.setContentsMargins(0, 0, 0, 0)
        self._process_layout.setSpacing(8)

        back_row = QHBoxLayout()
        back_btn = QtCompatButton("Back", self._process_page)
        back_btn.set_icon_name("go-previous-symbolic")
        back_btn.clicked.connect(lambda _checked=False: self._stack.setCurrentIndex(0))
        back_row.addWidget(back_btn)
        back_row.addStretch(1)
        self._process_layout.addLayout(back_row)

        self._filter_entry = QtEntryRow(title="Process name filter")
        filter_group = BoxflatPreferencesGroup()
        filter_group.add(self._filter_entry)
        self._process_layout.addWidget(filter_group)

        self._process_scroll = QScrollArea(self._process_page)
        self._process_scroll.setWidgetResizable(True)
        self._process_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._process_scroll_host = QWidget(self._process_scroll)
        self._process_scroll_layout = QVBoxLayout(self._process_scroll_host)
        self._process_scroll_layout.setContentsMargins(0, 0, 0, 0)
        self._process_scroll.setWidget(self._process_scroll_host)
        self._process_layout.addWidget(self._process_scroll, 1)

        self._filter_entry.connect("notify::text-length", lambda *_: self._list_processes())
        self._stack.addWidget(self._process_page)

    def present(self, parent: QWidget | None = None) -> None:
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        if parent is not None:
            self.setParent(parent.window(), Qt.WindowType.Dialog)
        self.show()
        self.raise_()

    def _notify_save(self, *_rest: Any) -> None:
        self.close()
        process_name = ""
        if self._auto_apply.get_value():
            process_name = self._auto_apply_name.get_label()
        self._preset_handler.set_linked_process(process_name)
        self._preset_handler.set_default(self._default.get_value())

        raw_name = self._name_row.get_text().strip().replace("/", "-").replace("\\", "-").strip(".")
        current_name = raw_name or self._initial_name
        if self._initial_name != current_name:
            self._preset_handler.copy_preset(current_name)
            self._dispatch("delete", self._preset_name)

        self._dispatch("save", self._preset_name)

    def _notify_delete(self, *_rest: Any) -> None:
        self.close()
        self._dispatch("delete", self._preset_name)

    def _open_process_page(self, *_rest: Any) -> None:
        self._stack.setCurrentIndex(1)
        self._list_processes()

    def _list_processes(self) -> None:
        if self._process_list_group is not None:
            self._process_scroll_layout.removeWidget(self._process_list_group)
            self._process_list_group.deleteLater()

        group = BoxflatPreferencesGroup("Process list")
        self._process_list_group = group
        self._process_scroll_layout.addWidget(group)

        name = self._filter_entry.get_text()
        if len(name) < 3:
            group.add(BoxflatLabelRow("Enter at least three letters"))
            return

        for proc_name in sorted(process_handler.list_processes(name)):
            row = BoxflatLabelRow(proc_name)
            row.subscribe(lambda *_a, n=proc_name: self._select_process(n))
            row.set_activatable(True)
            group.add(row)

    def _select_process(self, name: str) -> None:
        self._auto_apply_name.set_label(name)
        self._stack.setCurrentIndex(0)


class _QtAlignShim:
    CENTER = Qt.AlignmentFlag.AlignCenter
    FILL = Qt.AlignmentFlag.AlignJustify


class _QtLicenseShim:
    GPL_3_0 = "GPL-3.0-only"


class Gtk:
    """Minimal GTK namespace shim for the 4 upstream panels that touch Gtk directly."""

    Button = QtCompatButton
    Align = _QtAlignShim
    License = _QtLicenseShim


class Adw:
    """Minimal Adwaita namespace shim for the 4 upstream panels that touch Adw directly."""

    EntryRow = QtEntryRow
    ExpanderRow = QtExpanderRow
    ButtonRow = QtButtonRow
    AboutDialog = QtAboutDialog
    Application = object

    @staticmethod
    def get_minor_version() -> int:
        return 6


class GLib:
    """Minimal GLib shim routing idle_add safely to Qt's main thread."""

    @staticmethod
    def idle_add(fn: Callable[..., Any], *args: Any) -> None:
        invoke_main(fn, *args)


__all__ = [
    "Adw",
    "BUTTON_PALETTE_HEX",
    "BoxflatAdvanceRow",
    "BoxflatButtonLevelRow",
    "BoxflatButtonRow",
    "BoxflatCalibrationRow",
    "BoxflatColorPickerRow",
    "BoxflatComboRow",
    "BoxflatDialogRow",
    "BoxflatEqRow",
    "BoxflatLabelRow",
    "BoxflatLevelRow",
    "BoxflatMinMaxLevelRow",
    "BoxflatNewColorPickerRow",
    "BoxflatPreferencesGroup",
    "BoxflatPresetDialog",
    "BoxflatRow",
    "BoxflatSliderRow",
    "BoxflatSwitchRow",
    "BoxflatToggleButtonRow",
    "ComboRow",
    "GLib",
    "Gtk",
    "MOZA_FLAG_LEDS",
    "MOZA_RGB_BUTTONS",
    "MOZA_RPM_LEDS",
    "Notification",
    "NotificationPriority",
    "PICKER_COLORS",
    "QtAboutDialog",
    "QtButtonRow",
    "QtCompatButton",
    "QtEntryRow",
    "QtExpanderRow",
    "QtToggleSwitch",
    "process_handler",
]
