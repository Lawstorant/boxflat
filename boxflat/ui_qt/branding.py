# Copyright (c) 2026, Serhii Malieiev (Boxflat-Qt)
"""Single source of truth for Boxflat-Qt fork metadata, attribution, and links."""

APP_NAME = "Boxflat-Qt"
QT_APP_ID = "io.github.sexol123.boxflat-qt"
QT_PORT_VERSION = "0.1.0"
APP_LICENSE = "GPL-3.0-only"

FORK_AUTHOR = "Serhii Malieiev"
FORK_COPYRIGHT = "© 2026 Serhii Malieiev (Boxflat-Qt)"
FORK_REPO_URL = "https://github.com/sexol123/boxflat-qt"
FORK_ISSUES_URL = f"{FORK_REPO_URL}/issues/new"

UPSTREAM_NAME = "Boxflat"
UPSTREAM_AUTHOR = "Tomasz Pakuła"
UPSTREAM_COPYRIGHT = "© 2025 Tomasz Pakuła (Using Arch BTW)"
UPSTREAM_URL = "https://github.com/Lawstorant/boxflat"
UDEV_GUIDE_URL = f"{UPSTREAM_URL}?tab=readme-ov-file#udev-rule-installation-for-flatpak"
FFB_DRIVER_URL = "https://github.com/JacKeTUs/universal-pidff"


def format_version_label(upstream_version: str) -> str:
    """Format combined upstream + Qt port version label."""
    base = (upstream_version or "").strip()
    if base:
        return f"{base} · Qt {QT_PORT_VERSION}"
    return f"Qt {QT_PORT_VERSION}"
