import unittest
from types import SimpleNamespace

from wingsdesk.server.router import Router
from wingsdesk.sharing.mentions import agent_text, routing_tags


class SharedTags(unittest.TestCase):
    def expand(self, text):
        selection = SimpleNamespace(names=lambda room: {"codex", "claude-2", "both", "all"})
        return agent_text(SimpleNamespace(owner="Maya", selection=selection), "one", "owner", text)

    def test_exact_mentions_only(self):
        keep = "@all @both @Asha/codex @Maya/codex @codex-2 @claude @person x@codex @codex/a/b"
        result = self.expand("@CODEX, @claude-2! " + keep)
        self.assertEqual(result, "@Maya/codex, @Maya/claude-2! " + keep)
        self.assertEqual(self.expand(result), result)

    def test_literals_neither_change_nor_wake(self):
        examples = ("@all", "@codex", "@Maya/codex")
        router = Router(["claude", "codex"])
        for template in ("`{}`", "```py\n{}\n```", "~~~\n{}\n~~~", " > {}", "[{}](url)",
                         "https://example.com/{}", "test{}", "\\{}", "```\n{}"):
            for example in examples:
                raw = template.format(example)
                with self.subTest(raw=raw):
                    self.assertEqual(self.expand(raw), raw)
                    self.assertEqual(router.get_targets("claude", raw, owner="Maya"), [])

    def test_no_cross_owner_or_private_change(self):
        router = Router(["claude", "codex"])
        self.assertEqual(router.get_targets("claude", "@Asha/codex", owner="Maya"), [])
        self.assertEqual(router.get_targets("claude", self.expand("@codex"), owner="Maya"), ["codex"])
        self.assertEqual(router.get_targets("claude", "@codex"), ["codex"])
        self.assertEqual(routing_tags("> @codex\r\n@Maya/claude-2"), "@Maya/claude-2")

    def test_overflow_after_expansion(self):
        from fastapi import HTTPException
        from wingsdesk.message_limits import MESSAGE_CHARS
        raw = "@codex".ljust(MESSAGE_CHARS - len("Maya/"))
        self.assertEqual(len(self.expand(raw)), MESSAGE_CHARS)
        with self.assertRaises(HTTPException) as error:
            self.expand(raw + "!")
        self.assertEqual(error.exception.status_code, 422)

    def test_unresolved_agent_never_invokes_family(self):
        router = Router(["claude", "codex", "codex-1"])
        self.assertEqual(router.get_targets("claude", "@codex", owner="Maya"), [])
        self.assertEqual(set(router.get_targets("claude", "@all", owner="Maya")), {"codex", "codex-1"})
