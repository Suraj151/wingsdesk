"""Launcher tests. No production room, network or graphical session required."""
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from wingsdesk.desktop import main as d
from wingsdesk.desktop import installer as install


class LauncherTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = d.Server({"server": {"data_dir": str(self.root)}})
        self.addCleanup(self.server.close)

    def test_limits(self):
        for bad in [{"server": {"host": "0.0.0.0"}}, {"server": {"host": "example.com"}},
                    {"server": {"port": 8200}}, {"mcp": {"http_port": 0}},
                    {"mcp": {"sse_port": 99999}}, {"server": {"port": True}}]:
            with self.subTest(bad=bad), self.assertRaises(d.StartupError):
                d.Server(bad)

    def test_second_launch_before_ready_wakes_first_then_releases(self):
        event = threading.Event()
        with d.Instance(self.root) as first:
            self.assertIsNone(d.take_over(self.root))
            first.listen(event.set)
            self.assertTrue(event.wait(3))
        with d.Instance(self.root) as new:
            self.assertIsNotNone(new)

    def test_window_from_before_an_update_is_restarted_only_when_wanted(self):
        first = d.take_over(self.root)
        shown, quits = threading.Event(), []
        first.listen(shown.set, lambda: (quits.append(1), first.close()))
        with patch.object(d, "ask_restart", side_effect=AssertionError("same version: no question")):
            self.assertIsNone(d.take_over(self.root))
        self.assertTrue(shown.wait(3))
        shown.clear()
        (self.root / "running-code").unlink()  # versions from before this check leave no mark
        with patch.object(d, "ask_restart", return_value=False):
            self.assertIsNone(d.take_over(self.root))
        self.assertTrue(shown.wait(3))
        self.assertEqual(quits, [])
        with patch.object(d, "ask_restart", return_value=True):
            new = d.take_over(self.root)
        self.assertEqual(quits, [1])
        self.assertEqual((self.root / "running-code").read_text("utf-8"), d.code_mark())
        new.close()

    def test_window_that_stays_open_is_not_quit_later(self):
        first = d.take_over(self.root)
        self.addCleanup(first.close)
        self.assertIsNone(d.Instance(self.root).restart(wait=.7))
        self.assertFalse((self.root / "confirm-quit").exists() or (self.root / "show-window").exists())

    def test_crash_releases_lock(self):
        cmd = [sys.executable, "-c",
               "import os,sys,pathlib; from wingsdesk.desktop import main as desktop; lock=desktop.Instance(pathlib.Path(sys.argv[1]));"
               "assert lock.__enter__(); os._exit(0)", str(self.root)]
        subprocess.run(cmd, check=True, cwd=d.ROOT, timeout=10)
        with d.Instance(self.root) as new:
            self.assertIsNotNone(new)

    @patch("wingsdesk.desktop.main.http.client.HTTPConnection")
    def test_no_redirect_or_wrong_application(self, connection):
        response = connection.return_value.getresponse.return_value
        response.headers.get_content_type.return_value = "text/html"
        response.read.return_value = b'/static/core.js window.__SESSION_TOKEN__="' + b'a'*64 + b'"'
        response.status = 302
        self.assertFalse(d.is_chat(8300))
        response.status = 200
        self.assertTrue(d.is_chat(8300))
        response.read.return_value = b"<html>Other app</html>"
        self.assertFalse(d.is_chat(8300))
        self.assertEqual(connection.return_value.close.call_count, 3)

    @patch("wingsdesk.desktop.main.subprocess.Popen")
    def test_never_stops_attached_server(self, popen):
        with patch("wingsdesk.desktop.main.listening", return_value=True), patch("wingsdesk.desktop.main.is_chat", return_value=True):
            self.server.start()
            self.server.close()
        popen.assert_not_called()
        self.assertIsNone(self.server.child)

    @patch("wingsdesk.desktop.main.subprocess.Popen")
    def test_conflicts(self, popen):
        for active in [{8300}, {8200}, {8201}, {8300, 8200}]:
            with patch("wingsdesk.desktop.main.listening", side_effect=active.__contains__), \
                    patch("wingsdesk.desktop.main.is_chat", return_value=len(active)>1), \
                    self.assertRaises(d.StartupError):
                self.server.start()
        popen.assert_not_called()

    @patch("wingsdesk.desktop.main.listening", return_value=False)
    @patch("wingsdesk.desktop.main.subprocess.Popen")
    def test_start_timeout_and_forced_cleanup(self, popen, _):
        child = popen.return_value
        child.poll.return_value = None
        child.wait.side_effect = [subprocess.TimeoutExpired("child", 8), 0]
        with self.assertRaises(d.StartupError):
            self.server.start(timeout=0)
        self.server.close()
        self.server.close()
        child.terminate.assert_called_once()
        child.kill.assert_called_once()
        self.assertEqual(popen.call_args.kwargs["stdout"], subprocess.DEVNULL)

    @patch("wingsdesk.desktop.main.listening", return_value=False)
    @patch("wingsdesk.desktop.main.subprocess.Popen")
    def test_child_crash(self, popen, _):
        popen.return_value.poll.return_value = 1
        popen.return_value.returncode = 1
        with self.assertRaisesRegex(d.StartupError, "code 1"):
            self.server.start()
        self.server.close()
        popen.return_value.terminate.assert_not_called()

    def test_ui_failure_unwinds_in_order(self):
        seq = []
        app = Mock()
        app.stop.side_effect = lambda: seq.append("ui")
        browser = Mock()
        browser.start.side_effect = RuntimeError("GUI failed")
        with patch.dict(sys.modules, {"webview": browser}), patch("wingsdesk.desktop.ui.build", return_value=app), \
                patch.object(self.server, "start"), \
                patch.object(self.server, "close", side_effect=lambda: seq.append("server")), \
                self.assertRaisesRegex(RuntimeError, "GUI failed"):
            d.launch(self.server)
        self.assertFalse(app.owns_server)
        self.assertEqual(seq, ["ui", "server"])
        self.assertFalse(browser.start.call_args.kwargs["private_mode"])

    def test_linux_entry(self):
        with patch.dict(os.environ, XDG_DATA_HOME=str(self.root)), patch.object(sys, "platform", "linux"):
            path = install.shortcut(self.root / "spaces 100% $var/python", services=True)
        text = path.read_text()
        self.assertIn("100%%", text)
        self.assertIn("--user-services", text)
        self.assertIn("Terminal=false", text)
        with self.assertRaises(ValueError):
            install.desktop_arg("bad\nname")

    def test_mac_app(self):
        with (patch.object(Path, "home", return_value=self.root),
              patch.object(sys, "platform", "darwin"),
              patch.object(install.subprocess, "run") as convert):
            app = install.shortcut(self.root / "my app/python")
        info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
        script = app / "Contents/MacOS" / info["CFBundleExecutable"]
        self.assertEqual(app.name, "WingsDesk.app")
        self.assertEqual(info["CFBundleIdentifier"], "org.wingsdesk.desktop")
        self.assertEqual(info["CFBundleIconFile"], "WingsDesk.icns")
        self.assertIn(str(install.ROOT / "static/wingsdesk.png"), convert.call_args.args[0])
        self.assertIn("exec ", script.read_text())

    def test_windows_shortcut_paths_are_data(self):
        with patch.dict(os.environ, APPDATA=str(self.root)), patch.object(sys, "platform", "win32"), \
                patch.object(install.subprocess, "run") as run:
            install.shortcut(self.root / "space ' test/python.exe")
        self.assertNotIn("space ' test", run.call_args.args[0][-1])
        self.assertIn("pythonw.exe", run.call_args.kwargs["env"]["AC_EXE"])
        self.assertIn("wingsdesk.ico", run.call_args.args[0][-1])
        self.assertTrue(run.call_args.kwargs["env"]["AC_LINK"].endswith("WingsDesk.lnk"))


if __name__ == "__main__":
    unittest.main()
