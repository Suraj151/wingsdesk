"""No user launchers or application data are touched."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk import former_name
from wingsdesk.desktop import installer as install


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux desktop entries")
class RefreshTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / 'Test 100% $value "app"'
        self.root.mkdir()
        self.enterContext(patch.dict(os.environ, XDG_DATA_HOME=self.temp.name))
        self.enterContext(patch.object(install, "ROOT", self.root))
        self.icon = self.root / "new logo.png"
        self.icon.touch()
        self.python = self.root / ".tools/desktop-qt/bin/python"
        self.path = install.shortcut(self.python, services=True, extra=("--port", "8808"))
        self.original = self.path.read_text()

    def refresh(self):
        return install.refresh_linux_shortcut("My Team", self.icon)

    def test_preserve_exec_flags_mode_actions_id_and_newlines(self):
        self.assertIn("Name=WingsDesk\n", self.original)
        self.assertIn("--user-services", self.original)
        self.assertEqual(self.path.name, "wingsdesk-desktop.desktop")
        content = self.original + "[Desktop Action Team]\nName=Other\nExec=other\nIcon=other\n"
        before = content.replace("\n", "\r\n")
        self.path.write_bytes(before.encode())
        self.path.chmod(0o750)
        self.assertTrue(self.refresh())
        expected = before.replace("Name=WingsDesk", "Name=My Team").replace(
            str(self.root / "static/wingsdesk.png"), str(self.icon))
        self.assertEqual(self.path.read_bytes(), expected.encode())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o750)
        inode = self.path.stat().st_ino
        self.assertFalse(self.refresh())
        self.assertEqual(inode, self.path.stat().st_ino)

    def test_install_migrates_legacy_and_preserves_flags_on_subsequent_update(self):
        logo = self.root / "static/wingsdesk.png"
        logo.parent.mkdir()
        logo.touch()
        self.path.write_text(self.original.replace("Name=WingsDesk", "Name=WingsDesk Desktop")
                             .replace("wingsdesk.png", "logo.png"))
        for _ in range(2):
            self.assertEqual(install.shortcut(self.python), self.path)
            self.assertEqual(self.path.read_text(), self.original)

    def test_new_window_upgrade_keeps_other_actions(self):
        old = self.original.split("Actions=")[0] + (
            "Actions=Team;\n[Desktop Action Team]\nName=Team\nExec=other\n")
        self.path.write_text(old)
        self.assertTrue(self.refresh())
        new = self.path.read_text()
        self.assertIn("Actions=Team;NewWindow;", new)
        self.assertIn("Name=Team\nExec=other", new)
        command = next(line for line in old.splitlines() if line.startswith("Exec="))
        self.assertIn(command + " --new-window\n", new)
        self.assertFalse(self.refresh())

    def test_foreign_and_ambiguous_entries(self):
        script = install.desktop_arg(self.root / "desktop.py")
        for content in [
            self.original.replace(script, install.desktop_arg(self.root.parent / "desktop.py")),
            self.original.replace(script, '"/other/desktop.py" ' + script),
            self.original + "Exec=other\n", self.original + "[Desktop Entry]\n",
            self.original.replace("Type=Application", "Type=Link"),
        ]:
            self.path.write_text(content)
            self.assertFalse(self.refresh())
            self.assertEqual(self.path.read_text(), content)

    def test_missing_symlink_and_invalid_fields(self):
        with self.assertRaises(ValueError):
            install.refresh_linux_shortcut("Name\nExec=extra", self.icon)
        with self.assertRaises(ValueError):
            install.refresh_linux_shortcut("Name", self.root / "image\nExec=extra")
        self.assertFalse(install.refresh_linux_shortcut("Name", self.root / "missing"))
        self.path.unlink()
        self.assertFalse(self.refresh())
        self.assertFalse(self.path.exists())
        target = self.root / "target"
        target.write_text(self.original)
        self.path.symlink_to(target)
        self.assertFalse(self.refresh())
        self.assertTrue(self.path.is_symlink())
        self.assertEqual(target.read_text(), self.original)

    def test_failed_replace_preserves_original(self):
        with patch.object(os, "replace", side_effect=OSError("busy")), self.assertRaises(OSError):
            self.refresh()
        self.assertEqual(self.path.read_text(), self.original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux desktop entries")
class DuplicateTests(unittest.TestCase):
    def test_archive_matching_entry_only(self):
        with tempfile.TemporaryDirectory() as t, patch.dict(os.environ, XDG_DATA_HOME=t), patch.object(install, "ROOT", Path(t)):
            path = install.shortcut(Path(t) / "python")
            old = path.with_name(former_name.SHORTCUTS[1])
            before = path.read_text().replace("Name=WingsDesk", former_name.SHORTCUT_NAMES[0])
            old.write_text(before.replace("desktop.py", "foreign.py"))
            install.shortcut(Path(t) / "python")
            self.assertTrue(old.exists())
            old.write_text(before)
            install.shortcut(Path(t) / "python")
            self.assertFalse(old.exists())
            self.assertEqual(old.with_suffix(".desktop.pre-wingsdesk").read_text(), before)
