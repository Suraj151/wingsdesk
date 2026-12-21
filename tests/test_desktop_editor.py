from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from wingsdesk.desktop import editor


class EditorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()
        self.file = self.root / "example.py"
        self.file.write_text("print(1)")
        self.ui = Mock(server_url="http://127.0.0.1:8300/", data_dir=tmp.name, room_server=None)
        self.ui.window.get_current_url.return_value = self.ui.server_url
        self.confirm = self.ui.window.create_confirmation_dialog
        self.confirm.return_value = True
        self.row = dict(base="claude", state="active", token="initial")
        cfg = dict(server=dict(data_dir=tmp.name), agents=dict(claude=dict(cwd=str(self.root))))
        self.enterContext(patch.object(editor, "live_instances", return_value={"claude": self.row}))
        self.enterContext(patch.object(editor, "load_config", return_value=cfg))
        self.enterContext(patch.object(editor.shutil, "which", return_value="/usr/bin/code"))

    def test_open_only_after_confirmation(self):
        with patch.object(editor.subprocess, "Popen") as launch:
            self.confirm.return_value = False
            self.assertEqual(editor.open_in_editor(self.ui, "claude", "example.py", 7), "cancelled")
            launch.assert_not_called()
            self.confirm.return_value = True
            self.assertEqual(editor.open_in_editor(self.ui, "claude", str(self.file), 7), "opened")
            self.assertEqual(launch.call_args.args[0], ["/usr/bin/code", "--goto", f"{self.file}:7"])
            self.assertFalse(launch.call_args.kwargs["shell"])

    def test_replacement_during_dialog(self):
        self.confirm.side_effect = lambda *_: self.row.update(token="other") or True
        with patch.object(editor.subprocess, "Popen") as launch:
            self.assertEqual(editor.open_in_editor(self.ui, "claude", "example.py"), "unavailable")
            launch.assert_not_called()

    def test_path_limits_and_origin(self):
        outside = self.root.parent / "private.txt"
        outside.write_text("private")
        (self.root / "link").symlink_to(outside)
        for path in ("../private.txt", str(outside), "link", ".", "vscode://file", "git:HEAD"):
            self.assertEqual(editor.open_in_editor(self.ui, "claude", path), "invalid")
        for line in (None, "1", True, 0, -1):
            self.assertEqual(editor.open_in_editor(self.ui, "claude", "example.py", line), "invalid")
        self.assertEqual(editor.open_in_editor(self.ui, "unknown", "example.py"), "unavailable")
        self.ui.window.get_current_url.return_value = "https://example.org/"
        self.assertEqual(editor.open_in_editor(self.ui, "claude", "example.py"), "unavailable")
        self.confirm.assert_not_called()

    def test_commit_summary(self):
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Test", "-c",
                                            "user.email=test@example.invalid", *args], cwd=self.root)
        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "Example subject")
        ref = git("rev-parse", "--short", "HEAD").decode().strip()
        self.assertEqual(editor.open_in_editor(self.ui, "claude", "git:" + ref), "opened")
        self.assertIn("Example subject", self.confirm.call_args.args[1])
        self.assertIn("example.py", self.confirm.call_args.args[1])
