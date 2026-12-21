import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from wingsdesk.desktop import compact


class CompactTests(unittest.TestCase):
    def run_pane(self, frames, provider="codex"):
        sent = []
        frames = iter(frames)
        def run(cmd, **kwargs):
            if cmd[1] == "display-message":
                return Mock(stdout=next(frames).encode())
            if cmd[1] == "capture-pane":
                return Mock(stdout=next(frames).encode())
            sent.append(cmd[-1])
            return Mock(stdout=b"")
        with patch("wingsdesk.agents.wrapper_unix._owned_pane", return_value="%4"), patch.object(
                compact.subprocess, "run", run), patch.object(compact.time, "sleep"):
            return compact.compact_pane(b"1 $2 %4 5", provider), sent

    def test_confirmed(self):
        for provider, marker in (("codex", "›"), ("claude", "❯")):
            frames = [f"2 0 0 0 {provider}", marker] * 2
            frames.extend([f"10 0 0 0 {provider}", marker + " /compact"])
            self.assertEqual(self.run_pane(frames, provider), ("sent", ["End", "/compact", "Enter"]))

    def test_claude_named_after_its_version(self):
        frames = ["2 0 0 0 2.1.353", "❯"] * 2 + ["10 0 0 0 2.1.353", "❯ /compact"]
        for ours, expected in ((True, ("sent", ["End", "/compact", "Enter"])), (False, ("busy", []))):
            with patch("wingsdesk.agents.claude_command.is_claude_command", return_value=ours) as check:
                self.assertEqual(self.run_pane(frames, "claude"), expected)
            check.assert_called_with("2.1.353", 5)
        self.assertEqual(self.run_pane(["2 0 0 0 2.1.353"], "codex"), ("busy", []))

    def test_refuse(self):
        for frames in [["2 0 0 0 bash"], ["2 0 1 0 codex"],
                       ["2 0 0 0 codex", "›\nEnter to select"], ["5 0 0 0 codex", "› abc"]]:
            self.assertEqual(self.run_pane(frames), ("busy", []))
        self.assertEqual(self.run_pane(["2 0 0 0 codex", "› abc", "5 0 0 0 codex", "› abc"]),
                         ("busy", ["End"]))
        frames = ["2 0 0 0 codex", "›"] * 2 + ["11 0 0 0 codex", "› /compactx"]
        self.assertEqual(self.run_pane(frames), ("unconfirmed", ["End", "/compact"]))

    def test_ticket(self):
        with tempfile.TemporaryDirectory() as folder:
            ticket = Path(folder) / "agent.sessions"
            ticket.write_text("a"*32)
            callback = Mock(return_value="sent")
            for nonce in ("b", "a"):
                ticket.with_suffix(".compact").write_text(nonce*32 + ":" + "c"*32)
                compact.consume(ticket, callback)
            callback.assert_called_once_with()
            self.assertEqual(ticket.with_suffix("." + "c"*32).read_text(), "sent")
