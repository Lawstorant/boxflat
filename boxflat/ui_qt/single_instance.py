# Copyright (c) 2026, Serhii Malieiev (Boxflat-Qt)
"""Atomic single-instance Unix socket + flock guard for Boxflat-Qt.

Uses an exclusive non-blocking ``fcntl.flock`` lock alongside the Unix domain
socket so even simultaneous double-clicks on a ``.desktop`` launcher can never
race past the guard and spawn two tray icons or compete for ``/dev/ttyACM*``.
"""

from __future__ import annotations

import fcntl
import os
import socket
import tempfile
import time
from pathlib import Path
from threading import Event, Thread
from typing import Callable, Iterable

from boxflat.ui_qt.branding import QT_APP_ID


LEGACY_SOCKET_APP_IDS = ("io.github.lawstorant.boxflat",)


def default_socket_path(app_id: str = QT_APP_ID) -> Path:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(runtime_dir) if runtime_dir and os.path.isdir(runtime_dir) else Path(tempfile.gettempdir())
    safe_id = app_id.replace("/", "_")
    return base / f"{safe_id}-{os.getuid()}.sock"


def _send_socket_command(path: Path, command: str = "SHOW") -> bool:
    if not path.exists():
        return False
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(0.5)
    try:
        client.connect(str(path))
        client.sendall((command + "\n").encode("utf-8"))
        return True
    except OSError:
        return False
    finally:
        try:
            client.close()
        except OSError:
            pass


class SingleInstanceGuard:
    """Ensures only one Boxflat-Qt instance runs per user session."""

    def __init__(
        self,
        socket_path: str | os.PathLike[str] | None = None,
        legacy_socket_paths: Iterable[str | os.PathLike[str]] | None = None,
    ) -> None:
        self._path = Path(socket_path) if socket_path is not None else default_socket_path()
        self._lock_path = Path(f"{self._path}.lock")
        if legacy_socket_paths is not None:
            self._legacy_paths = [Path(p) for p in legacy_socket_paths if Path(p) != self._path]
        elif socket_path is None:
            self._legacy_paths = [
                default_socket_path(app_id)
                for app_id in LEGACY_SOCKET_APP_IDS
                if default_socket_path(app_id) != self._path
            ]
        else:
            self._legacy_paths = []

        self._lock_fd: int | None = None
        self._server: socket.socket | None = None
        self._stop = Event()
        self._thread: Thread | None = None
        self._on_activate: Callable[[], None] | None = None

    @property
    def socket_path(self) -> Path:
        return self._path

    def try_notify_existing(self, command: str = "SHOW") -> bool:
        """If another instance is listening, send *command* and return True."""
        if _send_socket_command(self._path, command):
            return True
        for legacy in self._legacy_paths:
            if _send_socket_command(legacy, command):
                return True
        return False

    def _try_acquire_lock(self) -> bool:
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(str(self._lock_path), flags, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._lock_fd = fd
        try:
            os.ftruncate(fd, 0)
            os.write(fd, f"{os.getpid()}\n".encode("ascii"))
        except OSError:
            pass
        return True

    def _release_lock(self) -> None:
        fd = self._lock_fd
        self._lock_fd = None
        if fd is not None:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd)
            except OSError:
                pass
        if self._lock_path.exists():
            try:
                self._lock_path.unlink()
            except OSError:
                pass

    def acquire(self, on_activate: Callable[[], None]) -> bool:
        """Try to become the primary instance atomically.

        Returns True if acquired, or False if an existing instance is running
        (and was notified to raise its window).
        """
        # If an older Boxflat-Qt instance is listening on a legacy socket, focus it.
        for legacy in self._legacy_paths:
            if _send_socket_command(legacy, "SHOW"):
                return False

        if not self._try_acquire_lock():
            # Primary holds the lock; wait briefly if it is still binding its socket.
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                if self.try_notify_existing("SHOW"):
                    return False
                time.sleep(0.05)
            return False

        # We atomically own the lock: remove any stale socket left by a crashed process.
        if self._path.exists():
            try:
                self._path.unlink()
            except OSError:
                pass

        try:
            self._on_activate = on_activate
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(self._path))
            try:
                os.chmod(self._path, 0o600)
            except OSError:
                pass
            server.listen(4)
            server.settimeout(0.3)
            self._server = server
            self._stop.clear()

            self._thread = Thread(target=self._serve, daemon=True, name="boxflat-single-instance")
            self._thread.start()
            return True
        except Exception:
            self._release_lock()
            raise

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
        """Stop listening, remove the Unix socket file, and release the file lock."""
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
        self._release_lock()
