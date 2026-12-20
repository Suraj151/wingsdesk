"""No live terminals. Simulate tmux ownership changes and watcher shutdown."""
import subprocess
import unittest
from unittest.mock import Mock, patch

from wingsdesk.agents import wrapper_unix as unix


class DesktopWrapperTests(unittest.TestCase):
    identity = b"123 $4 %8 901\n"

    def launch(self, create_code=0, *, interrupt=False):
        watcher = Mock()
        calls = []

        def tmux(argv, **kwargs):
            calls.append(argv)
            if "attach-session" in argv and interrupt:
                raise KeyboardInterrupt
            code = create_code if argv[1] == "new-session" else int(argv[1] == "has-session")
            return subprocess.CompletedProcess(argv, code, self.identity)

        with patch.object(unix, "_check_tmux"), patch.object(unix.subprocess, "run", side_effect=tmux):
            unix.run_agent("codex", [], ".", {}, None, "codex", True, watcher)
        return watcher, calls

    def test_duplicate_never_attaches_or_starts_watcher(self):
        watcher, calls = self.launch(1)
        watcher.assert_not_called()
        self.assertEqual([c[1] for c in calls], ["new-session"])

    def test_watcher_refuses_after_exit(self):
        watcher, calls = self.launch()
        self.assertIn(["tmux", "-u", "attach-session", "-t", "$4"], calls)
        with patch.object(unix, "inject") as send:
            self.assertFalse(watcher.call_args.args[0]("after exit"))
            send.assert_not_called()

    def test_interrupt_stops_only_agent_pane(self):
        _, calls = self.launch(interrupt=True)
        self.assertEqual(calls[-1], ["tmux", "kill-pane", "-t", "%8"])
        self.assertNotIn("kill-session", [c[1] for c in calls])

    def test_reused_pane_id_rejected(self):
        old = self.identity.strip()
        replacement = subprocess.CompletedProcess([], 0, b"124 $4 %8 911")
        with patch.object(unix.subprocess, "run", return_value=replacement) as cmd:
            self.assertFalse(unix.inject("message", tmux_session="room", identity=old))
            self.assertEqual([c.args[0][1] for c in cmd.call_args_list], ["display-message"])

    def test_pane_dies_after_paste(self):
        with patch.object(unix, "_owned_pane", side_effect=["%8", "%8", None]), \
                patch.multiple(unix, _screen=lambda pane: "", _wait_until_shown=Mock()), \
                patch.object(unix.time, "sleep"), patch.object(unix.subprocess, "run") as cmd:
            cmd.return_value.returncode = 0
            self.assertFalse(unix.inject("message", tmux_session="room", identity=self.identity.strip()))
            self.assertEqual([c.args[0][1] for c in cmd.call_args_list], ["load-buffer", "paste-buffer"])


import os
import shutil
import sys
import tempfile
import time
from pathlib import Path


@unittest.skipUnless(os.name == "posix" and shutil.which("tmux"), "requires Unix and tmux")
class IsolatedTerminalTests(unittest.TestCase):
    def test_real_lifecycle(self):
        """Real tmux on an explicit private socket, without user config or real CLI processes."""
        import pty
        import shlex
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            root = Path(tmp)
            name = "wingsdesk-synthetic"
            env = dict(os.environ, TERM="xterm-256color")
            env.pop("TMUX", None)
            env.pop("TMUX_PANE", None)
            # All tmux calls, including calls by the wrapper itself, use this socket only.
            shim = root / "tmux"
            shim.write_text("#!/bin/sh\nexec " + shlex.join([
                shutil.which("tmux"), "-S", str(root / "socket"), "-f", "/dev/null"
            ]) + ' "$@"\n')
            shim.chmod(0o700)
            env["PATH"] = tmp + os.pathsep + env["PATH"]
            def tmux(*args):
                return subprocess.run([str(shim), *args], env=env, capture_output=True,
                                      text=True, timeout=5)

            def wait_for(check):
                until = time.monotonic() + 8
                while time.monotonic() < until:
                    if check():
                        return
                    time.sleep(0.05)
                self.fail("Timed out waiting for isolated tmux lifecycle step")

            cli = root / "cli.py"
            cli.write_text("""from pathlib import Path
Path('ready').touch()
while True:
    text = input()
    with open('received', 'a') as out:
        print(text, file=out)
    if text == 'stop':
        break
""")
            # Simulate trigger delivery by creating files, no MCP endpoints or real agents.
            code = """import os, sys, threading, time
from pathlib import Path
import wrapper_unix as u
root = Path(sys.argv[1])
def start(deliver):
    (root/'watcher').touch()
    def watch():
        for msg in ('hello', 'stop'):
            while not (root/msg).exists():
                time.sleep(0.05)
            if not deliver(msg):
                (root/'failed').touch()
                return
    threading.Thread(target=watch, daemon=True).start()
u.run_agent(sys.executable, [str(root/'cli.py')], str(root), os.environ.copy(),
            None, 'synthetic', True, start, inject_delay=0.03)
"""
            command = [sys.executable, "-B", "-c", code, tmp]
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            self.addCleanup(os.close, slave)
            child = subprocess.Popen(command, env=env, stdin=slave, stdout=slave, stderr=slave,
                                     cwd=Path(unix.__file__).parent)
            try:
                def attached():
                    return tmux("list-clients", "-F", "#{session_name}").stdout.strip() == name
                wait_for(lambda: (root / "ready").exists() and (root / "watcher").exists() and attached())
                # Second wrapper must leave the first CLI and watcher alone.
                identity = tmux("list-panes", "-t", name, "-F", unix._OWNER_FORMAT).stdout
                self.assertTrue(identity.strip())
                second = subprocess.run(command, env=env, input="", capture_output=True,
                                        text=True, timeout=5, cwd=Path(unix.__file__).parent)
                self.assertIn("Could not create", second.stdout)
                self.assertEqual(tmux("list-panes", "-t", name, "-F", unix._OWNER_FORMAT).stdout, identity)
                self.assertEqual(tmux("detach-client", "-s", "=" + name).returncode, 0)
                wait_for(lambda: not attached())
                self.assertIsNone(child.poll())
                (root / "hello").touch()
                wait_for(lambda: (root / "received").exists())
                self.assertEqual((root / "received").read_text(), "hello\n")
                with subprocess.Popen([str(shim), "attach-session", "-t", "=" + name], env=env,
                                      stdin=slave, stdout=slave, stderr=slave) as client:
                    try:
                        wait_for(attached)
                        (root / "stop").touch()
                        self.assertEqual(client.wait(timeout=6), 0)
                    finally:
                        if client.poll() is None:
                            client.kill()
                self.assertEqual(child.wait(timeout=6), 0)
                self.assertEqual((root / "received").read_text(), "hello\nstop\n")
                self.assertNotEqual(tmux("has-session", "-t", "=" + name).returncode, 0)
            finally:
                tmux("kill-server")
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=5)
