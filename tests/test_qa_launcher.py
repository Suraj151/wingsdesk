"""QA tests for desktop.py (launcher) against real processes and sockets.

Never uses port 8300/8200/8201: picks free ports and a temp data dir.
"""
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "qa"))
from fake_server import free_port  # noqa: E402

from wingsdesk.desktop import main as desktop  # noqa: E402

LIVE_PORTS = {8300, 8200, 8201}


def cfg(port, http_port, sse_port, data):
    assert not LIVE_PORTS & {port, http_port, sse_port}
    return {"server": {"port": port, "host": "127.0.0.1", "data_dir": str(data)},
            "mcp": {"http_port": http_port, "sse_port": sse_port}}


class InstanceLock(unittest.TestCase):
    def test_second_instance_requests_focus(self):
        d = Path(tempfile.mkdtemp(prefix="acqa-lock-"))
        with desktop.Instance(d) as first:
            self.assertIsNotNone(first)
            with desktop.Instance(d) as second:
                self.assertIsNone(second)
            self.assertTrue((d / "show-window").exists())
            shown = threading.Event()
            first.listen(shown.set)
            self.assertTrue(shown.wait(3))

    def test_stale_lock_after_kill9(self):
        d = Path(tempfile.mkdtemp(prefix="acqa-lock-"))
        code = textwrap.dedent(f"""
            import sys, time; sys.path.insert(0, {str(ROOT)!r})
            from wingsdesk.desktop import main as desktop; from pathlib import Path
            with desktop.Instance(Path({str(d)!r})) as i:
                print('locked', flush=True); time.sleep(60)
        """)
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.assertEqual(p.stdout.readline().strip(), "locked")
        with desktop.Instance(d) as other:
            self.assertIsNone(other)
        p.send_signal(signal.SIGKILL)
        p.wait()
        with desktop.Instance(d) as again:
            self.assertIsNotNone(again)


class _Plain(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = b"<html>not wingsdesk</html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)


class PortConflict(unittest.TestCase):
    def test_foreign_http_server_on_port_is_refused(self):
        port = free_port()
        httpd = ThreadingHTTPServer(("127.0.0.1", port), _Plain)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        try:
            s = desktop.Server(cfg(port, free_port(), free_port(), tempfile.mkdtemp()))
            with self.assertRaises(desktop.StartupError) as e:
                s.start(timeout=5)
            self.assertIn("busy", str(e.exception))
            self.assertIsNone(s.child)
        finally:
            httpd.shutdown()
            httpd.server_close()

    def test_mcp_port_taken_is_refused_before_spawning(self):
        import socket
        busy = socket.socket()
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        try:
            s = desktop.Server(cfg(free_port(), busy.getsockname()[1], free_port(), tempfile.mkdtemp()))
            with self.assertRaises(desktop.StartupError):
                s.start(timeout=5)
            self.assertIsNone(s.child)
        finally:
            busy.close()


class RelativeDataDir(unittest.TestCase):
    def test_parent_and_child_resolve_relative_data_dir_the_same_way(self):
        """desktop.py resolves --data-dir against the caller's cwd (config_loader),
        but the child run.py is started with cwd=ROOT and re-reads the raw env var,
        so it resolves the same relative path against ROOT instead."""
        elsewhere = tempfile.mkdtemp(prefix="acqa-cwd-")
        code = textwrap.dedent(f"""
            import os, sys; sys.path.insert(0, {str(ROOT)!r})
            os.chdir({elsewhere!r})
            from wingsdesk.server.config import apply_cli_overrides, load_config
            apply_cli_overrides(['desktop.py', '--data-dir', 'reldata'])
            from wingsdesk.desktop import main as desktop; desktop.normalize_room_env()
            parent = load_config()['server']['data_dir']
            os.chdir({str(ROOT)!r})          # what Popen(cwd=ROOT) does for run.py
            child = load_config()['server']['data_dir']
            print(parent); print(child)
        """)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.split()
        self.assertEqual(out[0], out[1], "parent and child server use different data dirs")


if __name__ == "__main__":
    unittest.main()


class ReuseExistingServer(unittest.TestCase):
    def test_reuses_running_chat_and_does_not_kill_it(self):
        import socket
        from fake_server import FakeServer
        srv = FakeServer().start()
        mcp = [socket.socket(), socket.socket()]
        for m in mcp:
            m.bind(("127.0.0.1", 0))
            m.listen()
        try:
            s = desktop.Server(cfg(srv.port, mcp[0].getsockname()[1], mcp[1].getsockname()[1],
                                   tempfile.mkdtemp()))
            self.assertTrue(desktop.is_chat(srv.port))
            s.start(timeout=5)
            self.assertIsNone(s.child)        # nothing spawned
            s.close()
            self.assertTrue(desktop.is_chat(srv.port))  # still alive
        finally:
            srv.stop()
            for m in mcp:
                m.close()
