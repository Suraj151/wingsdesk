import unittest
from unittest.mock import patch
from tests import test_changes
from wingsdesk.server import changes


class ReviewTests(unittest.TestCase):
    def test_lines(self):
        data = "--- a\n+++ b\n@@ -4,4 +4,4 @@ func\n a\n--- old\n+++ new\n b\n-c\n+d\n@@ -12 +12,0 @@\n-x\n"
        edits, limited = changes._review(data)
        self.assertFalse(limited)
        self.assertEqual(edits[0], dict(row=5, section="func", old=5, new=5, removed=1, added=1))
        self.assertEqual(edits[1]["new"], 7)
        self.assertIsNone(edits[2]["new"])
        self.assertEqual(edits[2]["old"], 12)

    def test_bound(self):
        edits, limited = changes._review("@@ -0,0 +1 @@\n" + "+a\n b\n" * 1001)
        self.assertTrue(limited)
        self.assertEqual(len(edits), 1000)

    def test_snapshot(self):
        fixture = test_changes.ChangesTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        file = fixture.root / "example"
        file.write_bytes(b"a")
        first = fixture.read("example")
        self.assertEqual(first["edits"][0]["new"], 1)
        self.assertIsNone(first["edits"][0]["old"])
        self.assertTrue(first["fingerprint"])
        self.assertEqual(first, fixture.read("example"))
        file.write_bytes(b"b")
        self.assertNotEqual(first["fingerprint"], fixture.read("example")["fingerprint"])
        with patch.object(changes, "DIFF_LIMIT", 10):
            self.assertIsNone(fixture.read("example")["fingerprint"])
        file.write_bytes(b"\x00b")
        self.assertIsNone(fixture.read("example")["fingerprint"])
