import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from wingsdesk.approvals import claude_live_permissions as clp

CYCLE = ["manual", "acceptEdits", "plan", "auto"]
LABEL = dict(clp._LABELS)
GLYPH = {"manual": "⏸", "acceptEdits": "⏵⏵", "plan": "⏸", "auto": "⏵⏵", "bypassPermissions": "⏵⏵"}


class FakePane:
    """A Claude pane: Shift+Tab steps through `cycle`; extra lines can be shown above the status."""

    def __init__(self, start="manual", cycle=CYCLE, extra="", working=False, command="claude"):
        self.cycle, self.mode, self.extra, self.working, self.command = list(cycle), start, extra, working, command
        self.keys = []

    def screen(self):
        status = f"  {GLYPH[self.mode]} {LABEL[self.mode]} (shift+tab to cycle)"
        if self.working:
            status += " · esc to interrupt"
        return "\n".join(["some output", self.extra, "❯ ", "─" * 40, status, ""])

    def tmux(self, *args):
        if args[0] == "display-message":
            return f"0 0 {self.command}\n"
        if args[0] == "capture-pane":
            return self.screen()
        if args[0] == "send-keys":
            key = args[-1]
            self.keys.append(key)
            if key == "BTab":
                i = self.cycle.index(self.mode)
                self.mode = self.cycle[(i + 1) % len(self.cycle)]
            return ""
        raise AssertionError(args)


def run(pane, mode, **kw):
    approvals = types.SimpleNamespace(parse_prompt=lambda provider, screen: None)
    wrapper = types.SimpleNamespace(_owned_pane=lambda identity: "%1" if identity else None)
    with mock.patch("wingsdesk.approvals.requests", approvals, create=True), mock.patch("wingsdesk.agents.wrapper_unix", wrapper, create=True), mock.patch.dict(sys.modules, {"wingsdesk.approvals.requests": approvals, "wingsdesk.agents.wrapper_unix": wrapper}), \
            mock.patch.object(clp, "_tmux", pane.tmux), mock.patch.object(clp, "_WAIT", .3), \
            mock.patch.object(clp.time, "sleep", lambda s: None):
        return clp.apply_mode(b"1 $1 %1 2", mode, **kw)


class ApplyMode(unittest.TestCase):
    def test_reaches_each_mode_with_shift_tab_only(self):
        for target in CYCLE[1:]:
            pane = FakePane()
            self.assertEqual(run(pane, target), "sent", target)
            self.assertEqual(pane.mode, target)
            self.assertEqual(set(pane.keys), {"BTab"})
            self.assertEqual(len(pane.keys), CYCLE.index(target))

    def test_claude_named_after_its_version(self):
        for ours, expected in ((True, "sent"), (False, "unavailable")):
            pane = FakePane(command="2.1.353")
            with mock.patch("wingsdesk.agents.claude_command.is_claude_command", return_value=ours) as check:
                self.assertEqual(run(pane, "plan"), expected)
            check.assert_called_with("2.1.353", 2)
            self.assertEqual(bool(pane.keys), ours)

    def test_current_mode_is_a_no_op(self):
        pane = FakePane(start="plan")
        self.assertEqual(run(pane, "plan"), "sent")
        self.assertEqual(pane.keys, [])

    def test_bypass_unavailable_on_standard_launch_and_mode_restored(self):
        pane = FakePane(start="acceptEdits")
        self.assertEqual(run(pane, "bypassPermissions", confirmed=True), "unavailable")
        self.assertEqual(pane.mode, "acceptEdits")

    def test_bypass_needs_confirmation_first(self):
        pane = FakePane(cycle=CYCLE + ["bypassPermissions"])
        self.assertEqual(run(pane, "bypassPermissions"), "confirm")
        self.assertEqual(pane.keys, [])
        self.assertEqual(run(pane, "bypassPermissions", confirmed=True), "sent")
        self.assertEqual(pane.mode, "bypassPermissions")

    def test_never_acts_on_an_open_menu_or_prompt(self):
        for extra in ("Do you want to proceed?", "❯ 1. Yes", "enter to confirm · esc to cancel"):
            pane = FakePane(extra=extra)
            self.assertEqual(run(pane, "plan"), "busy", extra)
            self.assertEqual(pane.keys, [])

    def test_waits_while_claude_is_working(self):
        pane = FakePane(working=True)
        self.assertEqual(run(pane, "plan"), "busy")
        self.assertEqual(pane.keys, [])

    def test_unknown_mode_or_pane_fails_closed(self):
        self.assertEqual(run(FakePane(), "dontAsk"), "unavailable")
        self.assertEqual(run(FakePane(command="bash"), "plan"), "unavailable")
        pane = FakePane()
        approvals = types.SimpleNamespace(parse_prompt=lambda p, s: None)
        wrapper = types.SimpleNamespace(_owned_pane=lambda identity: None)
        with mock.patch("wingsdesk.approvals.requests", approvals, create=True), mock.patch("wingsdesk.agents.wrapper_unix", wrapper, create=True), mock.patch.dict(sys.modules, {"wingsdesk.approvals.requests": approvals, "wingsdesk.agents.wrapper_unix": wrapper}), \
                mock.patch.object(clp, "_tmux", pane.tmux):
            self.assertEqual(clp.apply_mode(b"x", "plan"), "unavailable")
        self.assertEqual(pane.keys, [])

    def test_label_that_does_not_change_is_unconfirmed(self):
        pane = FakePane()
        pane.cycle = ["manual"]
        self.assertEqual(run(pane, "plan"), "unconfirmed")
        self.assertEqual(pane.keys, ["BTab"])

    def test_current_mode_reads_status_line(self):
        self.assertEqual(clp.current_mode("x\n  ⏵⏵ auto mode on · 1 shell"), "auto")
        self.assertIsNone(clp.current_mode("no status here"))


if __name__ == "__main__":
    unittest.main()
