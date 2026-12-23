import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.desktop import install_app as ia, installer, terminal_command
from wingsdesk import former_name, places
import uninstall_desktop as remove


class Uninstall(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        user = Path(tmp.name).resolve()
        self.home = user / ".wingsdesk"
        self.source = user / "download"
        self.source.mkdir()
        env = patch.dict(os.environ, HOME=str(user), USERPROFILE=str(user), WINGSDESK_HOME=str(self.home),
                         XDG_DATA_HOME=str(user / "share"), APPDATA=str(user / "appdata"))
        env.start()
        self.addCleanup(env.stop)
        for name in ("desktop.py", "run.py", "wrapper.py", "install_desktop.py", "VERSION", "config.toml"):
            (self.source / name).write_text("")
        self.app = ia.install(self.source)
        self.chat = self.home / "data/chat"
        self.chat.write_text("keep me")
        self.extra = self.home / "personal"
        self.extra.touch()

    def test_cancel(self):
        self.assertFalse(remove.uninstall(lambda _: ""))
        self.assertTrue(self.app.exists())

    def test_keep_update_reinstall(self):
        ia.install(self.source)
        remove.uninstall(lambda _: "uninstall")
        self.assertFalse(self.app.exists())
        self.assertFalse((self.home / "app.previous").exists())
        self.assertEqual(self.chat.read_text(), "keep me")
        self.assertFalse(remove.uninstall(lambda _: "uninstall"))
        ia.install(self.source)
        self.assertEqual(self.chat.read_text(), "keep me")

    def test_remove_profile_needs_second_confirmation(self):
        answers = iter(["delete", "no"])
        self.assertFalse(remove.uninstall(lambda _: next(answers)))
        self.assertTrue(self.chat.exists())
        answers = iter(["delete", str(self.home)])
        remove.uninstall(lambda _: next(answers))
        self.assertFalse(self.chat.exists())
        self.assertTrue(self.extra.exists())
        self.assertTrue(self.source.exists())

    def test_active(self):
        with former_name.only_server(self.home / "data"):
            with self.assertRaises(ia.InstallError):
                remove.uninstall(lambda _: "uninstall")
        self.assertTrue(self.app.exists())

    @unittest.skipUnless(os.name == "posix", "Unix commands")
    def test_link(self):
        (self.home / "app.previous").symlink_to(self.source)
        with self.assertRaises(places.RecoveryRequired):
            remove.uninstall(lambda _: "uninstall")
        self.assertTrue(self.app.exists())

    @unittest.skipUnless(os.sys.platform.startswith("linux"), "Linux menu")
    def test_shortcuts(self):
        python = self.app / ".tools/desktop-qt/bin/python"
        cmd = terminal_command.install(self.app, python)
        with patch.object(installer, "ROOT", self.app):
            entry = installer.shortcut(python)
        remove.uninstall(lambda _: "uninstall")
        self.assertFalse(cmd.exists())
        self.assertFalse(entry.exists())

    @unittest.skipUnless(os.sys.platform.startswith("linux"), "Linux menu")
    def test_unrelated(self):
        cmd = terminal_command.install(self.source, self.source / "python")
        with patch.object(installer, "ROOT", self.source):
            entry = installer.shortcut(self.source / "python")
        remove.uninstall(lambda _: "uninstall")
        self.assertTrue(cmd.exists())
        self.assertTrue(entry.exists())

    def test_a_checkout_of_the_owner_in_the_same_place_stays(self):
        (self.app / ia.NOTE).unlink()
        with self.assertRaisesRegex(ia.InstallError, "Cannot identify"):
            remove.uninstall(lambda _: "uninstall")
        self.assertTrue((self.app / "desktop.py").exists())

    def test_deleted_download_and_different_update_and_uninstall_locations(self):
        import shutil
        import subprocess
        import sys

        root = Path(__file__).resolve().parents[1]
        update = self.home.parent / "second download"
        self.source.rename(update)
        (update / "VERSION").write_text("2")
        ia.install(update)
        shutil.rmtree(update)
        self.assertEqual((self.app / "VERSION").read_text(), "2")
        third = self.home.parent / "fresh zip"
        third.mkdir()
        shutil.copy2(root / "uninstall_desktop.py", third)
        shutil.copytree(root / "wingsdesk", third / "wingsdesk", ignore=shutil.ignore_patterns("__pycache__"))
        result = subprocess.run([sys.executable, str(third / "uninstall_desktop.py")],
                                input="uninstall\n", text=True, capture_output=True, cwd=self.home.parent)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.app.exists())
        self.assertTrue(third.is_dir())
        self.assertEqual(self.chat.read_text(), "keep me")

    def test_delete_empty_home(self):
        self.extra.unlink()
        answers = iter(["delete", str(self.home)])
        self.assertTrue(remove.uninstall(lambda _: next(answers)))
        self.assertFalse(self.home.exists())

    @unittest.skipUnless(os.name == "posix", "Unix script")
    def test_offline_uninstall_uses_installed_python(self):
        import sys
        import subprocess
        python = self.app / ".tools/desktop-qt/bin/python"
        python.parent.mkdir(parents=True)
        # A launcher, not a symlink: a copied (relocatable or venv) interpreter finds its library beside its
        # own path, so a link to it from another folder cannot start ("No module named 'encodings'").
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        python.chmod(0o755)
        script = Path(__file__).resolve().parents[1] / "macos-linux/uninstall_desktop.sh"
        result = subprocess.run(["sh", str(script)], cwd=self.home.parent, text=True,
                                input="uninstall\n", capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.app.exists())
        self.assertTrue(self.chat.exists())
