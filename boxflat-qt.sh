#!/usr/bin/env sh
# Copyright (c) 2026, Boxflat Qt/KDE contributors

COMMAND="python3 /usr/share/boxflat/entrypoint.py --ui qt"

if [ "$FLATPAK_ID" = "io.github.lawstorant.boxflat" ]; then
    COMMAND="python3 /app/share/boxflat/entrypoint.py --flatpak --ui qt"
fi

exec $COMMAND "$@"
