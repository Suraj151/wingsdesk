"""Everything the installed Claude Code (2.1.353) and Codex (0.179.0) ask or stop with. tests/screens has their real screens,
recorded with an empty home folder, a made-up key and a stand-in for the provider."""
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.agents import overview, wrapper_unix
from wingsdesk.approvals import requests, terminal_asks as asks
from wingsdesk.desktop import ui

SCREENS = {p.stem: p.read_text("utf-8") for p in (Path(__file__).parent / "screens").glob("*.txt")}
EXPECTED = {
    "claude-theme": ("question", "asks which colours to use."),
    "claude-login": ("signin", "needs you to sign in."),
    "claude-login-again": ("signin", "needs you to sign in."),
    "claude-trust": ("question", "asks whether it may trust this folder."),
    "claude-mcp": ("question", "found a new tool server (MCP) and asks whether to use it."),
    "claude-api-key": ("question", "found an API key on this computer and asks whether to use it."),
    "claude-model": ("question", "asks which model to use."),
    "claude-ask": ("question", "needs your answer."),
    "claude-nologin": ("signin", "needs you to sign in."),
    "claude-nologin-asked": ("signin", "Not logged in · Please run /login"),
    "claude-401": ("signin", "Please run /login · API Error: 401 OAuth token has expired. Please obtain a new token or refresh your existing token."),
    "claude-limit": ("limited", "You've hit your 5-hour limit · resets 11:59pm (Asia/Kolkata)"),
    "claude-bash": ("approval", "Review the requested action in Claude Code."),
    "claude-mcp-tool": ("approval", "Review the requested action in Claude Code."),
    "claude-write": ("approval", "Review the requested action in Claude Code."),
    "claude-fetch": ("approval", "Review the requested action in Claude Code."),
    "claude-ready": ("idle", None),
    "codex-login": ("signin", "needs you to sign in."),
    "codex-trust": ("question", "asks whether it may trust this folder."),
    "codex-hooks": ("question", "found new or changed hooks and asks whether they may run."),
    "codex-mcp-tool": ("question", "asks whether it may use the tool chat_send of demo."),
    "codex-command": ("approval", "Do you want to allow this?"),
    "codex-401": ("signin", "unexpected status 401 Unauthorized: OAuth token has expired. Please obtain a new token or refresh your existing "
                  "token., url: http://127.0.0.1:18911/v1/responses"),
    "codex-limit": ("limited", None),
    "codex-ready": ("idle", None),
}
MENUS = [n for n in SCREENS if n.split("-", 1)[1] not in ("ready", "limit", "401", "nologin", "nologin-asked")]


BRANCH = "── #general | Private (Branch) ─\n❯\n─────────────────\nauto mode on (shift+tab to cycle)"


class Asks(unittest.TestCase):
    def setUp(self):
        self.folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(overview, "_still", asks.Still()))

    def row(self, provider, pane, now=0, state="idle", **status):
        with patch.object(overview.approvals, "screen", return_value=pane), patch.object(overview.time, "monotonic", return_value=now), \
                patch(f"wingsdesk.agents.{provider}_overview.snapshot", return_value={"state": state} if state else {}):
            return overview.collect({"server": {"data_dir": self.folder}, "agents": {provider: {"command": provider}}},
                                    {provider: {"base": provider, "label": provider.capitalize()}},
                                    {provider: {"available": True, "label": provider.capitalize(), **status}})["agents"][0]

    def test_account_switch_branch(self):
        for pane in (BRANCH, BRANCH.replace("❯", "❯ draft"), BRANCH.replace("#general | Private", "…")):
            self.assertTrue(asks.ready("claude", pane))
            for now in (0, 10, 60):
                self.assertEqual(self.row("claude", pane, now)["state"], "idle")
        self.assertFalse(asks.ready("claude", BRANCH.split("❯")[0] + "❯ 1. Continue\n2. Cancel"))
        self.assertEqual(self.row("claude", BRANCH + "\nContinue? [y/N]")["state"], "question")
        self.assertEqual(self.row("claude", BRANCH + "\nLogin expired · Please run /login")["state"], "signin")

    def test_background_shells_are_not_a_question(self):
        """2026-12-23 09:19: an idle Claude in a named session, its finished helpers "waiting on 1 shell", read as a question."""
        rule = "─" * 80
        tasks = ("  ⏵⏵ auto mode on · 6 background tasks · ↓ to manage\n"
                 "                                        ✔ Update installed · /restart to apply\n\n  ● main\n"
                 "  ◯ general-purpose  Review and combine worker patches · waiting on 1 shell   41m 2s · ↓ 210.4k tokens\n"
                 "  ◯ general-purpose  Lane WP status texts · waiting on 1 shell   22m 5s · ↓ 98.1k tokens\n"
                 "  ◯ general-purpose  Simulator bench round · waiting on 2 shells   19m 40s · ↓ 77.0k tokens\n"
                 "  ◯ general-purpose  Find path startup race · waiting on 1 shell   12m 3s · ↓ 51.2k tokens\n"
                 "  ◯ general-purpose  Monkey page seeds · waiting on 1 shell   9m 58s · ↓ 64.9k tokens\n  ↓ 1 more\n")
        done = "● All five lanes are reported.\n\n✻ Worked for 3m 12s\n\n"
        titled = " #general | Private. Only requested workspaces within existing permissions. C… ─"
        panes = {"plain": done + f"{rule}\n❯ \n{rule}\n" + tasks,
                 "named": done + f"{titled}\n❯ \n{rule}\n" + tasks,
                 "named, draft": done + f"{titled}\n❯ fix the find\n{rule}\n" + tasks,
                 "named, no tasks": done + f"{titled}\n❯ \n{rule}\n  ⏵⏵ auto mode on (shift+tab to cycle)\n"}
        for name, pane in panes.items():
            with self.subTest(name):
                self.assertTrue(asks.ready("claude", pane))
                self.assertIsNone(requests.visible_request("claude", pane))
                self.assertEqual(asks.look("claude", pane), {})
                for now in (0, 10, 60, 600):
                    self.assertEqual(self.row("claude", pane, now)["state"], "idle")
        codex = SCREENS["codex-ready"].replace("› Ask Codex", "• Waiting for background terminal · 1 shell\n\n› Ask Codex")
        for now in (0, 10, 60):
            self.assertEqual(self.row("codex", codex, now)["state"], "idle")
        # Every real ask still counts, also below a named session's box (decisions 212 and 424).
        named = panes["named, no tasks"]
        self.assertFalse(asks.ready("claude", named.split("❯")[0] + "❯ 1. Yes\n  2. No"))
        self.assertEqual(self.row("claude", named + "Continue? [y/N]")["state"], "question")
        self.assertEqual(self.row("claude", named + "Login expired · Please run /login")["state"], "signin")
        for screen, state in (("claude-ask", "question"), ("claude-bash", "approval"), ("claude-trust", "question"),
                              ("claude-login", "signin"), ("claude-401", "signin"), ("codex-trust", "question"),
                              ("codex-command", "approval"), ("codex-login", "signin"), ("codex-401", "signin")):
            for now in (0, 10, 60):
                with self.subTest(screen, now=now):
                    self.assertEqual(self.row(screen.split("-")[0], SCREENS[screen], now)["state"], state)

    def test_answered_account_choice_clears_both_alerts(self):
        from tests.test_claude_account import sample
        menu = sample()
        for now in (0, 10):
            self.assertTrue(self.row("claude", menu, now)["account_choice"])
        for now in (11, 20, 60):
            row = self.row("claude", menu + BRANCH, now)
            self.assertEqual(row["state"], "idle")
            self.assertFalse(any(row.get(k) for k in ("account_choice", "approval", "asks")))
        self.assertTrue(self.row("claude", menu, 61)["account_choice"])

    def test_every_recorded_screen(self):
        self.assertEqual(set(SCREENS), set(EXPECTED))
        for name, (state, words) in EXPECTED.items():
            for before in ("idle", None):  # None: no session, hook or telemetry exists yet
                with self.subTest(name, before=before):
                    got = self.row(name.split("-")[0], SCREENS[name], state=before)
                    self.assertEqual(got["state"], state if state != "idle" or before else "unknown")
                    if words:
                        self.assertEqual(got.get("asks") or got.get("error") or got.get("approval"), words)

    def test_seen_in_a_narrow_terminal(self):
        """Claude's sign-in has no line of keys and its options wrap."""
        pane = ("Select login method:\n\n❯ 1. Claude account with\n     subscription · Individual,\n     Team, or Enterprise\n"
                "  2. Anthropic Console account ·\n     API usage billing\n  3. 3rd-party platform\n")
        self.assertEqual(self.row("claude", pane)["state"], "signin")

    def test_a_message_is_never_put_into_a_question(self):
        """Enter would answer it: "Trust and continue" is Codex's first choice."""
        for name in MENUS:
            provider = name.split("-")[0]
            wait = wrapper_unix._wait_for_model_choice if provider == "codex" else wrapper_unix._wait_for_claude_input
            panes = [SCREENS[name], SCREENS[name], SCREENS[provider + "-ready"]]
            with self.subTest(name), patch.object(wrapper_unix, "_owned_pane", return_value="%1"), patch.object(wrapper_unix.time, "sleep") as slept, \
                    patch.object(wrapper_unix.subprocess, "run", side_effect=[subprocess.CompletedProcess([], 0, p.encode()) for p in panes]):
                self.assertTrue(wait(b"owner", None))
                self.assertEqual(slept.call_count, 2)

    def test_a_message_waits_for_the_first_screen(self):
        panes = [b"\n\n", SCREENS["codex-trust"].encode(), SCREENS["codex-ready"].encode()]
        with patch.object(wrapper_unix, "_owned_pane", return_value="%1"), patch.object(wrapper_unix.time, "sleep") as slept, \
                patch.object(wrapper_unix.subprocess, "run", side_effect=[subprocess.CompletedProcess([], 0, p) for p in panes]):
            self.assertTrue(wrapper_unix._wait_for_model_choice(b"owner", None))
            self.assertEqual(slept.call_count, 2)

    def test_unknown_question(self):
        pane = "Codex\n\n  Pick a flavour for your terminal\n  > vanilla\n    chocolate\n\n  Contact me@example.com, key sk-abc, https://x.test/?code=1\n"
        self.assertEqual(self.row("codex", pane, 10)["state"], "idle", "it may only pass by")
        got = self.row("codex", pane, 16)
        self.assertEqual((got["state"], got["asks"]), ("question", asks.WAITS))
        self.assertIn("Pick a flavour", got["lines"])
        for secret in ("example.com", "sk-abc", "x.test"):
            self.assertNotIn(secret, got["lines"])
        self.assertEqual(self.row("codex", SCREENS["codex-ready"], 17)["state"], "idle")

    def test_secrets_stay_in_the_terminal(self):
        error = SCREENS["claude-401"].replace("OAuth token has", "me@example.com has")
        self.assertNotIn("example.com", self.row("claude", error)["error"])
        pane = "Open https://claude.ai/oauth?code=abc\nEnter ABCD-12345\nme@example.com\n" + "aB3" * 20 + "\nAPI key: 12\npassword = x\nplain words\n"
        got = asks.last_lines(pane)
        self.assertEqual(got.splitlines()[-1], "plain words")
        for secret in ("oauth", "ABCD", "example", "aB3", "12", "= x"):
            self.assertNotIn(secret, got)

    def test_no_false_alarm(self):
        ready = SCREENS["claude-ready"]
        quote = ('● The terminal shows "Trust this folder?" and then:\n\n  Select login method:\n  ❯ 1. Claude account with subscription\n'
                 "  Hooks need review\n  Do you want to proceed?\n  ❯ 1. Yes\n    2. No\n  Not logged in · Please run /login\n"
                 "  You've hit your 5-hour limit\n  enter to confirm · esc to cancel\n\n")
        rule = ready.index("────")
        cases = {"claude": (ready, ready[:rule] + quote + ready[rule:],
                            ready[:rule] + "✻ Working… (612s · esc to interrupt)\n\n" + ready[rule:],
                            ready[:rule] + "❯ use mcp\n\n● Please keep this: You've hit your 5-hour limit\n\n" + ready[rule:],
                            SCREENS["claude-401"].replace("────", "❯ again\n\n● Fine.\n\n────", 1)),
                 "codex": (SCREENS["codex-ready"], SCREENS["codex-ready"].replace("› Ask", quote.replace("●", "•").replace("❯", "›") + "› Ask"),
                           "• Working (612s • esc to interrupt)\n\n› Ask Codex to do anything\n\n  GPT · ~/proj\n")}
        for provider, panes in cases.items():
            for pane in panes:
                for now in (0, 100):
                    with self.subTest(pane[-900:], now=now):
                        got = self.row(provider, pane, now)
                        self.assertEqual((got["state"], got.get("asks"), got.get("error")), ("idle", None, None))

    def test_one_notice_for_each_question(self):
        notifier, said = ui.Notifier(), []
        for name in ("codex-trust", "codex-trust", "codex-hooks", "codex-ready"):
            said.append(notifier.changes(ui.parse_overview({"agents": [self.row("codex", SCREENS[name])]})))
        self.assertEqual(said, [["Codex asks whether it may trust this folder. Open the terminal."], [],
                                ["Codex found new or changed hooks and asks whether they may run. Open the terminal."], []])

    def test_old_words_above_do_not_name_a_new_question(self):
        pane = "● I read: Hooks need review\n\n" + SCREENS["claude-trust"]
        self.assertEqual(self.row("claude", pane)["asks"], "asks whether it may trust this folder.")


if __name__ == "__main__":
    unittest.main()
