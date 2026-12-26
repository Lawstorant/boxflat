import tempfile
import threading
import unittest
from pathlib import Path

from boxflat.description_handler import DescriptionHandler
from boxflat.settings_handler import SettingsHandler
from boxflat.subscription import BlockingValue, EventDispatcher, Observable


ROOT = Path(__file__).resolve().parents[1]


class _SampleDispatcher(EventDispatcher):
    def __init__(self):
        super().__init__()
        self._register_events("updated", "once-only")

    def emit(self, name: str, *values):
        return self._dispatch(name, *values)


class TestCoreSmoke(unittest.TestCase):
    def test_event_dispatcher_subscribe_and_unsubscribe(self):
        dispatcher = _SampleDispatcher()
        received = []
        sub = dispatcher.subscribe("updated", lambda val, tag: received.append((val, tag)), "qt")

        dispatcher.emit("updated", 42)
        dispatcher.unsubscribe("updated", sub)
        dispatcher.emit("updated", 99)

        self.assertEqual(received, [(42, "qt")])

    def test_event_dispatcher_subscribe_once_fires_single_time(self):
        dispatcher = _SampleDispatcher()
        received = []
        dispatcher.subscribe_once("once-only", lambda val: received.append(val))

        dispatcher.emit("once-only", "first")
        dispatcher.emit("once-only", "second")

        self.assertEqual(received, ["first"])

    def test_observable_dispatches_only_on_change(self):
        obs = Observable(10)
        history = []
        obs.subscribe(history.append)

        obs.value = 10
        obs.value = 25
        obs.value = 25
        obs.value = 30

        self.assertEqual(history, [25, 30])
        self.assertEqual(obs.value, 30)

    def test_blocking_value_receives_value_from_worker_thread(self):
        bv = BlockingValue()

        def worker():
            bv.set_value("moza-r9")

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        result = bv.get_value(timeout=1.0)
        thread.join(timeout=1.0)

        self.assertEqual(result, "moza-r9")

    def test_description_handler_loads_real_descriptions(self):
        handler = DescriptionHandler(str(ROOT / "data"))
        desc = handler.get_description("base-calibration")
        self.assertIsInstance(desc, dict)
        self.assertIn("description", desc)
        self.assertIsNone(handler.get_description("non-existent-command-xyz"))

    def test_settings_handler_roundtrip_in_temp_dir(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            settings = SettingsHandler(tmpdir)
            self.assertIsNone(settings.read_setting("window_state"))

            settings.write_setting({"width": 960, "height": 720, "maximized": False}, "window_state")
            self.assertEqual(
                settings.read_setting("window_state"),
                {"width": 960, "height": 720, "maximized": False},
            )
            self.assertTrue(settings.remove_setting("window_state"))
            self.assertFalse(settings.remove_setting("window_state"))
            self.assertIsNone(settings.read_setting("window_state"))


if __name__ == "__main__":
    unittest.main()
