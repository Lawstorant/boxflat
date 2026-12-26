#! /usr/bin/env bash
# Copyright (c) 2025, Tomasz Pakuła Using Arch BTW

PREFIX=""
if [[ $1 == "add-prefix" ]]; then
    PREFIX="$2"
fi

# uninstall boxflat
if [[ $1 == "remove" || $3 == "remove" ]]; then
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
mkdir -p "$PREFIX/usr/share/metainfo"
mkdir -p "$PREFIX/usr/share/icons/hicolor/"

cp -r ./boxflat "$PREFIX/usr/share/boxflat/"
cp -r ./data "$PREFIX/usr/share/boxflat/"
cp -r ./icons/* "$PREFIX/usr/share/icons/hicolor/"
cp -r ./icons-qt/* "$PREFIX/usr/share/icons/hicolor/"
cp -r ./icons-qt "$PREFIX/usr/share/boxflat/"
cp -r ./udev "$PREFIX/usr/share/boxflat/"
cp entrypoint.py "$PREFIX/usr/share/boxflat/"
cp ./*metainfo.xml "$PREFIX/usr/share/metainfo/"

cp --preserve=mode "boxflat.sh" "$PREFIX/usr/bin/boxflat"
cp --preserve=mode "boxflat-qt.sh" "$PREFIX/usr/bin/boxflat-qt"
cp ./*.desktop "$PREFIX/usr/share/applications/"
cp udev/* "$PREFIX/usr/lib/udev/rules.d/"

# refresh udev so the rules take effect immadietely
if [[ $1 == "no-udev" || $3 == "no-udev" ]]; then
    exit 0
fi

udevadm control --reload
udevadm trigger --attr-match=subsystem=tty
