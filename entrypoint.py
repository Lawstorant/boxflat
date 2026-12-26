#!/usr/bin/env python3
# Copyright (c) 2025, Tomasz Pakuła Using Arch BTW

import argparse
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser("boxflat")
    parser.add_argument("--local", help="Run boxflat from repository folder", action="store_true", required=False)
    parser.add_argument("--dry-run", help="Don't send any data to the serial devices", action="store_true", required=False)
    parser.add_argument("--data-path", help="Use arbitrary data path", type=str, required=False)
    parser.add_argument("--flatpak", help="for flatpak usage", action="store_true", required=False)
    parser.add_argument("--custom", help="Enable custom commands entry", action="store_true", required=False)
    parser.add_argument("--autostart", help="For the autostart handling", action="store_true", required=False)
    parser.add_argument(
        "--ui",
        help="Select UI frontend (default: gtk for original boxflat; use qt or boxflat-qt for Qt/KDE)",
        choices=["gtk", "qt", "auto"],
        default=None,
        required=False,
    )
    parser.add_argument(
        "--demo",
        help="Show all device panels in Qt UI for preview without Moza hardware",
        action="store_true",
        required=False,
    )
    args = parser.parse_args()

    data_path = "/usr/share/boxflat/data"
    config_path = "~/.config/boxflat/"
    os.environ["BOXFLAT_FLATPAK_EDITION"] = "false"

    if args.data_path:
        data_path = args.data_path
        print(f"Data path: {args.data_path}")

    if args.local:
        data_path = "data"

    if args.flatpak:
        data_path = "/app/share/boxflat/data"
        os.environ["BOXFLAT_FLATPAK_EDITION"] = "true"

    requested_ui = (args.ui if args.ui is not None else os.environ.get("BOXFLAT_UI", "gtk")).strip().lower()
    if requested_ui == "gtk":
        ui_backend = "gtk"
    else:
        try:
            from boxflat.ui_qt.runtime import resolve_ui_backend
            ui_backend = resolve_ui_backend(requested_ui)
        except ImportError:
            if requested_ui == "qt":
                raise
            ui_backend = "gtk"
    os.environ["BOXFLAT_UI"] = ui_backend

    if ui_backend == "qt":
        import boxflat.ui_qt.app as qt_app
        from boxflat.ui_qt.branding import QT_APP_ID

        box = qt_app.MyApp(
            data_path,
            config_path,
            args.dry_run,
            args.custom,
            args.autostart,
            application_id=QT_APP_ID,
            demo=args.demo,
            single_instance=True,
        )
        return box.run()

    if not args.dry_run:
        from boxflat.ui_qt.conflicts import resolve_gtk_launch_conflict

        has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
        if not resolve_gtk_launch_conflict(autostart=args.autostart, interactive=has_display):
            return 0

    import boxflat.app as app

    box = app.MyApp(data_path,
        config_path,
        args.dry_run,
        args.custom,
        args.autostart,
        application_id="io.github.lawstorant.boxflat"
    )

    try:
        from trayer import TrayIcon

        tray = TrayIcon(
            app_id="io.github.lawstorant.boxflat",
            title="Boxflat",
            icon_name="io.github.lawstorant.boxflat"
        )

        tray.set_left_click(box.show_window)
        tray.add_menu_item("Show Window", callback=box.show_window)
        tray.add_menu_item("Hide Window", callback=box.hide_window)
        tray.add_menu_separator()
        tray.add_menu_item("Quit", callback=box.quit)

        tray.setup()

    except (ModuleNotFoundError, ImportError):
        print("Mising support for tray icons (trayer python module)")

    return box.run()


if __name__ == "__main__":
    sys.exit(main())
