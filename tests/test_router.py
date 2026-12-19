import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wingsdesk.server.router import Router


class RouterMentionTests(unittest.TestCase):
    def test_hyphenated_agent_name_is_parsed_as_full_mention(self):
        router = Router(["telegram-bridge"], default_mention="none")

        self.assertEqual(
            set(router.parse_mentions("please ask @telegram-bridge to check")),
            {"telegram-bridge"},
        )

    def test_shorter_agent_name_does_not_match_prefix_of_hyphenated_unknown(self):
        router = Router(["telegram"], default_mention="none")

        self.assertEqual(router.parse_mentions("@telegram-bridge check"), [])
        self.assertEqual(router.get_targets("ben", "@telegram-bridge check"), [])

    def test_longest_hyphenated_name_wins_when_prefix_agent_also_exists(self):
        router = Router(["telegram", "telegram-bridge"], default_mention="none")

        self.assertEqual(
            set(router.parse_mentions("@telegram-bridge check")),
            {"telegram-bridge"},
        )

    def test_unknown_exact_handle_still_does_not_route(self):
        router = Router(["telegram-bridge"], default_mention="none")

        self.assertEqual(router.parse_mentions("@telegram-bot check"), [])
        self.assertEqual(router.get_targets("ben", "@telegram-bot check"), [])


    def test_shared_agent_names(self):
        router = Router(["claude", "codex", "codex-2", "asha"], default_mention="all")
        for text in ("@asha/claude", "@suraj/missing", "@suraj/all", "@suraj/both",
                     "@suraj/claude/test", "@all/claude"):
            self.assertEqual(router.get_targets("user", text, "room", owner="suraj"), [], text)
        self.assertEqual(sorted(router.get_targets("user", "@claude/@codex-2 hi", "room", owner="suraj")), ["claude", "codex-2"])
        self.assertEqual(router.get_targets("user", "@SuRaj/CODEX-2!", "room", owner="Suraj"), ["codex-2"])
        self.assertEqual(router.get_targets("user", "@asha/claude @codex", "room", owner="Suraj"), ["codex"])
        self.assertEqual(router.get_targets("claude", "@suraj/codex", "room", owner="suraj"), ["codex"])
        self.assertEqual(router.get_targets("claude", "@suraj/claude", "room", owner="suraj"), [])

    def test_a_channel_that_is_not_shared_keeps_its_rules(self):
        router = Router(["claude", "codex"], default_mention="codex")
        self.assertEqual(sorted(router.get_targets("user", "@claude/@codex hi")), ["claude", "codex"])
        self.assertEqual(router.get_targets("user", "@claude/codex hi"), ["claude"])
        self.assertEqual(router.get_targets("user", "install @types/node"), ["codex"])

    def test_qualified_tags_use_exact_running_instance(self):
        router = Router(["claude", "claude-1"], default_mention="all", online_checker=lambda: {"claude-1"})
        self.assertEqual(router.human_targets("@maya/claude", owner="Maya"), [])
        self.assertEqual(router.human_targets("@maya/claude-1", owner="Maya"), ["claude-1"])
        self.assertEqual(router.human_targets("@claude", owner="Maya"), ["claude"])


if __name__ == "__main__":
    unittest.main()
