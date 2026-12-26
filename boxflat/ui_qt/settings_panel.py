# Copyright (c) 2026, Boxflat Qt/KDE contributors
# Based on Boxflat by Tomasz Pakuła (GPL-3.0-only)
"""Qt6 / KDE Plasma implementation of Boxflat's SettingsPanel base class."""

from __future__ import annotations

from typing import Any, Callable

from PyQt6.QtCore import QTimer, Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from boxflat.connection_manager import MozaConnectionManager
from boxflat.description_handler import DescriptionHandler
from boxflat.hid_handler import HidHandler
from boxflat.subscription import EventDispatcher
from boxflat.ui_qt.runtime import invoke_main, kde_icon, panel_icon
from boxflat.ui_qt.widgets import BoxflatPreferencesGroup, BoxflatRow, QtCompatButton


class _PreferencesPage(QScrollArea):
    """Scrollable centered KDE FormCard page holding preference groups."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        outer = QWidget(self)
        outer_layout = QHBoxLayout(outer)
        outer_layout.setContentsMargins(20, 16, 20, 24)
        outer_layout.setSpacing(0)

        self._column = QWidget(outer)
        self._column.setMaximumWidth(780)
        self._column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)

        self._layout = QVBoxLayout(self._column)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(10)
        self._layout.addStretch(1)

        outer_layout.addStretch(1)
        outer_layout.addWidget(self._column, 10)
        outer_layout.addStretch(1)

        self.setWidget(outer)

    def add(self, group: QWidget) -> None:
        # Insert right before the bottom stretch.
        insert_pos = max(0, self._layout.count() - 1)
        self._layout.insertWidget(insert_pos, group)

    def remove(self, group: QWidget) -> None:
        self._layout.removeWidget(group)
        group.setParent(None)
        group.deleteLater()


class SettingsPanel(EventDispatcher):
    """Drop-in Qt6 / KDE replacement for Boxflat's GTK4 SettingsPanel."""

    def __init__(
        self,
        title: str,
        button_callback: Callable[..., Any],
        connection_manager: MozaConnectionManager | None = None,
        hid_handler: HidHandler | None = None,
        description_handler: DescriptionHandler | None = None,
    ) -> None:
        super().__init__()

        self._register_event("active")

        self._title = title
        self._cm = connection_manager
        self._hid_handler = hid_handler
        self._description_handler = description_handler
        self._application: Any = None

        self._current_page: _PreferencesPage | None = None
        self._current_group: BoxflatPreferencesGroup | None = None
        self._current_stack: QStackedWidget | None = None
        self._tab_bar: QTabBar | None = None
        self._current_row: BoxflatRow | None = None

        self._groups: list[BoxflatPreferencesGroup] = []
        self._active = True
        self._shutdown = False

        self._page = QWidget()
        page_layout = QVBoxLayout(self._page)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.setSpacing(0)

        # Panel header bar (title + optional centered tab switcher for multi-tab panels)
        self._header_frame = QFrame(self._page)
        self._header_frame.setObjectName("BoxflatHeader")
        self._header_layout = QHBoxLayout(self._header_frame)
        self._header_layout.setContentsMargins(20, 10, 20, 10)
        self._header_layout.setSpacing(12)

        self._title_label = QLabel(title, self._header_frame)
        self._title_label.setObjectName("BoxflatPanelTitle")
        self._header_layout.addWidget(self._title_label)
        self._header_layout.addStretch(1)
        page_layout.addWidget(self._header_frame)

        # KDE KMessageWidget-style disconnected / status banner
        self._banner = QFrame(self._page)
        self._banner.setObjectName("BoxflatBanner")
        banner_layout = QHBoxLayout(self._banner)
        banner_layout.setContentsMargins(18, 8, 18, 8)
        banner_layout.setSpacing(10)

        self._banner_icon = QLabel(self._banner)
        warn_icon = kde_icon("dialog-warning-symbolic")
        if not warn_icon.isNull():
            self._banner_icon.setPixmap(warn_icon.pixmap(16, 16))
        banner_layout.addWidget(self._banner_icon)

        self._banner_title = QLabel("Device disconnected", self._banner)
        banner_layout.addWidget(self._banner_title, 1)

        self._banner_button = QtCompatButton("", self._banner)
        self._banner_button.setVisible(False)
        self._banner_button.clicked.connect(lambda _checked=False: self.hide_banner())
        banner_layout.addWidget(self._banner_button)

        self._banner.setVisible(False)
        page_layout.addWidget(self._banner)

        # Main content container
        self._content = QWidget(self._page)
        self._content_layout = QVBoxLayout(self._content)
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content_layout.setSpacing(0)
        page_layout.addWidget(self._content, 1)

        # Subtle bottom toast bar
        self._toast_label = QLabel("", self._page)
        self._toast_label.setObjectName("BoxflatToast")
        self._toast_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._toast_label.setVisible(False)
        page_layout.addWidget(self._toast_label, 0, Qt.AlignmentFlag.AlignHCenter)

        self._toast_timer = QTimer(self._page)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(lambda: self._toast_label.setVisible(False))

        self._button = self._prepare_button(title, button_callback)
        self.prepare_ui()

    def _prepare_button(self, title: str, button_callback: Callable[..., Any]) -> QtCompatButton:
        # Parent the button to the (hidden) panel page so activating a panel before
        # MainWindow adopts it can never expose the button as a top-level window
        # (visible as tiny floating windows during hidden autostart startup).
        button = QtCompatButton(title, self._page)
        button.setObjectName("BoxflatSidebarButton")
        button.setCheckable(True)
        button.setIcon(panel_icon(title))
        button.setVisible(False)
        button.clicked.connect(lambda _checked=False: button_callback(button))
        return button

    def prepare_ui(self) -> None:
        return

    def set_setting(self, value: Any) -> None:
        pass

    def get_setting(self) -> int:
        return 0

    def set_application(self, application: Any) -> None:
        self._application = application

    def show_banner(self, value: bool = True) -> None:
        invoke_main(self._banner.setVisible, bool(value))

    def hide_banner(self, *_args: Any) -> None:
        invoke_main(self._banner.setVisible, False)

    def set_banner_title(self, new_title: str) -> None:
        invoke_main(self._banner_title.setText, str(new_title))

    def set_banner_label(self, new_label: str) -> None:
        def _apply() -> None:
            text = str(new_label)
            self._banner_button.setText(text)
            self._banner_button.setVisible(bool(text))

        invoke_main(_apply)

    def show_toast(self, title: str, timeout: float = 0) -> None:
        def _apply() -> None:
            self._toast_label.setText(str(title))
            self._toast_label.setVisible(True)
            ms = int(float(timeout) * 1000) if timeout and timeout > 0 else 2500
            self._toast_timer.start(ms)

        invoke_main(_apply)

    def apply(self, *_args: Any) -> None:
        print(f"Applying {self.title} settings...")

    def on_shown(self) -> None:
        pass

    @property
    def content(self) -> QWidget:
        return self._page

    @property
    def button(self) -> QtCompatButton:
        return self._button

    @property
    def title(self) -> str:
        return self._title

    def deactivate_button(self) -> None:
        invoke_main(self._button.setChecked, False)

    def active(self, value: int) -> None:
        is_active = value > -1
        if is_active == self._active:
            return

        self._active = is_active
        self.set_banner_title("Device disconnected")
        self.set_banner_label("")
        self.show_banner(not is_active)

        for group in self._groups:
            group.set_sensitive(is_active)

        self._dispatch("active", is_active)
        invoke_main(self._button.setVisible, is_active)

    def open_url(self, url: str) -> None:
        invoke_main(QDesktopServices.openUrl, QUrl(url))

    def add_preferences_page(self, name: str = "", icon: str = "preferences-system-symbolic") -> None:
        page = _PreferencesPage(self._content)
        self._current_page = page

        if self._current_stack is None:
            while self._content_layout.count():
                item = self._content_layout.takeAt(0)
                if item and item.widget():
                    item.widget().setParent(None)
            self._content_layout.addWidget(page)
        else:
            self._current_stack.addWidget(page)
            if self._tab_bar is not None:
                idx = self._tab_bar.addTab(kde_icon(icon), name or f"Tab {self._current_stack.count()}")
                if idx == 0:
                    self._tab_bar.setCurrentIndex(0)

    def add_preferences_group(
        self,
        title: str = "",
        level_bar: bool = False,
        alt_level_bar: bool = False,
        suffix: bool = False,
    ) -> None:
        if self._current_page is None:
            self.add_preferences_page()

        group = BoxflatPreferencesGroup(title, level_bar, alt_level_bar, suffix)
        group.set_bar_width(240)
        self._current_group = group
        self._current_page.add(group)
        self._groups.append(group)

    def remove_preferences_group(self, group: BoxflatPreferencesGroup | None) -> None:
        if not group:
            return
        if group in self._groups:
            self._groups.remove(group)
        if self._current_page is not None:
            invoke_main(self._current_page.remove, group)

    def add_view_stack(self) -> None:
        stack = QStackedWidget(self._content)
        self._current_stack = stack
        while self._content_layout.count():
            item = self._content_layout.takeAt(0)
            if item and item.widget():
                item.widget().setParent(None)
        self._content_layout.addWidget(stack)

        tab_bar = QTabBar(self._header_frame)
        tab_bar.setExpanding(False)
        tab_bar.setDrawBase(False)
        tab_bar.setDocumentMode(True)
        tab_bar.currentChanged.connect(stack.setCurrentIndex)
        self._tab_bar = tab_bar
        self._header_layout.addWidget(tab_bar)

    def _add_row(self, row: Any, command: str | None = None, description: dict | None = None) -> None:
        if self._current_group is None:
            self.add_preferences_group()
        self._current_row = row

        if isinstance(row, BoxflatRow):
            row.set_width(520)

        invoke_main(self._current_group.add, row)

        tooltip_description = None
        if description is not None:
            tooltip_description = description
        elif command is not None and self._description_handler is not None:
            tooltip_description = self._description_handler.get_description(command)

        if tooltip_description is not None:
            if isinstance(row, BoxflatRow):
                row.set_tooltip_from_description(tooltip_description)
            elif hasattr(row, "set_tooltip_text"):
                row.set_tooltip_text(BoxflatRow._format_description(tooltip_description))
            elif hasattr(row, "setToolTip"):
                row.setToolTip(BoxflatRow._format_description(tooltip_description))

    def shutdown(self, *_args: Any) -> None:
        self._shutdown = True
