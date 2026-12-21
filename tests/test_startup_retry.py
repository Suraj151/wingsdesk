import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from wingsdesk.desktop.deps import codex_extension_flags
from wingsdesk.agents import wrapper_unix as unix


class StartupTests(unittest.TestCase):
    def test_extension_capabilities(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "openai.chatgpt-26.1215" / "bin" / "linux" / "codex"
            shim = Path(tmp) / "codex"
            shim.write_text("#!/bin/bash\n# openai.chatgpt-*")
            flags = ["--no-daemon"]
            with patch.object(subprocess, "run", return_value=Mock(stdout=b"  --no-daemon\n")) as probe:
                self.assertEqual(codex_extension_flags(binary, []), flags)
                self.assertEqual(codex_extension_flags(shim, []), flags)
                self.assertEqual(codex_extension_flags(binary, flags), [])
                self.assertEqual(codex_extension_flags(Path(tmp)/"other", []), [])
                probe.return_value.stdout = b"old build"
                self.assertEqual(codex_extension_flags(binary, []), [])
                probe.side_effect = subprocess.TimeoutExpired("codex", 5)
                self.assertEqual(codex_extension_flags(binary, []), [])

    def test_two_fast_exits_stop(self):
        launches = []
        def tmux(argv, **kw):
            if argv[1] == "new-session":
                launches.append(argv[-1])
                self.assertLessEqual(len(launches), 2)
            return subprocess.CompletedProcess(argv, int(argv[1] == "has-session"), b"")
        with patch.object(unix, "_check_tmux"), patch.object(unix.subprocess, "run", tmux), \
                patch.object(unix.time, "sleep"), patch.object(unix.time, "monotonic", side_effect=[0,1,4,15]):
            unix.run_agent("codex", ["resume", "test"], ".", {}, None, "codex", False, Mock())
        self.assertEqual(len(launches), 2)
        self.assertIn("Launch failed", launches[1])


@unittest.skipUnless(shutil.which("tmux") and sys.platform != "win32", "needs tmux")
class LastScreen(unittest.TestCase):
    """With a tmux server of its own and a stand-in for the agent."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        self.enterContext(patch.dict(os.environ, dict(env, TMUX_TMPDIR=str(self.root)), clear=True))
        self.addCleanup(lambda: subprocess.run(["tmux", "kill-server"], capture_output=True))
        self.agent = self.root / "claude"
        self.enterContext(patch("builtins.print"))

    def program(self, text):
        self.agent.write_text("#!/bin/sh\n" + text)
        self.agent.chmod(0o755)

    def run_it(self, **more):
        unix.run_agent(str(self.agent), [], str(self.root), dict(os.environ), self.root / "claude_queue.jsonl", "claude", False,
                       lambda send: None, session_name="wd-test", background=True, **more)

    def test_two_crashes_keep_the_reason(self):
        self.program("echo run >> starts; echo 'Error: the file settings.json is damaged'; exit 3\n")
        self.run_it()
        self.assertEqual(len((self.root / "starts").read_text().split()), 2)
        told = unix.last_screen_path(self.root, "claude")
        self.assertEqual(json.loads(told.read_text())["screen"], "Error: the file settings.json is damaged")
        self.assertEqual(told.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.root / "claude_stopped").read_text(), "Claude")
        self.assertNotIn("wd-test", subprocess.run(["tmux", "ls"], capture_output=True, text=True).stdout, "no dead terminal is left")

    def test_after_one_crash_it_runs_as_itself(self):
        """Through a helper shell, the app no longer recognized the agent: no terminal, no permissions, no compact."""
        self.program("echo run >> starts; [ $(wc -l < starts) = 1 ] && exit 1; exec sleep 60\n")
        stop = threading.Event()
        run = threading.Thread(target=self.run_it, kwargs=dict(stop_requested=stop.is_set))
        run.start()
        try:
            end = time.monotonic() + 20
            while time.monotonic() < end:
                now = subprocess.run(["tmux", "list-panes", "-a", "-F", "#{pane_current_command}"], capture_output=True, text=True).stdout.split()
                if now == ["sleep"]:
                    break
                time.sleep(.1)
            self.assertEqual(now, ["sleep"])
        finally:
            stop.set()
            run.join(15)
        self.assertFalse(run.is_alive() or unix.last_screen_path(self.root, "claude").exists() or (self.root / "claude_stopped").exists())
