"""Roles are off for this release: stored roles stay on disk, byte for byte, but never reach agents."""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wingsdesk.server import mcp_bridge


class RolesOffTest(unittest.TestCase):
    def test_flag_is_off(self):
        self.assertFalse(mcp_bridge.ROLES_ENABLED)

    def test_roles_file_untouched_through_a_whole_run(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roles.json"
            stored = b'{"claude": "Reviewer",  "codex": "Builder", "gone": "Planner"}'
            path.write_bytes(stored)
            with mock.patch.object(mcp_bridge, "_ROLES_FILE", path), mock.patch.object(mcp_bridge, "_roles", {}):
                mcp_bridge._load_roles()  # start, as run.py does
                self.assertEqual(mcp_bridge._roles, {}, "nothing is read into use")
                self.assertEqual(mcp_bridge.get_role("claude"), "")
                self.assertEqual(mcp_bridge.get_all_roles(), {})
                self.assertFalse(mcp_bridge.set_role("claude", "Builder"))
                self.assertFalse(mcp_bridge.set_role("codex", ""))
                mcp_bridge.migrate_identity("codex", "code-review")  # rename
                mcp_bridge.purge_identity("gone")  # stop / deregister
                mcp_bridge.purge_identity("claude")
                mcp_bridge._save_roles()  # any save, e.g. on quit
                self.assertEqual(path.read_bytes(), stored)
                self.assertFalse(path.with_suffix(".tmp").exists())

    def test_back_on_reads_them_again(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "roles.json"
            path.write_text('{"claude": "Reviewer"}', "utf-8")
            with mock.patch.object(mcp_bridge, "_ROLES_FILE", path), mock.patch.object(mcp_bridge, "_roles", {}), \
                    mock.patch.object(mcp_bridge, "ROLES_ENABLED", True):
                mcp_bridge._load_roles()
                self.assertEqual(mcp_bridge.get_role("claude"), "Reviewer")


if __name__ == "__main__":
    unittest.main()
