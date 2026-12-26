# Copyright (c) 2026, Boxflat Qt/KDE contributors
# Based on Boxflat by Tomasz Pakuła (GPL-3.0-only)
"""Detection and safe cleanup for conflicting GTK Boxflat processes and autostart entries.

Running classic GTK Boxflat alongside Boxflat-Qt causes both applications to
open ``/dev/ttyACM*`` simultaneously (``exclusive=False``), stealing each other's
serial replies and triggering intermittent "Device disconnected" flickers.
"""

from __future__ import annotations

from dataclasses import dataclass
import fcntl
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Callable, Iterable

import psutil

from boxflat.ui_qt.branding import APP_NAME, QT_APP_ID
from boxflat.ui_qt.single_instance import LEGACY_SOCKET_APP_IDS, _send_socket_command, default_socket_path


GTK_AUTOSTART_FILENAMES = (
    "boxflat.desktop",
    "io.github.lawstorant.boxflat.desktop",
)

QT_AUTOSTART_FILENAMES = (
    "boxflat-qt.desktop",
    "io.github.sexol123.boxflat-qt.desktop",
)

_SHELL_EXECUTABLES = {"sh", "bash", "dash", "zsh", "fish"}
_BOXFLAT_FLAGS = {"--local", "--autostart", "--flatpak", "--dry-run", "--custom", "--ui", "--data-path"}


@dataclass(frozen=True)
class ConflictingProcess:
    """Summary of a running conflicting GTK Boxflat process."""

    pid: int
    ppid: int
    cmdline: tuple[str, ...]

    @property
    def command_display(self) -> str:
        return " ".join(self.cmdline)


def _is_qt_invocation(lower_args: list[str]) -> bool:
    """Return True if *lower_args* clearly launches Boxflat-Qt rather than GTK Boxflat."""
    for idx, token in enumerate(lower_args):
        base = os.path.basename(token)
        if base in ("boxflat-qt", "boxflat-qt.sh"):
            return True
        if token == "--ui=qt":
            return True
        if token == "--ui" and idx + 1 < len(lower_args) and lower_args[idx + 1] == "qt":
            return True
    return False


def is_conflicting_gtk_cmdline(cmdline: Iterable[str] | None) -> bool:
    """Return True when *cmdline* represents a classic GTK Boxflat process."""
    if not cmdline:
        return False
    args = [str(part) for part in cmdline if part]
    if not args:
        return False

    lower_args = [part.lower() for part in args]
    if _is_qt_invocation(lower_args):
        return False

    exe = os.path.basename(lower_args[0])

    # Direct wrapper binary: /usr/bin/boxflat, /app/bin/boxflat, boxflat
    if exe in ("boxflat", "boxflat.sh"):
        return True

    # Shell executing wrapper script: sh /usr/bin/boxflat
    if exe in _SHELL_EXECUTABLES and len(lower_args) >= 2:
        script_arg = lower_args[1]
        if not script_arg.startswith("-") and os.path.basename(script_arg) in ("boxflat", "boxflat.sh"):
            return True

    # Python running Boxflat entrypoint.py (system, Flatpak, or local repo)
    if exe.startswith("python"):
        for token in lower_args[1:]:
            if token.startswith("-"):
                continue
            if os.path.basename(token) == "entrypoint.py":
                if "boxflat" in token:
                    return True
                if any(flag in _BOXFLAT_FLAGS for flag in lower_args[1:]):
                    return True
            break

    # Flatpak launcher: flatpak run io.github.lawstorant.boxflat
    if exe == "flatpak" and "run" in lower_args and "io.github.lawstorant.boxflat" in lower_args:
        return True

    return False


def is_conflicting_qt_cmdline(cmdline: Iterable[str] | None) -> bool:
    """Return True when *cmdline* represents a running Boxflat-Qt process."""
    if not cmdline:
        return False
    args = [str(part) for part in cmdline if part]
    if not args:
        return False

    lower_args = [part.lower() for part in args]
    if not _is_qt_invocation(lower_args):
        return False

    exe = os.path.basename(lower_args[0])
    if exe in ("boxflat-qt", "boxflat-qt.sh"):
        return True
    if exe in _SHELL_EXECUTABLES and len(lower_args) >= 2:
        script_arg = lower_args[1]
        if not script_arg.startswith("-") and os.path.basename(script_arg) in ("boxflat-qt", "boxflat-qt.sh"):
            return True
    if exe.startswith("python"):
        for token in lower_args[1:]:
            if token.startswith("-"):
                continue
            if os.path.basename(token) == "entrypoint.py":
                return True
            break
    return False


def _find_matching_processes(
    matcher: Callable[[Iterable[str] | None], bool],
    current_pid: int | None = None,
    parent_pid: int | None = None,
    proc_iter: Iterable[Any] | None = None,
) -> list[ConflictingProcess]:
    cur_pid = os.getpid() if current_pid is None else int(current_pid)
    par_pid = os.getppid() if parent_pid is None else int(parent_pid)

    raw_procs: list[tuple[int, int, list[str]]] = []
    if proc_iter is None:
        source = psutil.process_iter(["pid", "ppid", "cmdline"])
        for proc in source:
            try:
                info = proc.info
                pid = int(info.get("pid") or 0)
                ppid = int(info.get("ppid") or 0)
                cmdline = list(info.get("cmdline") or [])
                raw_procs.append((pid, ppid, cmdline))
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                continue
    else:
        for entry in proc_iter:
            if isinstance(entry, dict):
                pid = int(entry.get("pid") or 0)
                ppid = int(entry.get("ppid") or 0)
                cmdline = list(entry.get("cmdline") or [])
            else:
                pid = int(getattr(entry, "pid", 0) or 0)
                ppid = int(getattr(entry, "ppid", 0) or 0)
                cmdline = list(getattr(entry, "cmdline", []) or [])
            raw_procs.append((pid, ppid, cmdline))

    # Expand ONLY descendants of current_pid (our own forked SerialHandler children),
    # never siblings launched by the same parent (e.g. systemd --user or PID 1).
    descendants: set[int] = {cur_pid}
    changed = True
    while changed:
        changed = False
        for pid, ppid, _cmdline in raw_procs:
            if ppid in descendants and pid not in descendants:
                descendants.add(pid)
                changed = True

    excluded: set[int] = descendants | {par_pid}

    conflicts: list[ConflictingProcess] = []
    for pid, ppid, cmdline in raw_procs:
        if pid <= 1 or pid in excluded:
            continue
        if matcher(cmdline):
            conflicts.append(ConflictingProcess(pid=pid, ppid=ppid, cmdline=tuple(cmdline)))

    conflicts.sort(key=lambda p: p.pid)
    return conflicts


def find_conflicting_gtk_processes(
    current_pid: int | None = None,
    parent_pid: int | None = None,
    proc_iter: Iterable[Any] | None = None,
) -> list[ConflictingProcess]:
    """Return running classic GTK Boxflat processes excluding our own process tree."""
    return _find_matching_processes(
        is_conflicting_gtk_cmdline,
        current_pid=current_pid,
        parent_pid=parent_pid,
        proc_iter=proc_iter,
    )


def find_conflicting_qt_processes(
    current_pid: int | None = None,
    parent_pid: int | None = None,
    proc_iter: Iterable[Any] | None = None,
) -> list[ConflictingProcess]:
    """Return running Boxflat-Qt processes excluding our own process tree."""
    return _find_matching_processes(
        is_conflicting_qt_cmdline,
        current_pid=current_pid,
        parent_pid=parent_pid,
        proc_iter=proc_iter,
    )


def notify_running_qt_instance(socket_path: str | os.PathLike[str] | None = None) -> bool:
    """Send SHOW to a running Boxflat-Qt instance's Unix socket (pure stdlib, no PyQt6)."""
    candidates = [Path(socket_path)] if socket_path is not None else [
        default_socket_path(QT_APP_ID),
        *(default_socket_path(app_id) for app_id in LEGACY_SOCKET_APP_IDS),
    ]
    for path in candidates:
        if _send_socket_command(path, "SHOW"):
            return True
    return False


def _prompt_gtk_conflict_choice(procs: list[ConflictingProcess]) -> str:
    """Prompt the user via native kdialog/zenity when GTK Boxflat launches over Boxflat-Qt.

    Returns one of: ``'switch'``, ``'stop_and_run'``, or ``'cancel'``.
    """
    pids = ", ".join(str(p.pid) for p in procs)
    message = (
        f"{APP_NAME} is already running"
        + (f" (PID {pids})" if pids else "")
        + ".\n\nRunning classic GTK Boxflat and Boxflat-Qt at the same time "
        "causes Moza USB serial conflicts and random disconnects.\n\n"
        "What would you like to do?"
    )

    if shutil.which("kdialog"):
        proc = subprocess.run(
            [
                "kdialog",
                "--title",
                "Boxflat — Conflicting instance running",
                "--yes-label",
                f"Switch to {APP_NAME}",
                "--no-label",
                f"Stop {APP_NAME} and Run GTK",
                "--cancel-label",
                "Cancel",
                "--warningyesnocancel",
                message,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if proc.returncode == 0:
            return "switch"
        if proc.returncode == 1:
            return "stop_and_run"
        return "cancel"

    if shutil.which("zenity"):
        proc = subprocess.run(
            [
                "zenity",
                "--question",
                "--title=Boxflat — Conflicting instance running",
                f"--text={message}",
                f"--ok-label=Stop {APP_NAME} and Run GTK",
                f"--cancel-label=Switch to {APP_NAME}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return "stop_and_run" if proc.returncode == 0 else "switch"

    return "switch"


def _is_lock_actively_held(lock_path: Path) -> bool:
    """Return True only if another live process currently holds an flock on *lock_path*."""
    if not lock_path.is_file():
        return False
    try:
        fd = os.open(str(lock_path), os.O_RDWR)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    else:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _find_qt_process_from_socket_lock(
    socket_path: str | os.PathLike[str] | None = None,
    current_pid: int | None = None,
    parent_pid: int | None = None,
) -> list[ConflictingProcess]:
    """Fallback: identify a running Boxflat-Qt instance via its Unix socket + active flock PID.

    Catches instances launched with ``BOXFLAT_UI=qt`` or ``--ui auto`` whose
    cmdline does not explicitly contain ``--ui qt``, while ignoring stale lock
    files left behind by crashed processes even if the OS reused the PID.
    """
    cur_pid = os.getpid() if current_pid is None else int(current_pid)
    par_pid = os.getppid() if parent_pid is None else int(parent_pid)
    candidates = [Path(socket_path)] if socket_path is not None else [
        default_socket_path(QT_APP_ID),
        *(default_socket_path(app_id) for app_id in LEGACY_SOCKET_APP_IDS),
    ]
    found: list[ConflictingProcess] = []
    for sock_path in candidates:
        if not sock_path.exists():
            continue
        lock_path = Path(f"{sock_path}.lock")
        if not _is_lock_actively_held(lock_path):
            continue
        pid = 0
        try:
            pid = int(lock_path.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            pid = 0
        if pid <= 1 or pid in (cur_pid, par_pid):
            continue
        try:
            proc = psutil.Process(pid)
            if not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE:
                continue
            found.append(
                ConflictingProcess(
                    pid=pid,
                    ppid=proc.ppid(),
                    cmdline=tuple(proc.cmdline() or ("boxflat-qt",)),
                )
            )
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return found


def resolve_gtk_launch_conflict(
    autostart: bool = False,
    interactive: bool = True,
    proc_iter: Iterable[Any] | None = None,
    socket_path: str | os.PathLike[str] | None = None,
    prompt_fn: Callable[[list[ConflictingProcess]], str] | None = None,
    terminator_fn: Callable[[Iterable[int]], tuple[list[int], list[int]]] | None = None,
) -> bool:
    """Guard classic GTK Boxflat startup when Boxflat-Qt is already running.

    Returns ``True`` if GTK Boxflat should continue starting, or ``False`` if
    GTK startup should exit cleanly without touching ``/dev/ttyACM*``.
    """
    procs = find_conflicting_qt_processes(proc_iter=proc_iter)
    if not procs and (proc_iter is None or socket_path is not None):
        procs = _find_qt_process_from_socket_lock(socket_path=socket_path)
    if not procs:
        return True

    if autostart or not interactive:
        print(
            f"{APP_NAME} is already running; skipping duplicate GTK Boxflat launch "
            "to prevent /dev/ttyACM* serial port conflicts.",
            file=sys.stderr,
        )
        if not autostart:
            notify_running_qt_instance(socket_path=socket_path)
        return False

    chooser = prompt_fn or _prompt_gtk_conflict_choice
    choice = chooser(procs)
    if choice == "stop_and_run":
        stopper = terminator_fn or terminate_conflicting_processes
        stopper([p.pid for p in procs])
        return True
    if choice == "switch":
        notify_running_qt_instance(socket_path=socket_path)
        return False
    return False


def terminate_conflicting_processes(
    pids: Iterable[int],
    timeout: float = 2.0,
    current_pid: int | None = None,
    parent_pid: int | None = None,
) -> tuple[list[int], list[int]]:
    """Gracefully stop conflicting GTK Boxflat PIDs (SIGTERM, then SIGKILL if needed).

    Returns ``(stopped_pids, failed_pids)``. Never signals ``current_pid``,
    ``parent_pid``, or PID <= 1.
    """
    cur_pid = os.getpid() if current_pid is None else int(current_pid)
    par_pid = os.getppid() if parent_pid is None else int(parent_pid)
    protected = {cur_pid, par_pid}

    targets: list[psutil.Process] = []
    stopped: list[int] = []
    failed: list[int] = []

    for raw_pid in sorted({int(p) for p in pids}):
        if raw_pid <= 1 or raw_pid in protected:
            continue
        try:
            proc = psutil.Process(raw_pid)
            proc.terminate()
            targets.append(proc)
        except psutil.NoSuchProcess:
            stopped.append(raw_pid)
        except psutil.AccessDenied:
            failed.append(raw_pid)

    if not targets:
        return stopped, failed

    gone, alive = psutil.wait_procs(targets, timeout=max(0.1, float(timeout)))
    stopped.extend(proc.pid for proc in gone)

    still_alive: list[psutil.Process] = []
    for proc in alive:
        try:
            proc.kill()
            still_alive.append(proc)
        except psutil.NoSuchProcess:
            stopped.append(proc.pid)
        except psutil.AccessDenied:
            failed.append(proc.pid)

    if still_alive:
        gone2, alive2 = psutil.wait_procs(still_alive, timeout=0.5)
        stopped.extend(proc.pid for proc in gone2)
        failed.extend(proc.pid for proc in alive2)

    return sorted(set(stopped)), sorted(set(failed))


def _desktop_exec_conflicts(desktop_file: Path, is_qt: bool) -> bool:
    """Inspect a .desktop file's Exec= line to detect conflicting Boxflat launchers."""
    try:
        text = desktop_file.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("Exec="):
            continue
        exec_cmd = stripped.split("=", 1)[1].strip()
        if not exec_cmd:
            return False
        tokens = exec_cmd.split()
        if is_qt:
            return is_conflicting_gtk_cmdline(tokens)
        return _is_qt_invocation([t.lower() for t in tokens])
    return False


def find_conflicting_autostart_files(
    is_qt: bool = True,
    autostart_dir: str | Path | None = None,
) -> list[Path]:
    """Return XDG autostart .desktop files that would launch the other Boxflat UI."""
    base_dir = Path(autostart_dir) if autostart_dir is not None else Path(os.path.expanduser("~/.config/autostart"))
    if not base_dir.is_dir():
        return []

    known_conflicting = set(GTK_AUTOSTART_FILENAMES if is_qt else QT_AUTOSTART_FILENAMES)
    own_names = set(QT_AUTOSTART_FILENAMES if is_qt else GTK_AUTOSTART_FILENAMES)

    found: list[Path] = []
    for entry in sorted(base_dir.iterdir()):
        if not entry.is_file() or entry.suffix != ".desktop":
            continue
        if entry.name in own_names:
            continue
        if entry.name in known_conflicting or _desktop_exec_conflicts(entry, is_qt=is_qt):
            found.append(entry)
    return found


def cleanup_conflicting_autostart_files(
    is_qt: bool = True,
    autostart_dir: str | Path | None = None,
) -> list[Path]:
    """Delete conflicting XDG autostart .desktop files and return the removed paths."""
    removed: list[Path] = []
    for path in find_conflicting_autostart_files(is_qt=is_qt, autostart_dir=autostart_dir):
        try:
            path.unlink()
            removed.append(path)
        except OSError:
            pass
    return removed
