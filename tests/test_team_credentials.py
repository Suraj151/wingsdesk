import errno
import os
from pathlib import Path
import stat
import struct
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.team.credentials import CredentialStore


@unittest.skipUnless(os.name == "posix", "POSIX file permissions")
class CredentialTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = patch.dict(os.environ, HOME=temp.name)
        home.start()
        self.addCleanup(home.stop)
        self.store = CredentialStore("/private/project")

    def test_scope_and_permissions(self):
        self.assertIsNone(self.store.read())
        self.assertFalse(self.store.path.parent.exists())
        self.store.save("https://team", "secret")
        path = self.store.path
        self.assertTrue(path.is_relative_to(Path.home()))
        self.assertNotIn("project", path.name)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertIsNone(CredentialStore("/private/other").read())
        self.assertEqual(CredentialStore("/private/project").read(),
                         {"url": "https://team", "token": "secret"})
        self.store.clear()
        self.store.clear()
        self.assertIsNone(self.store.read())

    def test_folders_writable_for_the_own_private_group(self):
        """Ubuntu makes new folders 0775 for a group that only this person is in."""
        state = Path.home() / ".local" / "state"
        state.mkdir(parents=True)
        for folder in (Path.home(), state.parent, state):
            folder.chmod(0o775)
        with patch("wingsdesk.team.credentials._own_group", return_value=False), self.assertRaises(PermissionError):
            self.store.save("https://team", "secret")
        with patch("wingsdesk.team.credentials._own_group", return_value=True):
            self.store.save("https://team", "secret")
            self.assertEqual(self.store.read()["token"], "secret")
            state.chmod(0o777)  # anyone may write here
            with self.assertRaises(PermissionError):
                self.store.read()

    @unittest.skipUnless(hasattr(os, "setxattr"), "Linux access lists")
    def test_a_folder_with_an_access_list_is_refused(self):
        """Its mode looks the same, 0775, but somebody outside the group may write as well."""
        state = Path.home() / ".local" / "state"
        state.mkdir(parents=True)
        for folder in (state.parent, state):
            folder.chmod(0o775)
        nobody = 0xffffffff
        for tag in (2, 8):  # one more person, one more group
            listed = sorted([(1, 7, nobody), (4, 5, nobody), (tag, 7, 54321), (0x10, 7, nobody), (0x20, 5, nobody)])
            entries = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in listed)
            for folder in (state.parent, state):
                with self.subTest(tag=tag, folder=folder.name), patch("wingsdesk.team.credentials._own_group", return_value=True):
                    self.store.save("https://team", "secret")
                    try:
                        os.setxattr(folder, "system.posix_acl_access", entries)
                    except OSError as exc:
                        if exc.errno == errno.ENOTSUP:
                            self.skipTest("This disk has no access lists")
                        raise
                    self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o775)
                    for act in (self.store.read, lambda: self.store.save("https://team", "new")):
                        with self.assertRaises(PermissionError):
                            act()
                    os.removexattr(folder, "system.posix_acl_access")
                    self.assertEqual(self.store.read()["token"], "secret")

    def test_an_access_list_that_cannot_be_looked_up_is_refused(self):
        state = Path.home() / ".local" / "state"
        state.mkdir(parents=True)
        state.parent.chmod(0o775)
        with patch("wingsdesk.team.credentials._own_group", return_value=True):
            for code in (errno.ENOTSUP, errno.EACCES, errno.EIO):
                with self.subTest(code=code), patch("wingsdesk.team.credentials.os.getxattr", create=True, side_effect=OSError(code, "")), \
                        self.assertRaises(PermissionError):
                    self.store.save("https://team", "secret")
            with patch("wingsdesk.team.credentials.os.getxattr", create=True, side_effect=AttributeError), self.assertRaises(PermissionError):
                self.store.save("https://team", "secret")

    def test_a_group_with_others_in_it_is_not_private(self):
        from types import SimpleNamespace as N
        from wingsdesk.team.credentials import _own_group
        me = N(pw_gid=7, pw_name="asha", pw_uid=os.getuid())
        for name, members, people, good in (("asha", [], [me], True), ("asha", ["asha"], [me], True), ("asha", ["ben"], [me], False),
                                            ("staff", [], [me], False), ("asha", [], [me, N(pw_gid=7, pw_name="ben", pw_uid=-5)], False)):
            with patch("pwd.getpwuid", return_value=me), patch("pwd.getpwall", return_value=people), \
                    patch("grp.getgrgid", return_value=N(gr_name=name, gr_mem=members)):
                self.assertIs(_own_group(7), good, (name, members))
        self.assertFalse(_own_group(8) if os.getgid() != 8 else False)

    def test_replace_failure_keeps_previous(self):
        self.store.save("https://team", "first")
        with patch("wingsdesk.team.credentials.os.replace", side_effect=OSError):
            with self.assertRaises(OSError):
                self.store.save("https://team", "second")
        self.assertEqual(self.store.read()["token"], "first")
        self.assertEqual(list(self.store.path.parent.iterdir()), [self.store.path])

    def test_invalid_and_public_files(self):
        self.store.save("https://team", "first")
        path = self.store.path
        path.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.store.read()
        path.chmod(0o600)
        for data in ("[", "{}", "[]", '{"url":"abc","token":null}'):
            path.write_text(data)
            with self.assertRaises(OSError):
                self.store.read()
        path.parent.chmod(0o755)
        with self.assertRaises(PermissionError):
            self.store.save("https://team", "second")

    def test_link_refused(self):
        path = self.store.path
        self.store.save("https://team", "initial")
        self.store.clear()
        target = Path.home() / "other"
        target.write_text("private")
        path.symlink_to(target)
        with self.assertRaises(OSError):
            self.store.read()
        self.store.clear()
        self.assertEqual(target.read_text(), "private")
        path.parent.rmdir()
        path.parent.symlink_to(Path.home())
        with self.assertRaises(PermissionError):
            self.store.save("https://team", "secret")

    def test_unsupported(self):
        with patch("wingsdesk.team.credentials.os.name", "nt"):
            with self.assertRaises(OSError):
                self.store.save("https://team", "secret")
