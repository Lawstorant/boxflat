# Copyright (c) 2026, Boxflat Qt/KDE contributors
"""Qt6 / KDE Plasma native UI layer for Boxflat."""

import os

os.environ.setdefault("BOXFLAT_FLATPAK_EDITION", "false")

__all__ = [
    "DEFAULT_UI_BACKEND",
    "Notification",
    "NotificationPriority",
    "ensure_qapplication",
    "invoke_main",
    "pango_to_qt_html",
    "resolve_ui_backend",
]


def __getattr__(name: str):
    """Lazily load runtime symbols so pure-Python submodules work without PyQt6."""
    if name in __all__:
        from . import runtime

        return getattr(runtime, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
