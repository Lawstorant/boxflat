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


if __name__ == "__main__":
    unittest.main()
