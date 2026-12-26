# Copyright (c) 2026, Boxflat Qt/KDE contributors
# Based on Boxflat by Tomasz Pakuła (GPL-3.0-only)
"""Detection and safe cleanup for conflicting GTK Boxflat processes and autostart entries.

Running classic GTK Boxflat alongside Boxflat-Qt causes both applications to
open ``/dev/ttyACM*`` simultaneously (``exclusive=False``), stealing each other's
serial replies and triggering intermittent "Device disconnected" flickers.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Any, Iterable

import psutil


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


def find_conflicting_gtk_processes(
    current_pid: int | None = None,
    parent_pid: int | None = None,
    proc_iter: Iterable[Any] | None = None,
) -> list[ConflictingProcess]:
    """Return running classic GTK Boxflat processes excluding our own process tree."""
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

    # Build descendant set of current_pid so our own forked SerialHandler children are never flagged.
    excluded: set[int] = {cur_pid, par_pid}
    changed = True
    while changed:
        changed = False
        for pid, ppid, _cmdline in raw_procs:
            if ppid in excluded and pid not in excluded:
                excluded.add(pid)
                changed = True

    conflicts: list[ConflictingProcess] = []
    for pid, ppid, cmdline in raw_procs:
        if pid <= 1 or pid in excluded:
            continue
        if is_conflicting_gtk_cmdline(cmdline):
            conflicts.append(ConflictingProcess(pid=pid, ppid=ppid, cmdline=tuple(cmdline)))

    conflicts.sort(key=lambda p: p.pid)
    return conflicts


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
