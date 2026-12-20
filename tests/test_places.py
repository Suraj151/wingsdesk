import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk import places as p


class Profile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / ".wingsdesk"
        self.stage = self.home / ".moving-test"
        self.marker = self.home / "installed.json"
        for part in p.PARTS:
            (self.stage / part).mkdir(parents=True)
        (self.stage / "config/config.toml").write_text("[server]")
        (self.stage / "data/chat").write_text("history")

    def publish(self):
        p.publish(self.home, self.home.parent / "old", self.stage)

    def test_switch(self):
        self.publish()
        self.assertFalse(p.activate(self.home))
        self.assertFalse(p.activate(self.home))
        self.assertEqual((self.home / "data/chat").read_text(), "history")

    def test_reconstruct(self):
        self.publish()
        original = self.marker.read_bytes()
        p.activate(self.home)
        for damage in (None, b"{", b"[]", b""):
            if damage is None:
                self.marker.unlink()
            else:
                self.marker.write_bytes(damage)
            self.assertTrue(p.activate(self.home))
            self.assertEqual(self.marker.read_bytes(), original)

    def test_damaged_before_first_use(self):
        self.publish()
        self.marker.write_text("{")
        with self.assertRaises(p.RecoveryRequired):
            p.activate(self.home)
        self.assertFalse((self.home / "data" / p.USED).exists())

    def test_missing_or_mixed(self):
        self.publish()
        p.activate(self.home)
        for part in p.PARTS:
            path = self.home / part
            saved = path.rename(self.home / "saved")
            with self.assertRaises(p.RecoveryRequired):
                p.activate(self.home)
            self.assertFalse(path.exists())
            saved.rename(path)
            stamp = path / p.ID
            original = stamp.read_bytes()
            p._write(stamp, dict(p._read(stamp), source=str(self.stage)))
            with self.assertRaises(p.RecoveryRequired):
                p.activate(self.home)
            stamp.write_bytes(original)

    def test_link(self):
        self.publish()
        p.activate(self.home)
        self.marker.rename(self.home / "real")
        self.marker.symlink_to(self.home / "real")
        with self.assertRaises(p.RecoveryRequired):
            p.activate(self.home)

    def test_occupied(self):
        (self.home / "data").mkdir()
        self.assertEqual(p.inspect_profile(self.home)[0], "occupied")
        with self.assertRaises(p.RecoveryRequired):
            self.publish()

    def test_interrupt(self):
        rename = Path.rename
        for index in range(len(p.PARTS) + 1):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as tmp:
                home = Path(tmp)
                stage = home / ".moving"
                import shutil
                shutil.copytree(self.stage, stage)
                def stop(path, target):
                    if target.name == p.PARTS[index]:
                        raise InterruptedError
                    return rename(path, target)
                if index == len(p.PARTS):
                    replace = p.os.replace
                    def fail(src, dst):
                        if dst.name == "installed.json":
                            raise InterruptedError
                        return replace(src, dst)
                    change = patch.object(p.os, "replace", side_effect=fail)
                else:
                    change = patch.object(Path, "rename", stop)
                with change, self.assertRaises(InterruptedError):
                    p.publish(home, self.home, stage)
                self.assertEqual(p.inspect_profile(home)[0], "interrupted" if index else "legacy")
                self.assertFalse((home / "installed.json").exists())
