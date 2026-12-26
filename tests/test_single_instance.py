import tempfile
import threading
import unittest
from pathlib import Path

from boxflat.ui_qt.branding import QT_APP_ID
from boxflat.ui_qt.single_instance import SingleInstanceGuard, default_socket_path


class TestSingleInstanceGuard(unittest.TestCase):
    def test_default_socket_path_uses_qt_app_id(self):
        sock = default_socket_path()
        self.assertIn(QT_APP_ID, sock.name)
        self.assertTrue(sock.name.endswith(".sock"))

    def test_second_instance_notifies_primary_and_fails_to_acquire(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sock = Path(tmpdir) / "boxflat.sock"
            activated = threading.Event()

            primary = SingleInstanceGuard(sock)
            secondary = SingleInstanceGuard(sock)
            try:
                self.assertTrue(primary.acquire(activated.set))
                self.assertTrue(sock.exists())

                self.assertFalse(secondary.acquire(lambda: None))
                self.assertTrue(activated.wait(timeout=2.0), "Primary instance was not notified")
            finally:
                secondary.release()
                primary.release()
                self.assertFalse(sock.exists())

    def test_stale_socket_file_is_recovered(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sock = Path(tmpdir) / "stale.sock"
            sock.write_text("stale", encoding="utf-8")

            guard = SingleInstanceGuard(sock)
            try:
                self.assertTrue(guard.acquire(lambda: None))
            finally:
                guard.release()
                self.assertFalse(sock.exists())

    def test_concurrent_launches_allow_only_one_primary(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            sock = Path(tmpdir) / "race.sock"
            barrier = threading.Barrier(4)
            results: list[bool] = []
            guards: list[SingleInstanceGuard] = []
            lock = threading.Lock()
            activated = threading.Event()

            def _worker():
                g = SingleInstanceGuard(sock)
                with lock:
                    guards.append(g)
                barrier.wait()
                ok = g.acquire(activated.set)
                with lock:
                    results.append(ok)

            threads = [threading.Thread(target=_worker) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)

            try:
                self.assertEqual(results.count(True), 1, f"Expected exactly 1 winner, got {results}")
                self.assertEqual(results.count(False), 3)
                self.assertTrue(activated.wait(timeout=2.0), "Primary should have received SHOW")
            finally:
                for g in guards:
                    g.release()

    def test_legacy_socket_prevents_duplicate_on_upgrade(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            legacy_sock = Path(tmpdir) / "old.sock"
            new_sock = Path(tmpdir) / "new.sock"
            activated = threading.Event()

            old_guard = SingleInstanceGuard(legacy_sock)
            new_guard = SingleInstanceGuard(new_sock, legacy_socket_paths=[legacy_sock])
            try:
                self.assertTrue(old_guard.acquire(activated.set))
                self.assertFalse(new_guard.acquire(lambda: None))
                self.assertTrue(activated.wait(timeout=2.0))
                self.assertFalse(new_sock.exists())
            finally:
                new_guard.release()
                old_guard.release()


if __name__ == "__main__":
    unittest.main()
