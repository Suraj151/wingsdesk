"""Minimal repros for pre-existing WingsDesk bugs found during desktop QA."""
import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk.server.registry import RuntimeRegistry  # noqa: E402


class RenameChain(unittest.TestCase):
    def test_reclaim_restarts_crash_timeout_once(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder:
            reg = RuntimeRegistry(folder)
            reg.seed({"codex": {"label": "Codex", "color": "#336699"}})
            agent = reg.register("codex")
            reg.deregister(agent["name"], reclaimable=True)
            wake = agent["registered_at"] + 60
            with patch("wingsdesk.server.registry.time.time", return_value=wake):
                reg.resolve_token(agent["token"])
            self.assertEqual(reg.get_all()[agent["name"]]["registered_at"], wake)
            self.assertEqual(reg.resolve_token(agent["token"])["registered_at"], wake)

    def test_slot1_rename_then_rename_back_makes_cycle(self):
        reg = RuntimeRegistry(tempfile.mkdtemp(prefix="acqa-reg-"))
        reg.seed({"claude": {"label": "Claude", "color": "#da7756"}})
        reg.register("claude")            # claude
        reg.register("claude")            # claude -> claude-1, new claude-2
        reg.deregister("claude-2")        # claude-1 -> claude (rename back)
        self.assertTrue(reg.is_registered("claude"))
        # A wrapper that still thinks it is "claude-1" must be redirected to "claude".
        self.assertEqual(reg.resolve_name("claude-1"), "claude",
                         f"renames={reg._renames}")


if __name__ == "__main__":
    unittest.main()
