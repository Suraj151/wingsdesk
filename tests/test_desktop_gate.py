"""Desktop-only UI gate: key file, header proof, cookie and browser detection."""
import os
from pathlib import Path
import stat
import tempfile
import unittest

from wingsdesk.server import gate as g


class GateTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_key_file_is_private_fresh_and_per_port(self):
        a = g.write_key(8300, self.home)
        path = g.key_path(8300, self.home)
        self.assertRegex(a, r"^[0-9a-f]{64}$")
        self.assertEqual(path.read_text(), a)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        b = g.write_key(8300, self.home)
        self.assertNotEqual(a, b)  # new key every server start
        self.assertEqual(path.read_text(), b)
        self.assertNotEqual(g.key_path(8311, self.home), path)
        self.assertEqual([p.name for p in path.parent.iterdir()], [path.name])  # no temp files left

    def test_refuses_linked_key(self):
        path = g.key_path(8300, self.home)
        path.parent.mkdir(parents=True)
        os.symlink(self.home / "elsewhere", path)
        with self.assertRaises(RuntimeError):
            g.write_key(8300, self.home)

    def test_header_proof(self):
        key = g.write_key(8300, self.home)
        self.assertTrue(g.is_desktop({g.HEADER: key}, key))
        self.assertFalse(g.is_desktop({}, key))
        self.assertFalse(g.is_desktop({g.HEADER: key[:-1] + "0" if key[-1] != "0" else key[:-1] + "1"}, key))
        self.assertFalse(g.is_desktop({g.HEADER: ""}, ""))

    def test_cookie_is_derived_not_the_key(self):
        key = g.write_key(8300, self.home)
        value = g.cookie_value(key)
        self.assertNotEqual(value, key)
        self.assertTrue(g.has_cookie({g.COOKIE: value}, key))
        self.assertFalse(g.has_cookie({g.COOKIE: key}, key))
        self.assertFalse(g.has_cookie({}, key))

    def test_browser_detection(self):
        self.assertTrue(g.from_browser({"origin": "http://127.0.0.1:8300"}))
        self.assertTrue(g.from_browser({"sec-fetch-mode": "cors"}))
        self.assertFalse(g.from_browser({"user-agent": "Python-urllib/3.12"}))

    def test_notice_has_no_secrets(self):
        self.assertNotIn("__SESSION_TOKEN__", g.NOTICE_HTML)
        self.assertIn("desktop app", g.NOTICE_HTML)


if __name__ == "__main__":
    unittest.main()
