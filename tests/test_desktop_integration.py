"""Integration tests for desktop_ui: real HTTP (fake server) and real pywebview+Qt.

GUI scenarios run in subprocesses (one webview.start per process) via
qa/gui_scenarios.py with QT_QPA_PLATFORM=offscreen. They require WINGSDESK_TEST_QT=1
and importable pywebview/PySide6.
"""
import json
import os
import subprocess
import tempfile
import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "qa"))

from wingsdesk.desktop import ui as du  # noqa: E402
from fake_server import FakeServer, free_port  # noqa: E402

class RealHttpClient(unittest.TestCase):
    def setUp(self):
        self.srv = FakeServer().start()

    def tearDown(self):
        self.srv.stop()

    def test_snapshot_filters_secret_fields(self):
        snap = du.OverviewClient(self.srv.url).snapshot()
        self.assertTrue(snap.ok)
        self.assertNotIn("SECRET", repr(snap))

    def test_server_restart_new_token_is_refreshed(self):
        c = du.OverviewClient(self.srv.url)
        self.assertTrue(c.snapshot().ok)
        old = c._token
        self.srv.restart()
        snap = c.snapshot()
        self.assertTrue(snap.ok)
        self.assertNotEqual(old, c._token)

    def test_server_down_then_up(self):
        port = free_port()
        c = du.OverviewClient(f"http://127.0.0.1:{port}/")
        self.assertFalse(c.snapshot().ok)
        s = FakeServer(port).start()
        try:
            self.assertTrue(c.snapshot().ok)
        finally:
            s.stop()

    def test_server_dies_mid_run(self):
        c = du.OverviewClient(self.srv.url)
        self.assertTrue(c.snapshot().ok)
        self.srv.stop()
        self.assertFalse(c.snapshot().ok)
        self.assertIn("not reachable", du.tooltip(c.snapshot()))

    def test_slow_server_worst_case_poll_duration(self):
        """Documents how long one tick can block the poll thread (not the GUI)."""
        self.srv.delay = 5
        c = du.OverviewClient(self.srv.url)
        t = time.monotonic()
        self.assertFalse(c.snapshot().ok)
        self.assertLess(time.monotonic() - t, 7)

    def test_localhost_url_works_with_ipv4_only_server(self):
        c = du.OverviewClient(f"http://localhost:{self.srv.port}/")
        self.assertTrue(c.snapshot().ok)


def run_scenario(name, timeout=60, extra_env=None):
    # Offscreen QA only: software rendering avoids the headless GPU/Skia startup crash.
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_API="pyside6", PYTHONUNBUFFERED="1",
               QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu", QT_QUICK_BACKEND="software", QT_OPENGL="software")
    env.update(extra_env or {})
    t = time.monotonic()
    p = subprocess.run([sys.executable, str(ROOT / "qa" / "gui_scenarios.py"), name],
                       capture_output=True, text=True, timeout=timeout, env=env, cwd=str(ROOT))
    results = {}
    for line in p.stdout.splitlines():
        if line.startswith("RESULT "):
            results.update(json.loads(line[7:]))
    results["_rc"] = p.returncode
    results["_secs"] = round(time.monotonic() - t, 1)
    results["_stderr"] = p.stderr
    return results


def qt_thread_warnings(stderr):
    bad = ("different thread", "Cannot create children", "QObject::", "QBasicTimer", "Segmentation",
           "Dead lock", "Traceback")
    # The offscreen platform has no system tray; Qt reports this one missing signal
    # when a QSystemTrayIcon is created there. It is not a cross-thread call.
    offscreen_tray = "No such signal QPlatformNativeInterface::systemTrayWindowChanged(QScreen*)"
    return [l for l in stderr.splitlines() if any(b in l for b in bad) and offscreen_tray not in l]


@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
class RealGui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            import webview  # noqa: F401
            import PySide6  # noqa: F401
        except ImportError as exc:
            raise unittest.SkipTest(str(exc)) from exc

    def test_window_opens_api_and_title(self):
        r = run_scenario("basic")
        self.assertEqual(r["_rc"], 0, r["_stderr"][-3000:])
        self.assertTrue(r["url"].startswith("http://127.0.0.1:"), r)
        self.assertEqual(r["api_status"]["agents"][0]["name"], "claude")
        self.assertNotIn("SECRET", json.dumps(r["api_status"]))
        self.assertEqual(sorted(r["api_keys"]), ["appearance_changed", "choose_workspace_folder", "notifications", "open_in_editor", "open_terminal", "request_compact", "request_model", "request_permissions", "request_stop", "request_switch", "review_account", "start_agent_menu", "status", "update_now", "update_result", "workspace_paths"])
        self.assertEqual(r["title"], "WingsDesk (1 waiting)")

    def test_no_tray_close_quits_cleanly(self):
        r = run_scenario("no_tray_close", timeout=40)
        self.assertFalse(r.get("tray_available"))
        self.assertTrue(r.get("close_cancelled_first"), r)
        self.assertTrue(r.get("visible_after_no"), r)
        self.assertEqual(r["_rc"], 0, r["_stderr"][-3000:])
        self.assertTrue(r.get("loop_exited"), r)

    def test_tray_close_hides_then_quit_exits(self):
        r = run_scenario("tray_close", timeout=40)
        self.assertEqual(r["_rc"], 0, r["_stderr"][-3000:])
        self.assertTrue(r["tray_available"])
        self.assertTrue(r["still_running_after_close"])
        self.assertFalse(r["visible_after_close"])
        self.assertTrue(r["loop_exited"])

    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_TRAY_CYCLES") == "1",
                         "opt in to repeated Qt tray lifecycle checks")
    def test_tray_cycles(self):
        with tempfile.TemporaryDirectory() as home:
            r = run_scenario("tray_cycles", timeout=75, extra_env={
                "HOME": home, "TMPDIR": home, "XDG_CACHE_HOME": home + "/cache",
                "XDG_CONFIG_HOME": home + "/config", "XDG_DATA_HOME": home + "/data",
                "QTWEBENGINE_CHROMIUM_FLAGS": "--disable-gpu --mute-audio",
            })
        self.assertEqual(r["_rc"], 0, r["_stderr"][-3000:])
        self.assertTrue(r["loop_exited"])
        self.assertEqual(r["cycles"], 25)
        self.assertEqual(len(r["retained"]), 5)
        baseline = r["retained"][0]
        for sample in r["retained"][1:]:
            for key in baseline:
                self.assertLessEqual(sample[key], baseline[key], r["retained"])
        self.assertFalse(qt_thread_warnings(r["_stderr"]))

    def test_foreign_origin_api_returns_null(self):
        r = run_scenario("foreign_origin")
        self.assertEqual(r["_rc"], 0, r["_stderr"][-3000:])
        self.assertIsNone(r["foreign_status"])
        self.assertIsNone(r["foreign_notifications"])

    def test_threading_soak(self):
        secs = int(os.environ.get("SOAK_SECONDS", "60"))
        r = run_scenario("soak", timeout=secs + 60, extra_env={"SOAK_SECONDS": str(secs)})
        self.assertEqual(r["_rc"], 0, r["_stderr"][-3000:])
        self.assertGreater(r["tray_updates"], 10)
        self.assertEqual(r["apply_threads"], ["MainThread"], r)
        self.assertEqual(qt_thread_warnings(r["_stderr"]), [])

    def test_tray_menu_does_not_leak_actions(self):
        r = run_scenario("soak", timeout=80, extra_env={"SOAK_SECONDS": "15"})
        self.assertEqual(r["_rc"], 0, r["_stderr"][-3000:])
        # Removed agent actions must be deleted, not just detached from the menu.
        self.assertLess(r["menu_qaction_children"], r["menu_visible_actions"] + 10, r)

    def test_server_failures_do_not_block_gui(self):
        r = run_scenario("server_failures", timeout=90)
        self.assertEqual(r["_rc"], 0, r["_stderr"][-3000:])
        self.assertFalse(r["ok_while_down"])
        self.assertTrue(r["ok_after_up"])
        self.assertTrue(r["ok_after_restart"])
        self.assertLess(r["gui_max_latency_ms_slow"], 500)


if __name__ == "__main__":
    unittest.main()
