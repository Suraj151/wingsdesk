import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wingsdesk.agents import claude_launch as cl

MCP = ["--mcp-config", "/tmp/x/mcp.json", "--strict-mcp-config", "--append-system-prompt", "be brief"]


class ClaudeLaunchTests(unittest.TestCase):
    def test_tuples_include_default(self):
        self.assertIsInstance(cl.MODELS, tuple)
        self.assertIsInstance(cl.MODES, tuple)
        self.assertEqual(cl.MODELS[0], "default")
        self.assertEqual(cl.MODES[0], "default")

    def test_sets_model_and_mode_and_keeps_mcp_args_in_order(self):
        out = cl.apply(MCP, "claude-opus-5-5", "plan")
        self.assertEqual(out[: len(MCP)], MCP)
        self.assertEqual(out[len(MCP):], ["--model", "claude-opus-5-5", "--permission-mode", "plan"])

    def test_default_removes_flags(self):
        args = ["--model", "sonnet", *MCP, "--permission-mode=auto"]
        self.assertEqual(cl.apply(args, "default", "default"), MCP)

    def test_replaces_both_flag_spellings(self):
        args = ["--model=haiku", *MCP, "--permission-mode", "auto"]
        self.assertEqual(cl.apply(args, "opus", "acceptEdits"), [*MCP, "--model", "opus", "--permission-mode", "acceptEdits"])

    def test_does_not_mutate_input(self):
        args = list(MCP)
        cl.apply(args, "opus", "plan")
        self.assertEqual(args, MCP)

    def test_rejects_unknown_values(self):
        for model, mode in (("gpt-x", "plan"), ("opus", "bypassPermissions"), ("opus", "dontAsk"),
                            ("opus; rm -rf /", "plan"), ("", "plan"), ("opus", "")):
            with self.assertRaises(ValueError):
                cl.apply(MCP, model, mode)

    def test_never_offers_unchecked_modes(self):
        self.assertNotIn("bypassPermissions", cl.MODES)
        self.assertNotIn("dontAsk", cl.MODES)

    def test_rejects_bad_args(self):
        with self.assertRaises(ValueError):
            cl.apply("--model opus", "opus", "plan")
        with self.assertRaises(ValueError):
            cl.apply(["--model"], "opus", "plan")
        with self.assertRaises(ValueError):
            cl.apply([1, 2], "opus", "plan")

    def test_values_that_look_like_flags_are_preserved(self):
        # A prompt value equal to an owned flag name belongs to its own option.
        args = ["--append-system-prompt", "use --model carefully"]
        self.assertEqual(cl.apply(args, "default", "default"), args)


if __name__ == "__main__":
    unittest.main()
