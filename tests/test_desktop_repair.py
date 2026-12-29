"""The repair window: clicked for real, in a room made of temporary folders."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_API", "pyside6")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
try:
    from qtpy import QtCore, QtWidgets as W
except ImportError:
    raise unittest.SkipTest("needs the desktop packages")
from wingsdesk import former_name, restore  # noqa: E402
from wingsdesk.desktop import main, repair  # noqa: E402
from wingsdesk.desktop.theme import MessageBox  # noqa: E402


class Server:
    """Stands in for the app's own server and holds the same lock."""

    def __init__(self, data):
        self.data, self.child, self.port, self.calls = data, None, 1, []
        self.start()

    def start(self):
        self.lock = former_name.only_server(self.data)
        assert self.lock.__enter__()
        self.child, _ = object(), self.calls.append("start")

    def close(self):
        if self.child:
            self.lock.__exit__(None, None, None)
            self.calls.append("close")
        self.child = None


class Repair(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = W.QApplication.instance() or W.QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "app"
        self.room = self.home / ".local/state/wingsdesk/room"
        for path, text in ((self.root / "config.toml", "[server]\n"), (self.root / "data/jobs.json", "[]"),
                           (self.root / "data/wingsdesk_log.jsonl", '{"id": 1, "text": "secret words"}\n'),
                           (self.room / ".codex/config.toml", "a = 1\n")):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        with patch.dict(os.environ):
            os.environ.pop("WINGSDESK_DATA_DIR", None)
            self.place = repair.place(None, self.root, self.home)

    def press(self, label, server=None, done=None, error=""):
        """Open the window, press a button, wait for the end. Returns (result, shown texts, what was told)."""
        told, shown = [], []

        def click():
            dialog = next(d for d in self.app.topLevelWidgets() if isinstance(d, W.QDialog) and d.isVisible())
            shown.extend(x.text() for x in dialog.findChildren(W.QLabel))
            button = next((b for b in dialog.findChildren(W.QPushButton) if b.text() == label), None)
            if button is None or not button.isEnabled():
                shown.append("NO BUTTON")
                dialog.reject()
                return
            button.click()
            if label == "Copy report":
                dialog.reject()
        QtCore.QTimer.singleShot(50, click)

        def warn(parent, title, text, *_):
            told.append("!" + text)
            parent.reject()
        with patch.object(MessageBox, "question", return_value=MessageBox.StandardButton.Yes), \
                patch.object(MessageBox, "information", side_effect=lambda p, t, text, *_: told.append(text)), \
                patch.object(MessageBox, "warning", side_effect=warn):
            return repair.show(None, self.place, error, server, done), shown, told

    def test_the_room_is_found_without_config(self):
        self.assertEqual((self.place.root, self.place.room), (self.root, self.room))
        extra = repair.place(self.home / "other/data", self.root, self.home)
        self.assertEqual((extra.root, extra.room), (None, None))

    def test_go_back_when_the_app_cannot_open(self):
        restore.save(self.place)
        (self.root / "config.toml").write_text("[broken")
        result, shown, told = self.press("Go back…", error="Could not start")
        self.assertTrue(result, (shown, told))
        self.assertIn("Could not start", shown)
        self.assertTrue(any("config.toml" in x for x in shown))
        self.assertEqual((self.root / "config.toml").read_text(), "[server]\n")
        self.assertIn("opens again", told[0])

    def test_missing_file_explains_startup_and_location(self):
        restore.save(self.place)
        (self.place.data / "rules.json").write_bytes(b"broken")
        _, _, told = self.press("Go back…")
        self.assertIn("No readable copy of data/rules.json was available.", told[0])
        self.assertIn("WingsDesk starts without it.", told[0])
        kept = restore.set_aside(self.place)[0] / "data/rules.json"
        self.assertIn(str(kept), told[0])
        self.assertEqual(kept.read_bytes(), b"broken")

    def test_missing_reminders_named_in_repair_result(self):
        from wingsdesk.server.expectations import ExpectationStore
        restore.save(self.place)
        root = self.place.data / "expectations.json"
        ledger = ExpectationStore(root).ledger("design", "room", 12)
        ledger._save()
        import json
        raw = json.loads(ledger._path.read_text())
        raw["points"] = ["private words"]
        ledger._path.write_text(json.dumps(raw))
        _, _, told = self.press("Go back…")
        self.assertIn("Task reminders for #design (job 12) could not be recovered", told[0])
        self.assertNotIn("private words", told[0])
        kept = restore.set_aside(self.place)[0] / "data/task-ledgers" / ledger._path.name
        self.assertIn(str(kept), told[0])
        self.assertEqual(json.loads(kept.read_text()), raw)

    def test_unidentifiable_task_record_does_not_guess_channel(self):
        for raw in ("{", '{"destination":["wrong","room",1]}'):
            name = "data/task-ledgers/broken.json"
            path = self.home / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(raw)
            result = repair.went_back(([], [name, "data/expectations.json"], self.home))
            self.assertIn("unidentified channel", result)
            self.assertIn("Several channels", result)
            self.assertNotIn("#wrong", result)
            self.assertIn(str(path), result)

    def test_no_restore_point_yet(self):
        result, shown, _ = self.press("Go back…")
        self.assertFalse(result)
        self.assertIn("NO BUTTON", shown)

    def test_start_fresh_and_bring_back_while_running(self):
        server, done = Server(self.place.data), []
        self.addCleanup(server.close)
        self.press("Start fresh…", server, lambda: done.append(1))
        self.assertFalse((self.place.data / "wingsdesk_log.jsonl").exists())
        self.assertEqual((server.calls, done), (["start", "close", "start"], [1]))
        self.press("Bring back…", server, lambda: done.append(1))
        self.assertIn("secret words", (self.place.data / "wingsdesk_log.jsonl").read_text())
        self.assertEqual(len(done), 2)

    def test_task_repair_stops_owned_server_and_restarts_cleanly(self):
        from wingsdesk.server.expectations import ExpectationStore
        root = self.place.data / "expectations.json"
        ledger = ExpectationStore(root).ledger("general", "room", 1)
        ledger._save()
        original = ledger._path.read_bytes()
        restore.save(self.place)
        ledger._path.write_bytes(b"broken")
        server = Server(self.place.data)
        self.addCleanup(server.close)
        self.press("Go back…", server)
        self.assertEqual(server.calls, ["start", "close", "start"])
        self.assertEqual(ledger._path.read_bytes(), original)
        self.assertFalse(ExpectationStore(root).has_unreadable_tasks())

    def test_another_server_is_never_disturbed(self):
        other = Server(self.place.data)
        self.addCleanup(other.close)
        _, _, told = self.press("Start fresh…")
        self.assertTrue(told[0].startswith("!Another WingsDesk server"), told)
        self.assertTrue((self.place.data / "wingsdesk_log.jsonl").exists())

    def test_the_server_starts_again_after_an_error(self):
        server = Server(self.place.data)
        self.addCleanup(server.close)
        with patch.object(restore, "start_fresh", side_effect=OSError("disk full")):
            _, _, told = self.press("Start fresh…", server)
        self.assertEqual((told, server.calls), (["!disk full"], ["start", "close", "start"]))

    def test_the_report_has_no_private_words(self):
        (self.place.data / ".desktop").mkdir()
        (self.place.data / ".desktop/lifecycle.log").write_text(f"started in {Path.home()}/x by {Path.home().name}\n")
        self.press("Copy report", error=f"Failed in {Path.home()}/app")
        text = self.app.clipboard().text()
        self.assertIn("Failed in ~/app", text)
        self.assertIn("started in ~/x", text)
        self.assertNotIn("secret words", text)
        self.assertNotIn(str(Path.home()), text)

    def test_only_a_start_that_stays_up_is_kept(self):
        server = type("S", (), {"port": 1, "data": self.place.data})()
        with patch.object(main, "is_chat", return_value=False):
            self.assertIsNone(repair.keep_good_start(server, threading.Event(), self.place, 0))
        with patch.object(main, "is_chat", return_value=True):
            closed = threading.Event()
            closed.set()
            self.assertIsNone(repair.keep_good_start(server, closed, self.place, 0))
            self.assertTrue(repair.keep_good_start(server, threading.Event(), self.place, 0))
        self.assertEqual(len(restore.points(self.place)), 1)


if __name__ == "__main__":
    unittest.main()
