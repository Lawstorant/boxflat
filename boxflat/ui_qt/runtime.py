# Copyright (c) 2026, Boxflat Qt/KDE contributors
"""Core Qt6 runtime utilities: thread marshaling, KDE theme/icons, markup sanitization."""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Callable

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QThread, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap
from PyQt6.QtWidgets import QApplication, QStyle


DEFAULT_UI_BACKEND = "auto"

# Mapping of GTK symbolic icon names used by Boxflat to native KDE/freedesktop names first.
ICON_FALLBACKS: dict[str, tuple[str, ...]] = {
    "go-next-symbolic": ("go-next", "arrow-right"),
    "list-add-symbolic": ("list-add", "add"),
    "view-refresh-symbolic": ("view-refresh", "refresh"),
    "document-save-symbolic": ("document-save", "document-save-as"),
    "user-trash-symbolic": ("edit-delete", "user-trash"),
    "preferences-system-symbolic": ("configure", "preferences-system"),
    "preferences-other-symbolic": ("preferences-other", "configure"),
    "input-gaming-symbolic": ("input-gaming", "applications-games"),
    "applications-games-symbolic": ("applications-games", "input-gaming"),
    "speedometer-symbolic": ("utilities-system-monitor", "preferences-system"),
    "dialog-information-symbolic": ("dialog-information", "help-about"),
    "dialog-warning-symbolic": ("dialog-warning", "emblem-warning"),
    "go-previous-symbolic": ("go-previous", "arrow-left"),
    "network-cellular-signal-excellent-symbolic": ("view-statistics", "audio-volume-high", "preferences-system"),
}

# Built-in Qt standard icon fallbacks when no icon theme provides a requested icon.
STANDARD_ICON_FALLBACKS: dict[str, QStyle.StandardPixmap] = {
    "go-next": QStyle.StandardPixmap.SP_ArrowRight,
    "go-previous": QStyle.StandardPixmap.SP_ArrowLeft,
    "view-refresh": QStyle.StandardPixmap.SP_BrowserReload,
    "document-save": QStyle.StandardPixmap.SP_DialogSaveButton,
    "edit-delete": QStyle.StandardPixmap.SP_TrashIcon,
    "user-trash": QStyle.StandardPixmap.SP_TrashIcon,
    "dialog-warning": QStyle.StandardPixmap.SP_MessageBoxWarning,
    "dialog-information": QStyle.StandardPixmap.SP_MessageBoxInformation,
    "go-home": QStyle.StandardPixmap.SP_DirHomeIcon,
    "user-home": QStyle.StandardPixmap.SP_DirHomeIcon,
    "configure": QStyle.StandardPixmap.SP_FileDialogDetailedView,
    "preferences-system": QStyle.StandardPixmap.SP_FileDialogDetailedView,
    "drive-removable-media-usb": QStyle.StandardPixmap.SP_DriveHDIcon,
}

DARK_ICON_THEMES = ("breeze-dark", "Papirus-Dark", "Yaru-dark", "breeze", "Papirus", "hicolor")
LIGHT_ICON_THEMES = ("breeze", "Papirus-Light", "Papirus", "Yaru", "breeze-dark", "hicolor")

PANEL_ICONS: dict[str, tuple[str, ...]] = {
    "Home": ("go-home", "user-home"),
    "Base": ("speedometer", "configure"),
    "Dash": ("dashboard-show", "utilities-system-monitor"),
    "Wheel": ("transform-rotate", "compass"),
    "Wheel Old": ("compass", "transform-rotate"),
    "Pedals": ("view-statistics", "preferences-desktop-peripherals"),
    "H-Pattern Shifter": ("input-dialpad", "configure"),
    "Sequential Shifter": ("object-flip-vertical", "view-sort"),
    "Handbrake": ("media-playback-pause", "dialog-cancel"),
    "Multifunction Stalks": ("input-keyboard", "preferences-desktop-peripherals"),
    "Universal Hub": ("drive-removable-media-usb", "network-wired"),
    "Presets": ("document-save", "folder-favorites"),
    "Generic Devices": ("dialog-input-devices", "input-gaming", "applications-games"),
    "Other": ("preferences-other", "configure"),
}


_CALL_EVENT_TYPE = QEvent.Type(QEvent.registerEventType())


class _InvokeEvent(QEvent):
    """Custom QEvent carrying a callable + args for main-thread execution."""

    def __init__(self, fn: Callable[..., Any], args: tuple, kwargs: dict) -> None:
        super().__init__(_CALL_EVENT_TYPE)
        self.fn = fn
        self.args = args
        self.kwargs = kwargs


class _MainThreadInvoker(QObject):
    """Receives _InvokeEvent instances on the Qt GUI thread."""

    def customEvent(self, event: QEvent) -> None:  # noqa: N802
        if isinstance(event, _InvokeEvent):
            try:
                event.fn(*event.args, **event.kwargs)
            except (RuntimeError, KeyboardInterrupt):
                # Underlying C++ Qt widget was already destroyed or process is interrupting.
                pass


_invoker: _MainThreadInvoker | None = None


def _ensure_invoker_on_gui_thread() -> _MainThreadInvoker | None:
    global _invoker
    app = QCoreApplication.instance()
    if app is None:
        return None
    if _invoker is None and QThread.currentThread() == app.thread():
        _invoker = _MainThreadInvoker(app)
    return _invoker


def invoke_main(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
    """Execute *fn* on the Qt main thread (immediately if already on it, posted otherwise)."""
    if not callable(fn):
        return
    app = QCoreApplication.instance()
    if app is None or QThread.currentThread() == app.thread():
        try:
            fn(*args, **kwargs)
        except RuntimeError:
            pass
        return

    invoker = _ensure_invoker_on_gui_thread()
    if invoker is None:
        return
    QCoreApplication.postEvent(invoker, _InvokeEvent(fn, args, kwargs))


def _icon_theme_dirs(search_paths: list[str] | None = None) -> list[Path]:
    paths = list(search_paths) if search_paths is not None else list(QIcon.themeSearchPaths())
    for default_dir in (
        os.path.expanduser("~/.local/share/icons"),
        "/usr/local/share/icons",
        "/usr/share/icons",
    ):
        if default_dir not in paths:
            paths.append(default_dir)
    return [Path(p) for p in paths if not p.startswith(":")]


def find_installed_icon_theme(
    candidates: tuple[str, ...],
    search_paths: list[str] | None = None,
) -> str:
    """Return the first icon theme name from *candidates* installed on disk."""
    dirs = _icon_theme_dirs(search_paths)
    for name in candidates:
        for base in dirs:
            if (base / name / "index.theme").is_file():
                return name
    return ""


def configure_icon_theme(
    palette: QPalette | None = None,
    search_paths: list[str] | None = None,
) -> tuple[str, str]:
    """Configure a valid installed icon theme and fallback theme for Qt/KDE.

    Avoids broken/missing theme lookups (such as ``AdwaitaLegacy``) and ensures
    a real installed Breeze/Papirus fallback is always registered.
    """
    if search_paths is None:
        current_paths = list(QIcon.themeSearchPaths())
        updated = False
        for default_dir in (
            os.path.expanduser("~/.local/share/icons"),
            "/usr/local/share/icons",
            "/usr/share/icons",
        ):
            if default_dir not in current_paths and Path(default_dir).is_dir():
                current_paths.append(default_dir)
                updated = True
        if updated:
            QIcon.setThemeSearchPaths(current_paths)

    is_dark = False
    if palette is not None:
        is_dark = palette.color(QPalette.ColorRole.Window).lightness() < 128

    candidates = DARK_ICON_THEMES if is_dark else LIGHT_ICON_THEMES
    fallback = find_installed_icon_theme(candidates, search_paths=search_paths)
    if fallback:
        QIcon.setFallbackThemeName(fallback)

    current = QIcon.themeName()
    current_exists = bool(current and find_installed_icon_theme((current,), search_paths=search_paths))
    if not current_exists and fallback:
        QIcon.setThemeName(fallback)
        current = fallback

    return current, fallback


def ensure_qapplication(argv: list[str] | None = None) -> QApplication:
    """Return the existing QApplication instance or create one safely."""
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        app = QApplication(argv if argv is not None else sys.argv)
    configure_icon_theme(app.palette())
    _ensure_invoker_on_gui_thread()
    return app


def is_kde_desktop(env: dict[str, str] | None = None) -> bool:
    """Return True when the current desktop session looks like KDE Plasma."""
    mapping = os.environ if env is None else env
    desktop = " ".join(
        mapping.get(key, "")
        for key in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION", "KDE_FULL_SESSION")
    ).lower()
    return "kde" in desktop or "plasma" in desktop or mapping.get("KDE_FULL_SESSION") == "true"


def resolve_ui_backend(
    requested: str = "auto",
    env: dict[str, str] | None = None,
    qt_available: bool | None = None,
    gtk_available: bool | None = None,
) -> str:
    """Resolve which UI backend ('qt' or 'gtk') should be launched.

    Precedence:
    1. Explicit ``requested`` ('qt' or 'gtk')
    2. ``BOXFLAT_UI`` environment variable ('qt' or 'gtk')
    3. Auto-detection: prefer Qt on KDE Plasma (or whenever GTK is unavailable),
       otherwise fall back to GTK if available, else Qt.
    """
    mapping = os.environ if env is None else env
    choice = (requested or "auto").strip().lower()
    if choice == "auto":
        env_choice = mapping.get("BOXFLAT_UI", "").strip().lower()
        if env_choice in ("qt", "gtk"):
            choice = env_choice

    if choice in ("qt", "gtk"):
        return choice

    if qt_available is None:
        try:
            import PyQt6  # noqa: F401
            qt_available = True
        except ImportError:
            qt_available = False

    if gtk_available is None:
        try:
            import gi  # noqa: F401
            gtk_available = True
        except ImportError:
            gtk_available = False

    if is_kde_desktop(mapping) and qt_available:
        return "qt"
    if qt_available and not gtk_available:
        return "qt"
    if gtk_available:
        return "gtk"
    if qt_available:
        return "qt"
    return "qt"


def kde_icon(name: str, *extra_fallbacks: str) -> QIcon:
    """Load an icon preferring native KDE/freedesktop names with QStyle fallback."""
    candidates: list[str] = []
    # Prefer non-symbolic KDE/freedesktop names before GTK '-symbolic' names so
    # KIconThemes resolves directly from the active theme without walking AdwaitaLegacy.
    candidates.extend(ICON_FALLBACKS.get(name, ()))
    if name.endswith("-symbolic"):
        candidates.append(name.removesuffix("-symbolic"))
    candidates.append(name)
    candidates.extend(extra_fallbacks)

    seen: set[str] = set()
    ordered: list[str] = []
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        ordered.append(candidate)

    for candidate in ordered:
        icon = QIcon.fromTheme(candidate)
        if not icon.isNull():
            return icon

    app = QApplication.instance()
    if isinstance(app, QApplication):
        style = app.style()
        for candidate in ordered:
            std = STANDARD_ICON_FALLBACKS.get(candidate)
            if std is not None:
                icon = style.standardIcon(std)
                if not icon.isNull():
                    return icon
    return QIcon()


def panel_icon(title: str) -> QIcon:
    """Return a theme icon matching a Boxflat panel name."""
    names = PANEL_ICONS.get(title, ("configure", "preferences-system"))
    return kde_icon(*names)


STATUS_DOT_COLORS: dict[str, str] = {
    "connected": "#2ecc71",
    "connecting": "#f1c40f",
    "disconnected": "#8c8c8c",
}


def status_dot_icon(state: bool | str, size: int = 16) -> QIcon:
    """Create a crisp circular status dot icon (green/yellow/gray)."""
    if isinstance(state, bool):
        key = "connected" if state else "disconnected"
    else:
        key = str(state).strip().lower()
    color_hex = STATUS_DOT_COLORS.get(key, STATUS_DOT_COLORS["disconnected"])

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color_hex))
    margin = max(3, size // 4)
    diameter = size - margin * 2
    painter.drawEllipse(margin, margin, diameter, diameter)
    painter.end()
    return QIcon(pixmap)


def app_icon(data_path: str | None = None) -> QIcon:
    """Return the blue Boxflat-Qt icon from icons-qt/, theme, or upstream fallback."""
    candidates: list[Path] = []
    if data_path:
        base = Path(data_path).resolve()
        candidates.append(base.parent / "icons-qt" / "scalable" / "apps" / "boxflat-qt.svg")
    repo_root = Path(__file__).resolve().parents[2]
    candidates.append(repo_root / "icons-qt" / "scalable" / "apps" / "boxflat-qt.svg")

    for path in candidates:
        if path.is_file():
            return QIcon(str(path))

    for theme_name in ("boxflat-qt", "io.github.lawstorant.boxflat"):
        themed = QIcon.fromTheme(theme_name)
        if not themed.isNull():
            return themed

    fallback_candidates: list[Path] = []
    if data_path:
        base = Path(data_path).resolve()
        fallback_candidates.append(base.parent / "icons" / "scalable" / "apps" / "io.github.lawstorant.boxflat.svg")
    fallback_candidates.append(repo_root / "icons" / "scalable" / "apps" / "io.github.lawstorant.boxflat.svg")

    for path in fallback_candidates:
        if path.is_file():
            return QIcon(str(path))
    return kde_icon("input-gaming")


_PANGO_BGCOLOR_SPAN = re.compile(
    r"""<span\b[^>]*\bbgcolor\s*=\s*["'][^"']*["'][^>]*>(.*?)</span>""",
    re.IGNORECASE | re.DOTALL,
)
_TT_TAG = re.compile(r"<(/?)tt>", re.IGNORECASE)
_PLAIN_SPAN = re.compile(r"</?span\b[^>]*>", re.IGNORECASE)


def pango_to_qt_html(text: str) -> str:
    """Convert Boxflat's Pango-markup warning text into theme-safe Qt RichText HTML."""
    if not text:
        return ""

    def _replace_code_span(match: re.Match[str]) -> str:
        inner = _TT_TAG.sub("", match.group(1)).strip()
        return f"<code>{inner}</code>"

    converted = _PANGO_BGCOLOR_SPAN.sub(_replace_code_span, text.strip())
    converted = _TT_TAG.sub(lambda m: f"<{m.group(1)}code>", converted)
    converted = _PLAIN_SPAN.sub("", converted)

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", converted) if p.strip()]
    if not paragraphs:
        return ""
    return "".join(f"<p>{p.replace(chr(10), '<br/>')}</p>" for p in paragraphs)


def build_kde_stylesheet(palette: QPalette) -> str:
    """Build a minimal palette-driven stylesheet for KDE Plasma 6 FormCard styling.

    Uses only system QPalette roles so Breeze Light, Breeze Dark, and custom
    KDE accent/color schemes are always respected automatically.
    """
    window = palette.color(QPalette.ColorRole.Window).name()
    base = palette.color(QPalette.ColorRole.Base).name()
    alt_base = palette.color(QPalette.ColorRole.AlternateBase).name()
    mid = palette.color(QPalette.ColorRole.Mid).name()
    button = palette.color(QPalette.ColorRole.Button).name()
    text = palette.color(QPalette.ColorRole.WindowText).name()
    disabled_text = palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText).name()
    highlight = palette.color(QPalette.ColorRole.Highlight).name()
    highlighted_text = palette.color(QPalette.ColorRole.HighlightedText).name()
    muted = palette.color(QPalette.ColorRole.PlaceholderText).name()

    return f"""
    QFrame#BoxflatSidebar {{
        background-color: {alt_base};
        border-right: 1px solid {mid};
    }}
    QFrame#BoxflatHeader {{
        background-color: {window};
        border-bottom: 1px solid {mid};
    }}
    QFrame#BoxflatCard {{
        background-color: {base};
        border: 1px solid {mid};
        border-radius: 8px;
    }}
    QFrame#BoxflatRowDivider {{
        background-color: {mid};
        max-height: 1px;
        min-height: 1px;
    }}
    QLabel#BoxflatGroupTitle {{
        font-size: 13pt;
        font-weight: 600;
        color: {text};
    }}
    QLabel#BoxflatGroupTitle:disabled {{
        color: {disabled_text};
    }}
    QLabel#BoxflatSubtitle {{
        font-size: 9pt;
        color: {muted};
    }}
    QLabel#BoxflatSubtitle:disabled {{
        color: {disabled_text};
    }}
    QLabel#BoxflatPanelTitle {{
        font-size: 14pt;
        font-weight: 600;
        color: {text};
    }}
    QPushButton#BoxflatSidebarButton {{
        text-align: left;
        padding: 8px 12px;
        border: 1px solid transparent;
        border-radius: 6px;
        background-color: transparent;
        color: {text};
        outline: none;
    }}
    QPushButton#BoxflatSidebarButton:hover {{
        background-color: {base};
        border-color: {mid};
    }}
    QPushButton#BoxflatSidebarButton:checked {{
        background-color: {highlight};
        color: {highlighted_text};
        font-weight: 600;
    }}
    QPushButton#BoxflatToggleSegment {{
        padding: 5px 12px;
        border: 1px solid {mid};
        border-radius: 5px;
        background-color: {button};
        color: {text};
    }}
    QPushButton#BoxflatToggleSegment:hover {{
        border-color: {highlight};
    }}
    QPushButton#BoxflatToggleSegment:checked {{
        background-color: {highlight};
        color: {highlighted_text};
        border-color: {highlight};
        font-weight: 600;
    }}
    QPushButton#BoxflatToggleSegment:disabled {{
        color: {disabled_text};
        border-color: {mid};
    }}
    QPushButton#BoxflatToggleSegment:checked:disabled {{
        background-color: {mid};
        color: {disabled_text};
        border-color: {mid};
    }}
    QFrame#BoxflatBanner {{
        background-color: {alt_base};
        border-bottom: 1px solid {mid};
    }}
    QLabel#BoxflatToast {{
        background-color: {highlight};
        color: {highlighted_text};
        border-radius: 6px;
        padding: 8px 16px;
        font-weight: 600;
    }}
    QPushButton[boxflatRole="suggested"] {{
        background-color: {highlight};
        color: {highlighted_text};
        font-weight: 600;
        padding: 6px 14px;
        border: 1px solid {highlight};
        border-radius: 5px;
    }}
    QPushButton[boxflatRole="suggested"]:disabled {{
        background-color: {button};
        color: {disabled_text};
        border: 1px solid {mid};
    }}
    QPushButton[boxflatRole="destructive"] {{
        background-color: #c0392b;
        color: #ffffff;
        font-weight: 600;
        padding: 6px 14px;
        border: 1px solid #c0392b;
        border-radius: 5px;
    }}
    QPushButton[boxflatRole="destructive"]:disabled {{
        background-color: {button};
        color: {disabled_text};
        border: 1px solid {mid};
    }}
    """


class NotificationPriority:
    """Drop-in shim for Gio.NotificationPriority."""

    NORMAL = 0
    LOW = 1
    HIGH = 2
    URGENT = 3


class Notification:
    """Drop-in shim for Gio.Notification used by PresetSettings and MyApp."""

    def __init__(self, title: str = "", body: str = "") -> None:
        self.title = title
        self.body = body
        self.priority = NotificationPriority.NORMAL

    def set_title(self, title: str) -> None:
        self.title = str(title)

    def set_body(self, body: str) -> None:
        self.body = str(body)

    def set_priority(self, priority: int) -> None:
        self.priority = priority
