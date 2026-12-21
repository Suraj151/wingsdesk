"""Renaming the app must not switch off approvals that are already set up."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk import former_name
from wingsdesk.approvals import setup


class PolicyRename(unittest.TestCase):
    @staticmethod
    def earlier(title):
        return (setup.POLICY.read_bytes().replace(b"org.wingsdesk.pair", former_name.POLICY.encode())
                .replace(b"WingsDesk", title))

    def test_previous_release_is_recognised_exactly(self):
        now = setup.POLICY.read_bytes()
        self.assertTrue(setup._known(setup.DEST, now))
        for title in (b"WingsDesk", former_name.TITLE.encode()):
            self.assertTrue(setup._known(setup.EARLIER, self.earlier(title)))

    def test_any_other_change_is_rejected(self):
        old = self.earlier(former_name.TITLE.encode())
        for bad in (old.replace(b"auth_admin", b"yes"), old.replace(b">no<", b">yes<"), old + b" ", b""):
            self.assertNotIn(bad, (old,))
            self.assertFalse(setup._known(setup.EARLIER, bad))
            self.assertFalse(setup._known(setup.DEST, bad))


if __name__ == "__main__":
    unittest.main()
