# Copyright (c) 2026, Serhii Malieiev (Boxflat-Qt)
"""Single-instance Unix socket guard so launching Boxflat-Qt twice focuses the existing window."""

from __future__ import annotations

import os
import socket
import tempfile
from pathlib import Path
from threading import Event, Thread
from typing import Callable


from boxflat.ui_qt.branding import QT_APP_ID


def default_socket_path(app_id: str = QT_APP_ID) -> Path:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(runtime_dir) if runtime_dir and os.path.isdir(runtime_dir) else Path(tempfile.gettempdir())
    safe_id = app_id.replace("/", "_")
    return base / f"{safe_id}-{os.getuid()}.sock"


class SingleInstanceGuard:
    """Ensures only one Boxflat-Qt instance runs per user session."""

    def __init__(self, socket_path: str | os.PathLike[str] | None = None) -> None:
        self._path = Path(socket_path) if socket_path is not None else default_socket_path()
        self._server: socket.socket | None = None
        self._stop = Event()
        self._thread: Thread | None = None
        self._on_activate: Callable[[], None] | None = None

    @property
    def socket_path(self) -> Path:
        return self._path

    def try_notify_existing(self, command: str = "SHOW") -> bool:
        """If another instance is listening, send *command* and return True."""
        if not self._path.exists():
            return False
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(0.5)
        try:
            client.connect(str(self._path))
            client.sendall((command + "\n").encode("utf-8"))
            return True
        except OSError:
            return False
        finally:
            try:
                client.close()
            except OSError:
                pass

    def acquire(self, on_activate: Callable[[], None]) -> bool:
        """Try to become the primary instance.

        Returns True if acquired, or False if an existing instance was notified instead.
        """
        if self.try_notify_existing("SHOW"):
            return False

        # Clean up stale socket file left by a crashed process.
        if self._path.exists():
            try:
                self._path.unlink()
            except OSError:
                pass

        self._on_activate = on_activate
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(self._path))
        server.listen(4)
        server.settimeout(0.3)
        self._server = server
        self._stop.clear()

        self._thread = Thread(target=self._serve, daemon=True, name="boxflat-single-instance")
        self._thread.start()
        return True

    def _serve(self) -> None:
        server = self._server
        if server is None:
            return
        while not self._stop.is_set():
            try:
                conn, _ = server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.settimeout(0.5)
                data = conn.recv(64).decode("utf-8", errors="ignore").strip()
                if data == "SHOW" and self._on_activate is not None:
                    self._on_activate()
            except OSError:
                pass
            finally:
                try:
                    conn.close()
                except OSError:
                    pass

    def release(self) -> None:
        """Stop listening and remove the Unix socket file."""
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._path.exists():
            try:
                self._path.unlink()
            except OSError:
                pass
