# Copyright (c) 2026, Boxflat Qt/KDE contributors
"""Qt6 / KDE Plasma native UI layer for Boxflat."""

import os

os.environ.setdefault("BOXFLAT_FLATPAK_EDITION", "false")

from .runtime import (
    DEFAULT_UI_BACKEND,
    Notification,
    NotificationPriority,
    ensure_qapplication,
    invoke_main,
    pango_to_qt_html,
    resolve_ui_backend,
)

__all__ = [
    "DEFAULT_UI_BACKEND",
    "Notification",
    "NotificationPriority",
    "ensure_qapplication",
    "invoke_main",
    "pango_to_qt_html",
    "resolve_ui_backend",
]
