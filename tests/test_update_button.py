"""Who may start an update from the window, and what is handed over to the version that it opens."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import threading
import unittest
from unittest import mock

from wingsdesk import former_name
from wingsdesk.desktop import install_app as ia, quit_flow, ui as desktop_ui, update_window as uw
from wingsdesk.desktop.main import HOSTING, Instance


class Button(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        (self.home / "data/.desktop").mkdir(parents=True)
        for target, value in ((mock.patch.object(uw.paths, "profile", return_value=self.home), None),
                              (mock.patch.object(uw.subprocess, "Popen"), "popen")):
            made = target.start()
            self.addCleanup(target.stop)
            if value:
                self.popen = made
        self.popen.return_value.poll.return_value = None
        self.url, self.text = "http://127.0.0.1:8300/", False
        self.ui = SimpleNamespace(server_url="http://127.0.0.1:8300/?desktop=1", data_dir=self.home / "data", updating=None,
                                  window=SimpleNamespace(get_current_url=lambda: self.url), unsaved=lambda: self.text, room_server=None)
        self.api = desktop_ui.DesktopApi(self.ui)

    def test_one_click_one_update(self):
        self.assertEqual(self.api.update_now(), "")
        self.assertEqual(self.api.update_now(), "running")
        self.popen.assert_called_once()
        self.assertEqual(self.popen.call_args.kwargs["cwd"], self.home)   # app/ itself is moved away
        self.popen.return_value.poll.return_value = 1    # it was cancelled there
        self.assertEqual(self.api.update_now(), "")

    def test_an_update_that_a_terminal_or_another_window_has_started(self):
        with former_name.only_server(self.home / "data", wait=0, name=ia.UPDATE_LOCK):
            self.assertEqual(self.api.update_now(), "running")
        self.popen.assert_not_called()

    def test_another_page_in_the_window_can_not(self):
        self.url = "https://example.org/"
        self.assertEqual(self.api.update_now(), "unavailable")
        self.assertIsNone(self.api.update_result())
        self.url, self.ui.room_server = "http://127.0.0.1:8300/", SimpleNamespace(guest=True)
        self.assertEqual(self.api.update_now(), "unavailable")
        self.popen.assert_not_called()

    def test_a_checkout_is_not_updated_this_way(self):
        with mock.patch.object(uw.paths, "profile", return_value=None):
            self.assertEqual(self.api.update_now(), "unavailable")
        self.popen.assert_not_called()

    def test_unsaved_text_comes_first(self):
        self.text = True
        self.assertEqual(self.api.update_now(), "unsaved")
        self.popen.assert_not_called()

    def test_the_server_offers_no_way_to_start_it(self):
        root = Path(__file__).resolve().parents[1]
        self.assertEqual([p for folder in ("server", "sharing") for p in (root / "wingsdesk" / folder).rglob("*.py")
                          if "update_window" in p.read_text("utf-8") or "update_flow" in p.read_text("utf-8")], [])

    def test_windows_uses_the_python_outside_the_app(self):
        with mock.patch.object(uw.os, "name", "nt"), mock.patch.object(uw.subprocess, "CREATE_NEW_CONSOLE", 16, create=True):
            self.assertEqual(self.api.update_now(), "")
        command = self.popen.call_args.args[0]
        self.assertEqual(command[0], uw.sys._base_executable)
        self.assertNotIn("--window", command)
        self.assertEqual(self.popen.call_args.kwargs["creationflags"], 16)

    def test_the_result_is_said_once(self):
        file = self.home / "data" / uw.RESULT
        self.assertIsNone(self.api.update_result())
        file.write_text(json.dumps({"ok": True, "text": "Updated"}))
        self.assertEqual(self.api.update_result(), {"ok": True, "text": "Updated"})
        self.assertIsNone(self.api.update_result())
        for damaged in ("{", "[]", "{}"):
            file.write_text(damaged)
            self.assertIsNone(self.api.update_result())


class Hosting(unittest.TestCase):
    """The owner has agreed to disconnect teammates in the question of the update."""

    def test_the_window_is_told(self):
        with tempfile.TemporaryDirectory() as tmp, Instance(Path(tmp)) as window:
            for agreed, wanted in ((HOSTING, (True,)), ("", ()), ("anything", ())):
                seen, came = [], threading.Event()
                window.stop.set()
                window.stop = threading.Event()
                window.listen(self.fail, lambda *a: (seen.append(a), came.set()))
                (Path(tmp) / "confirm-quit").write_text(agreed)
                (Path(tmp) / "show-window").touch()
                self.assertTrue(came.wait(5))
                self.assertEqual(seen, [wanted])

    def test_it_does_not_ask_again_about_teammates_but_about_text(self):
        flow = mock.Mock()
        flow.assess.return_value = ([], True)
        flow.stop_all.return_value = quit_flow.Result()
        asked = []
        ask = lambda dialog: asked.append(dialog) or quit_flow.CANCEL
        self.assertEqual(quit_flow.decide(flow, ask), quit_flow.CANCEL)
        self.assertEqual(quit_flow.decide(flow, ask, hosting_agreed=True), quit_flow.QUIT)
        self.assertEqual(quit_flow.decide(flow, ask, hosting_agreed=True, unsaved=True), quit_flow.CANCEL)
        self.assertEqual(len(asked), 2)


if __name__ == "__main__":
    unittest.main()
