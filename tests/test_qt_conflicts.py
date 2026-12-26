"""Headless tests for GTK/Qt Boxflat process and autostart conflict detection & cleanup."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["BOXFLAT_UI"] = "qt"

from boxflat.ui_qt.app import MyApp
from boxflat.ui_qt.conflicts import (
    cleanup_conflicting_autostart_files,
    find_conflicting_autostart_files,
    find_conflicting_gtk_processes,
    find_conflicting_qt_processes,
    is_conflicting_gtk_cmdline,
    is_conflicting_qt_cmdline,
    resolve_gtk_launch_conflict,
    terminate_conflicting_processes,
)
from boxflat.ui_qt.single_instance import SingleInstanceGuard


ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = str(ROOT / "data")


class TestBoxflatConflicts(unittest.TestCase):
    def test_cmdline_classifier_matches_only_classic_gtk_boxflat(self) -> None:
        # True positives (real GTK Boxflat invocations)
        self.assertTrue(is_conflicting_gtk_cmdline(["sh", "/usr/bin/boxflat"]))
        self.assertTrue(is_conflicting_gtk_cmdline(["/usr/bin/boxflat"]))
        self.assertTrue(is_conflicting_gtk_cmdline(["python3", "/usr/share/boxflat/entrypoint.py"]))
        self.assertTrue(is_conflicting_gtk_cmdline(["python3", "/usr/share/boxflat/entrypoint.py", "--autostart"]))
        self.assertTrue(is_conflicting_gtk_cmdline(["python3", "/usr/share/boxflat/entrypoint.py", "--ui", "gtk"]))
        self.assertTrue(is_conflicting_gtk_cmdline(["python3", "entrypoint.py", "--local"]))
        self.assertTrue(is_conflicting_gtk_cmdline(["flatpak", "run", "io.github.lawstorant.boxflat"]))

        # True negatives (Boxflat-Qt & unrelated tools)
        self.assertFalse(is_conflicting_gtk_cmdline(["sh", "/usr/bin/boxflat-qt"]))
        self.assertFalse(is_conflicting_gtk_cmdline(["/usr/bin/boxflat-qt"]))
        self.assertFalse(is_conflicting_gtk_cmdline(["python3", "/usr/share/boxflat/entrypoint.py", "--ui", "qt"]))
        self.assertFalse(is_conflicting_gtk_cmdline(["python3", "entrypoint.py", "--local", "--ui=qt"]))
        self.assertFalse(is_conflicting_gtk_cmdline(["pgrep", "-af", "boxflat"]))
        self.assertFalse(is_conflicting_gtk_cmdline(["bash", "-c", "ls ~/.config/autostart | grep boxflat"]))
        self.assertFalse(is_conflicting_gtk_cmdline(["python3", "tools/check_project.py"]))
        self.assertFalse(is_conflicting_gtk_cmdline(["python3", "-m", "unittest", "discover"]))
        self.assertFalse(is_conflicting_gtk_cmdline([]))

    def test_find_conflicting_gtk_processes_excludes_self_parent_and_children(self) -> None:
        fake_procs = [
            {"pid": 11014, "ppid": 1000, "cmdline": ["sh", "/usr/bin/boxflat"]},
            {"pid": 11018, "ppid": 11014, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py"]},
            {"pid": 11188, "ppid": 11018, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py"]},
            # Our own shell wrapper, main process, and forked SerialHandler child
            {"pid": 12980, "ppid": 1000, "cmdline": ["sh", "/usr/bin/boxflat-qt"]},
            {"pid": 12983, "ppid": 12980, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py", "--ui", "qt"]},
            {"pid": 13021, "ppid": 12983, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py", "--ui", "qt"]},
            # Even if a child lacked --ui qt in cmdline, descendant exclusion protects it
            {"pid": 13022, "ppid": 12983, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py"]},
        ]

        found = find_conflicting_gtk_processes(
            current_pid=12983,
            parent_pid=12980,
            proc_iter=fake_procs,
        )
        self.assertEqual([p.pid for p in found], [11014, 11018, 11188])

    def test_terminate_conflicting_processes_stops_dummy_subprocess_and_protects_self(self) -> None:
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            stopped, failed = terminate_conflicting_processes(
                [1, os.getpid(), os.getppid(), proc.pid],
                timeout=2.0,
            )
            self.assertIn(proc.pid, stopped)
            self.assertNotIn(os.getpid(), stopped)
            self.assertEqual(failed, [])
            self.assertIsNotNone(proc.poll())
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)

    def test_find_and_cleanup_conflicting_autostart_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            autostart = Path(tmpdir)
            (autostart / "boxflat.desktop").write_text(
                "[Desktop Entry]\nExec=boxflat --autostart\n", encoding="utf-8"
            )
            (autostart / "io.github.lawstorant.boxflat.desktop").write_text(
                "[Desktop Entry]\nExec=boxflat\n", encoding="utf-8"
            )
            (autostart / "custom-gtk-boxflat.desktop").write_text(
                "[Desktop Entry]\nExec=/usr/bin/boxflat --autostart\n", encoding="utf-8"
            )
            (autostart / "boxflat-qt.desktop").write_text(
                "[Desktop Entry]\nExec=boxflat-qt --autostart\n", encoding="utf-8"
            )
            (autostart / "unrelated.desktop").write_text(
                "[Desktop Entry]\nExec=firefox\n", encoding="utf-8"
            )

            found_qt = find_conflicting_autostart_files(is_qt=True, autostart_dir=autostart)
            self.assertEqual(
                [p.name for p in found_qt],
                ["boxflat.desktop", "custom-gtk-boxflat.desktop", "io.github.lawstorant.boxflat.desktop"],
            )

            removed = cleanup_conflicting_autostart_files(is_qt=True, autostart_dir=autostart)
            self.assertEqual(len(removed), 3)
            self.assertTrue((autostart / "boxflat-qt.desktop").is_file())
            self.assertTrue((autostart / "unrelated.desktop").is_file())
            self.assertEqual(find_conflicting_autostart_files(is_qt=True, autostart_dir=autostart), [])

    def test_app_check_conflicts_non_interactive_notifies_and_reports(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            autostart = Path(tmpdir) / "autostart"
            autostart.mkdir()
            (autostart / "boxflat.desktop").write_text(
                "[Desktop Entry]\nExec=boxflat --autostart\n", encoding="utf-8"
            )
            (autostart / "io.github.lawstorant.boxflat.desktop").write_text(
                "[Desktop Entry]\nExec=boxflat\n", encoding="utf-8"
            )

            app = MyApp(
                DATA_PATH,
                str(Path(tmpdir) / "cfg"),
                dry_run=True,
                custom=False,
                autostart=False,
                demo=False,
                enable_tray=False,
            )
            try:
                sent_notifications: list[tuple[str, str]] = []
                app.send_notification = lambda tag, n: sent_notifications.append((tag, n.title))  # type: ignore[method-assign]

                fake_procs = [
                    {"pid": 44444, "ppid": 1, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py"]},
                ]
                result = app.check_conflicts(
                    interactive=False,
                    autostart_dir=str(autostart),
                    proc_iter=fake_procs,
                )
                self.assertEqual([p.pid for p in result["processes"]], [44444])
                self.assertEqual(
                    [p.name for p in result["autostart_files"]],
                    ["boxflat.desktop", "io.github.lawstorant.boxflat.desktop"],
                )
                self.assertEqual(len(sent_notifications), 1)
                self.assertEqual(sent_notifications[0][0], "conflict")
            finally:
                app._shutdown()

    def test_qt_cmdline_classifier_and_reverse_gtk_conflict_guard(self) -> None:
        self.assertTrue(is_conflicting_qt_cmdline(["sh", "/usr/bin/boxflat-qt"]))
        self.assertTrue(is_conflicting_qt_cmdline(["/usr/bin/boxflat-qt"]))
        self.assertTrue(is_conflicting_qt_cmdline(["python3", "/usr/share/boxflat/entrypoint.py", "--ui", "qt"]))
        self.assertTrue(is_conflicting_qt_cmdline(["python3", "entrypoint.py", "--local", "--ui=qt"]))
        self.assertFalse(is_conflicting_qt_cmdline(["python3", "/usr/share/boxflat/entrypoint.py"]))
        self.assertFalse(is_conflicting_qt_cmdline(["pgrep", "-af", "boxflat-qt"]))

        fake_procs = [
            {"pid": 21000, "ppid": 1, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py", "--ui", "qt"]},
            {"pid": 21005, "ppid": 21000, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py", "--ui", "qt"]},
            {"pid": 22000, "ppid": 1, "cmdline": ["python3", "/usr/share/boxflat/entrypoint.py"]},
        ]
        found_qt = find_conflicting_qt_processes(current_pid=22000, parent_pid=1, proc_iter=fake_procs)
        self.assertEqual([p.pid for p in found_qt], [21000, 21005])

        # 1. No Qt running -> GTK proceeds
        self.assertTrue(resolve_gtk_launch_conflict(proc_iter=[]))

        # 2. Autostart GTK while Qt runs -> aborts cleanly without prompting
        self.assertFalse(resolve_gtk_launch_conflict(autostart=True, interactive=True, proc_iter=fake_procs))

        # 3. Interactive "switch" -> notifies running Qt socket and aborts GTK launch
        import threading
        with tempfile.TemporaryDirectory() as tmpdir:
            sock = Path(tmpdir) / "qt.sock"
            shown = threading.Event()
            guard = SingleInstanceGuard(sock)
            try:
                self.assertTrue(guard.acquire(shown.set))
                proceed = resolve_gtk_launch_conflict(
                    interactive=True,
                    proc_iter=fake_procs,
                    socket_path=sock,
                    prompt_fn=lambda _procs: "switch",
                )
                self.assertFalse(proceed)
                self.assertTrue(shown.wait(timeout=2.0), "Running Boxflat-Qt should have received SHOW")
            finally:
                guard.release()

        # 4. Interactive "stop_and_run" -> stops Qt PIDs and allows GTK to launch
        terminated: list[int] = []
        proceed = resolve_gtk_launch_conflict(
            interactive=True,
            proc_iter=fake_procs,
            prompt_fn=lambda _procs: "stop_and_run",
            terminator_fn=lambda pids: (terminated.extend(pids) or list(pids), []),
        )
        self.assertTrue(proceed)
        self.assertEqual(terminated, [21000, 21005])

        # 5. Interactive "cancel" -> neither stops Qt nor launches GTK
        self.assertFalse(
            resolve_gtk_launch_conflict(
                interactive=True,
                proc_iter=fake_procs,
                prompt_fn=lambda _procs: "cancel",
            )
        )

    def test_reverse_guard_detects_qt_via_socket_lock_even_without_ui_qt_flag(self) -> None:
        import time

        with tempfile.TemporaryDirectory() as tmpdir:
            sock = Path(tmpdir) / "qt.sock"
            # 1. Stale unlocked .lock with a live unrelated PID must be ignored (no false positive)
            unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            try:
                sock.write_text("", encoding="utf-8")
                Path(f"{sock}.lock").write_text(f"{unrelated.pid}\n", encoding="ascii")
                self.assertTrue(
                    resolve_gtk_launch_conflict(
                        interactive=True,
                        proc_iter=[],
                        socket_path=sock,
                        prompt_fn=lambda _p: "cancel",
                    )
                )
            finally:
                unrelated.kill()
                unrelated.wait(timeout=2)

            # 2. Live process actively holding SingleInstanceGuard flock IS detected
            holder_code = (
                "import sys, time; "
                "from boxflat.ui_qt.single_instance import SingleInstanceGuard; "
                "g = SingleInstanceGuard(sys.argv[1]); "
                "assert g.acquire(lambda: None); "
                "print('READY', flush=True); "
                "time.sleep(30)"
            )
            holder = subprocess.Popen(
                [sys.executable, "-c", holder_code, str(sock)],
                stdout=subprocess.PIPE,
                text=True,
            )
            try:
                assert holder.stdout is not None
                line = holder.stdout.readline().strip()
                self.assertEqual(line, "READY")

                found_pids: list[int] = []
                proceed = resolve_gtk_launch_conflict(
                    interactive=True,
                    proc_iter=[],
                    socket_path=sock,
                    prompt_fn=lambda procs: (found_pids.extend(p.pid for p in procs) or "cancel"),
                )
                self.assertFalse(proceed)
                self.assertEqual(found_pids, [holder.pid])
            finally:
                if holder.stdout is not None:
                    holder.stdout.close()
                holder.kill()
                holder.wait(timeout=2)

    def test_conflicts_module_imports_without_pyqt6(self) -> None:
        code = (
            "import sys; sys.modules['PyQt6'] = None; "
            "from boxflat.ui_qt.conflicts import resolve_gtk_launch_conflict; "
            "print('NO_PYQT_OK')"
        )
        res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("NO_PYQT_OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
