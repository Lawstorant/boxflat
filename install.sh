#! /usr/bin/env bash
# Copyright (c) 2025, Tomasz Pakuła Using Arch BTW
# Copyright (c) 2026, Serhii Malieiev (Boxflat-Qt)

set -e

PREFIX=""
REMOVE=0
NO_UDEV=0
QT_ONLY=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        add-prefix)
            if [[ -z "${2:-}" ]]; then
                echo "Error: add-prefix requires a directory argument" >&2
                exit 1
            fi
            PREFIX="$2"
            shift 2
            ;;
        remove)
            REMOVE=1
            shift
            ;;
        no-udev)
            NO_UDEV=1
            shift
            ;;
        --qt-only)
            QT_ONLY=1
            shift
            ;;
        -h|--help)
            cat <<'EOF'
Usage: ./install.sh [OPTIONS]

Options:
  --qt-only          Install (or remove) only Boxflat-Qt (Qt6/KDE launcher, icon, .desktop)
  add-prefix <DIR>   Install into staging prefix <DIR>
  no-udev            Skip udevadm reload/trigger (useful for packaging)
  remove             Uninstall Boxflat (combine with --qt-only to remove only Qt files)
  -h, --help         Show this help message
EOF
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            exit 1
            ;;
    esac
done

# uninstall boxflat
if [[ $REMOVE -eq 1 ]]; then
    if [[ $QT_ONLY -eq 1 ]]; then
        rm -f "$PREFIX/usr/share/applications/io.github.sexol123.boxflat-qt.desktop"
        rm -f "$PREFIX/usr/bin/boxflat-qt"
        rm -f "$PREFIX/usr/share/icons/hicolor/scalable/apps/boxflat-qt.svg"
        rm -rf "$PREFIX/usr/share/boxflat/icons-qt"
        # If classic GTK boxflat is not installed, remove shared runtime and udev rules too.
        if [[ ! -f "$PREFIX/usr/bin/boxflat" ]]; then
            rm -rf "$PREFIX/usr/share/boxflat"
            rm -f "$PREFIX/usr/lib/udev/rules.d/"*boxflat*.rules
        fi
        exit 0
    fi

    rm -f "$PREFIX/usr/share/applications/"*boxflat*.desktop
    rm -f "$PREFIX/usr/bin/boxflat" "$PREFIX/usr/bin/boxflat-qt"
    rm -f "$PREFIX/usr/share/metainfo/"*boxflat*
    rm -rf "$PREFIX/usr/share/boxflat"
    rm -f "$PREFIX/usr/share/icons/hicolor/scalable/apps/boxflat-qt.svg"
    rm -f "$PREFIX/usr/share/icons/hicolor/scalable/apps/io.github.lawstorant.boxflat.svg"
    rm -f "$PREFIX/usr/lib/udev/rules.d/"*boxflat*.rules
    exit 0
fi

if [[ -n $PREFIX ]]; then
    mkdir -p "$PREFIX/usr/lib/udev/rules.d"
    mkdir -p "$PREFIX/usr/bin"
    mkdir -p "$PREFIX/usr/share/applications"
fi

mkdir -p "$PREFIX/usr/share/boxflat"
mkdir -p "$PREFIX/usr/share/icons/hicolor/"

cp -r ./boxflat "$PREFIX/usr/share/boxflat/"
cp -r ./data "$PREFIX/usr/share/boxflat/"
cp -r ./icons-qt/* "$PREFIX/usr/share/icons/hicolor/"
cp -r ./icons-qt "$PREFIX/usr/share/boxflat/"
cp -r ./udev "$PREFIX/usr/share/boxflat/"
cp entrypoint.py "$PREFIX/usr/share/boxflat/"
cp --preserve=mode "boxflat-qt.sh" "$PREFIX/usr/bin/boxflat-qt"
cp ./io.github.sexol123.boxflat-qt.desktop "$PREFIX/usr/share/applications/"
cp udev/* "$PREFIX/usr/lib/udev/rules.d/"

if [[ $QT_ONLY -eq 0 ]]; then
    mkdir -p "$PREFIX/usr/share/metainfo"
    cp -r ./icons/* "$PREFIX/usr/share/icons/hicolor/"
    cp ./*metainfo.xml "$PREFIX/usr/share/metainfo/"
    cp --preserve=mode "boxflat.sh" "$PREFIX/usr/bin/boxflat"
    cp ./io.github.lawstorant.boxflat.desktop "$PREFIX/usr/share/applications/"
fi

# refresh udev so the rules take effect immediately
if [[ $NO_UDEV -eq 1 ]]; then
    exit 0
fi

if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload || true
    udevadm trigger --attr-match=subsystem=tty || true
fi
