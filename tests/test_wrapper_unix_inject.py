"""Exercise real child-process timeouts without hanging a real tmux server."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

from wingsdesk.agents import wrapper_unix


@unittest.skipIf(sys.platform == 'win32', 'Unix executable fixture')
class InjectTimeoutTests(unittest.TestCase):
    def test_stuck_delivery_and_cleanup_return_without_retyping(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            calls = root / 'calls'
            executable = root / 'tmux'
            executable.write_text(
                '#!' + sys.executable + '\n'
                'import os, sys, time\n'
                'verb = sys.argv[1]\n'
                'with open(os.environ["TEST_TMUX_CALLS"], "a") as f: f.write(verb + "\\n")\n'
                'if verb == os.environ["TEST_TMUX_STALL"]: time.sleep(30)\n'
                'if verb == "display-message": print("%7")\n'
                'if verb == "paste-buffer" and os.environ["TEST_TMUX_STALL"] == "delete-buffer": sys.exit(1)\n'
            )
            executable.chmod(0o755)
            for stalled in ['display-message', 'load-buffer', 'paste-buffer', 'send-keys', 'delete-buffer']:
                with self.subTest(stalled=stalled):
                    calls.write_text('')
                    env = {'PATH': str(root) + os.pathsep + os.environ.get('PATH', ''),
                           'TEST_TMUX_CALLS': str(calls), 'TEST_TMUX_STALL': stalled}
                    with mock.patch.dict(os.environ, env), mock.patch.object(wrapper_unix, 'TMUX_COMMAND_TIMEOUT', .2):
                        start = time.monotonic()
                        ok = wrapper_unix.inject('short test', tmux_session='test', delay=0)
                        elapsed = time.monotonic() - start
                    verbs = calls.read_text().splitlines()
                    self.assertIs(ok, False)
                    self.assertLess(elapsed, 3, 'a child-process hang must be bounded')
                    self.assertLessEqual(verbs.count('paste-buffer'), 1, 'do not retry a possibly delivered paste')
                    self.assertLessEqual(verbs.count('send-keys'), 1, 'do not repeat Enter')
                    if stalled != 'send-keys':
                        self.assertNotIn('send-keys', verbs, 'no Enter after an earlier failure')


class ShownTests(unittest.TestCase):
    """Enter follows as soon as the CLI shows the pasted text, and never later than before."""
    text = "use mcp to read #general - take appropriate action and respond"

    def wait(self, screens, before=0, longest=1.0):
        screens, now, seen = iter(screens), [0.0], []

        def look(pane):
            seen.append(pane)
            screen = next(screens)
            return screen and "".join(screen.split())
        with mock.patch.object(wrapper_unix, "_screen", side_effect=look), \
                mock.patch.object(wrapper_unix.time, "monotonic", side_effect=lambda: now[0]), \
                mock.patch.object(wrapper_unix.time, "sleep", side_effect=lambda s: now.__setitem__(0, now[0] + s)):
            wrapper_unix._wait_until_shown("%8", self.text, before, longest)
        return round(now[0], 2)

    def test_shown_text(self):
        wrapped = self.text[:30] + "\n  " + self.text[30:]
        self.assertEqual(self.wait(["", "> use mcp", "> " + wrapped]), .12)

    def test_note_for_a_long_paste(self):
        self.assertEqual(self.wait(["> [Pasted text #1 +20 lines]"]), .06)
        self.assertEqual(self.wait(["> [Pasted Content 6101 chars]"]), .06)

    def test_the_same_request_higher_up_does_not_count(self):
        old = "> " + self.text + "\ndone\n> "
        self.assertEqual(self.wait([old, old, old + self.text], before=1), .12)

    def test_a_cli_that_does_not_show_it_gets_the_full_time(self):
        self.assertAlmostEqual(self.wait(["> "] * 50), 1.0, delta=.04)

    def test_gone_pane(self):
        self.assertEqual(self.wait([None]), .03)

    def test_a_longer_delay_chosen_for_an_agent_is_kept(self):
        with mock.patch.multiple(wrapper_unix, _pane_id=lambda s: "%8", _wait_until_shown=mock.Mock(side_effect=AssertionError)), \
                mock.patch.object(wrapper_unix.subprocess, "run", return_value=mock.Mock(returncode=0)), \
                mock.patch.object(wrapper_unix.time, "sleep") as sleep:
            self.assertTrue(wrapper_unix.inject("short", tmux_session="room", delay=1.0))
        sleep.assert_called_once_with(1.0)


class CodexQuestionTests(unittest.TestCase):
    """Enter on an open Codex question would answer it for the owner."""
    owner = b"123 $4 %8 901"
    ready = "\u203a Ask Codex\n  99% context left"
    question = ("Would you like to run the following command?\n  $ make test\n"
                "\u203a 1. Yes, proceed (y)\n  2. No, and tell Codex what to do differently (esc)\n"
                "Press enter to confirm or esc to cancel")
    wrapped = "Allow this tool?\n\u203a 1. Allow\n  2. Cancel\nPress enter to\nconfirm or esc\nto cancel"
    limit = "\u25a0 You\u2019ve hit your usage limit. Try later.\n\n\u203a Explain this code\n  99% context left"

    def simulate(self, *screens, stop=None):
        events, pending = [], iter(screens)

        def tmux(argv, **kwargs):
            if argv[1] == "capture-pane":
                screen = next(pending)
                events.append(screen)
                return wrapper_unix.subprocess.CompletedProcess(argv, 0, screen.encode())
            events.append(argv[1])
            return wrapper_unix.subprocess.CompletedProcess(argv, 0, b"")

        with mock.patch.object(wrapper_unix, "_owned_pane", return_value="%8"), \
                mock.patch.object(wrapper_unix.subprocess, "run", side_effect=tmux), \
                mock.patch.multiple(wrapper_unix, _screen=lambda pane: "", _wait_until_shown=mock.Mock()), \
                mock.patch.object(wrapper_unix.time, "sleep"):
            ok = wrapper_unix.inject("mention", tmux_session="room", identity=self.owner,
                                     wait_for_input=lambda: wrapper_unix._wait_for_model_choice(self.owner, stop))
        return ok, events

    def test_question_open_before_paste(self):
        for question in (self.question, self.wrapped):
            ok, events = self.simulate(question, question, self.ready, self.ready)
            self.assertTrue(ok)
            self.assertEqual(events, ["load-buffer", question, question, self.ready, "paste-buffer",
                                      self.ready, "send-keys"])

    def test_question_appears_between_paste_and_enter(self):
        ok, events = self.simulate(self.ready, self.question, self.ready)
        self.assertTrue(ok)
        self.assertEqual(events, ["load-buffer", self.ready, "paste-buffer", self.question,
                                  self.ready, "send-keys"])

    def test_agent_stopped_while_asking_never_confirms(self):
        ok, events = self.simulate(self.ready, self.question, stop=mock.Mock(side_effect=[False, False, False, True]))
        self.assertFalse(ok)
        self.assertNotIn("send-keys", events)

    def test_usage_limit_and_answered_question_do_not_hold_the_queue(self):
        for screen in (self.limit, self.question + "\n\u2022 Ran make test\n" + self.ready):
            ok, events = self.simulate(screen, screen)
            self.assertTrue(ok)
            self.assertEqual(events[-1], "send-keys")

    def test_run_agent_uses_the_guard_for_codex(self):
        seen = {}

        def start(deliver):
            with mock.patch.object(wrapper_unix, "inject", side_effect=lambda text, **kw: seen.update(kw) or True):
                deliver("mention")
            raise KeyboardInterrupt

        created = wrapper_unix.subprocess.CompletedProcess([], 0, self.owner)
        with mock.patch.object(wrapper_unix, "_check_tmux"), \
                mock.patch.object(wrapper_unix, "_survive_terminal_close"), \
                mock.patch.object(wrapper_unix, "_owned_pane", return_value="%8"), \
                mock.patch.object(wrapper_unix.subprocess, "run", return_value=created), \
                mock.patch("builtins.print"):
            try:
                wrapper_unix.run_agent("codex", [], ".", {}, None, "codex", True, start)
            except KeyboardInterrupt:
                pass
        with mock.patch.object(wrapper_unix, "_wait_for_model_choice", return_value=False) as guard:
            self.assertFalse(seen["wait_for_input"]())
        guard.assert_called_once()


class ClaudeMenuTests(unittest.TestCase):
    owner = b"123 $4 %8 901"
    ready = "❯ "
    menu = "Pick an option\n❯ 1. Choice\nEnter to confirm · Esc to cancel"
    approval = "Do you want to proceed?\n❯ 1. Yes\n  2. No"

    def simulate(self, screens, stop=None):
        events = []
        pending = iter(screens)

        def tmux(argv, **kwargs):
            verb = argv[1]
            if verb == "capture-pane":
                screen = next(pending)
                events.append(screen)
                return wrapper_unix.subprocess.CompletedProcess(argv, 0, screen.encode())
            events.append(verb)
            return wrapper_unix.subprocess.CompletedProcess(argv, 0, b"")

        def guard():
            return wrapper_unix._wait_for_claude_input(self.owner, stop)

        with mock.patch.object(wrapper_unix, "_owned_pane", return_value="%8"), \
                mock.patch.object(wrapper_unix.subprocess, "run", side_effect=tmux), \
                mock.patch.multiple(wrapper_unix, _screen=lambda pane: "", _wait_until_shown=mock.Mock()), \
                mock.patch.object(wrapper_unix.time, "sleep"):
            ok = wrapper_unix.inject("mention", tmux_session="room", identity=self.owner,
                                     wait_for_input=guard)
        return ok, events

    def test_permission_before_paste_and_confirmation_before_enter(self):
        ok, events = self.simulate([self.approval, self.ready, self.menu, self.menu, self.ready])
        self.assertTrue(ok)
        self.assertEqual(events, ["load-buffer", self.approval, self.ready, "paste-buffer",
                                  self.menu, self.menu, self.ready, "send-keys"])

    def test_account_prompt_before_paste(self):
        with mock.patch("wingsdesk.approvals.requests.parse_prompt", side_effect=["account", None, None]):
            ok, events = self.simulate(["account", self.ready, self.ready])
        self.assertTrue(ok)
        self.assertEqual(events[:4], ["load-buffer", "account", self.ready, "paste-buffer"])

    def test_stop_while_menu_open_after_paste_never_confirms(self):
        stop = mock.Mock(side_effect=[False, False, False, True])
        ok, events = self.simulate([self.ready, self.menu], stop)
        self.assertFalse(ok)
        self.assertEqual(events, ["load-buffer", self.ready, "paste-buffer", self.menu])

    def test_empty_capture_does_not_submit(self):
        ok, events = self.simulate([self.ready, ""])
        self.assertFalse(ok)
        self.assertNotIn("send-keys", events)
