import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.desktop import terminal_command as cli


@unittest.skipUnless(os.name == "posix", "Unix command")
class Command(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="user's home ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / ".wingsdesk/app"
        self.python = self.root / ".tools/desktop-qt/bin/python"
        self.python.parent.mkdir(parents=True)
        self.python.write_text('#!/bin/sh\nprintf "%s\\n" "$PWD" "$@"\n')
        self.python.chmod(0o700)
        (self.root / "desktop.py").touch()
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        self.command = self.bin / "wingsdesk"
        self.old = self.bin / "agentchattr"
        home = patch.dict(os.environ, HOME=str(self.home), PATH=str(self.bin) + os.pathsep + os.environ["PATH"])
        home.start()
        self.addCleanup(home.stop)

    def test_open_and_update(self):
        for args in ([], ["open"], ["--check"]):
            cli.install(self.root, self.python)
            result = subprocess.run(["wingsdesk", *args], capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.splitlines(), [str(self.root), str(self.root / "desktop.py")] +
                             (args if args == ["--check"] else []))
        self.python.unlink()
        result = subprocess.run(["wingsdesk"], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("install", result.stderr.lower())

    def test_foreign(self):
        self.command.write_text("another program")
        with self.assertRaises(OSError):
            cli.install(self.root, self.python)
        self.assertEqual(self.command.read_text(), "another program")
        self.command.unlink()
        self.command.symlink_to(self.python)
        with self.assertRaises(OSError):
            cli.install(self.root, self.python)
        self.assertTrue(self.command.is_symlink())

    def test_old_service_commands_saved_before_replacement(self):
        for path in (self.old, self.command):
            path.write_text(f'base="$HOME/.local/share/{path.name}"\nsystemd-run launch_settings.py\ntmux attach-session\n')
        cli.install(self.root, self.python)
        self.assertFalse(self.old.exists())
        self.assertEqual(len(list(self.bin.glob(".*-before-install-*"))), 2)
        self.assertIn("desktop.py", self.command.read_text())
        cli.install(self.root, self.python)
        self.assertEqual(len(list(self.bin.glob(".*-before-install-*"))), 2)

    def test_leave_unrelated_legacy_command(self):
        self.old.write_text("other")
        cli.install(self.root, self.python)
        self.assertEqual(self.old.read_text(), "other")

    def test_forward_management_commands(self):
        cli.install(self.root, self.python)
        for action, script, flags in (("update", "install_desktop.py", ["--download"]),
                                      ("uninstall", "uninstall_desktop.py", [])):
            result = subprocess.run(["wingsdesk", action], capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.splitlines(), [str(self.root), str(self.root / script), *flags])

    def test_status_and_stop(self):
        from wingsdesk.desktop.main import Instance
        from threading import Event
        data = self.home / ".wingsdesk/data"
        self.assertFalse(cli.running(data))
        with Instance(data / ".desktop") as desktop:
            quit_requested = Event()
            desktop.listen(self.fail, quit_requested.set)
            self.assertTrue(cli.running(data))
            self.assertEqual(cli.manage("stop", data), 0)
            self.assertTrue(quit_requested.wait(3))
        self.assertFalse(cli.running(data))

    def test_agent_terminal_disappeared(self):
        from wingsdesk.desktop import terminal
        with patch.object(terminal, "target"), patch.object(terminal, "attach_command", side_effect=subprocess.TimeoutExpired("tmux", 1)):
            with self.assertRaisesRegex(RuntimeError, "Agents"):
                cli.manage("codex", self.home)

    def test_agent_unavailable(self):
        with self.assertRaisesRegex(RuntimeError, "Agents"):
            cli.manage("claude", self.home)

    def test_exact_agent(self):
        from wingsdesk.desktop import terminal
        with patch.object(terminal, "target", return_value="selected") as target, \
             patch.object(terminal, "attach_command", return_value=["tmux", "attach"]) as attach, \
             patch("os.execvpe") as run:
            cli.manage("codex", self.home)
            target.assert_called_once_with(self.home, "codex")
            attach.assert_called_once_with(self.home, "selected")
            self.assertEqual(run.call_args.args[:2], ("tmux", ["tmux", "attach"]))
            self.assertNotIn("TMUX", run.call_args.args[2])
