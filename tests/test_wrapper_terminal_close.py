"""Closing an agent's terminal window must not take the agent offline (it keeps running in tmux)."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform.startswith("linux") or sys.platform == "darwin", "pty/SIGHUP")
class TerminalCloseTests(unittest.TestCase):
    def test_unavailable_or_public_log_does_not_break_output(self):
        import io
        from wingsdesk.agents.wrapper_unix import _TerminalOutput
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        public = tmp / "public.log"
        public.touch()
        public.chmod(0o644)
        closed = io.StringIO()
        closed.close()
        for path in (public, tmp / "missing" / "log"):
            stream = _TerminalOutput(closed, path)
            stream.flush()
            self.assertEqual(stream.write("private"), 7)
            stream.flush()
        self.assertEqual(public.read_bytes(), b"")

    def test_wrapper_survives_window_close_and_logs_privately(self):
        import pty
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        queue = tmp / "codex_queue.jsonl"
        child = (f"import sys, time; sys.path.insert(0, {str(ROOT)!r}); from wingsdesk.agents import wrapper_unix\n"
                 f"wrapper_unix._survive_terminal_close({str(queue)!r}, 'codex')\n"
                 "for i in range(30):\n    print('tick', i, flush=True); time.sleep(0.05)\n")
        pid, fd = pty.fork()
        if pid == 0:
            os.execv(sys.executable, [sys.executable, "-B", "-c", child])
        time.sleep(0.5)
        os.read(fd, 4096)
        os.close(fd)  # the window closes: SIGHUP, and writes to the terminal now fail
        _, status = os.waitpid(pid, 0)
        self.assertTrue(os.WIFEXITED(status) and os.WEXITSTATUS(status) == 0, status)  # ran to the end
        log = tmp / "codex-wrapper.log"
        self.assertIn("tick 29", log.read_text())
        self.assertEqual(oct(log.stat().st_mode & 0o777), "0o600")


if __name__ == "__main__":
    unittest.main()
