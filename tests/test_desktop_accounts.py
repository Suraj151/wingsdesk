"""Accounts window. Fake CLIs only: no test reads or changes a real login."""
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from wingsdesk.desktop import accounts as da

FAKE = """\
#!{python}
import json, pathlib, sys
here = pathlib.Path(__file__).parent
name, args = pathlib.Path(__file__).name, sys.argv[1:]
with open(here / "calls", "a") as f: f.write(name + " " + " ".join(args) + "\\n")
state = here / (name + ".in")
if args == ["auth", "status", "--json"]:
    on = state.exists()
    if (here / "garbled").exists(): print("{"); sys.exit(0)
    who = (state.read_text() if on else "") or "test@example.invalid"
    print(json.dumps(dict(loggedIn=on, email=who, subscriptionType="max", orgId="private-org")
                     if on else dict(loggedIn=False)))
    sys.exit(0 if on else 1)
if args == ["login", "status"]:
    print("Logged in using ChatGPT" if state.exists() else "Not logged in", file=sys.stderr)
    sys.exit(0 if state.exists() else 1)
if args in (["auth", "logout"], ["logout"]):
    if not (here / "stuck").exists(): state.unlink(missing_ok=True)
    sys.exit(0)
sys.exit(9)
"""


class Fakes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        tools = {}
        for name in ("claude", "codex"):
            path = self.dir / name
            path.write_text(FAKE.replace("{python}", sys.executable))
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
            (self.dir / (name + ".in")).touch()
            tools[name] = str(path)
        patch = mock.patch("wingsdesk.server.config.desktop_tools", return_value=tools)
        patch.start()
        self.addCleanup(patch.stop)

    def calls(self):
        path = self.dir / "calls"
        return path.read_text().splitlines() if path.exists() else []


class Parsing(unittest.TestCase):
    def test_claude(self):
        on = da.parse_status("claude", 0, json.dumps(dict(loggedIn=True, email="a@b.invalid", subscriptionType="max",
                                                          orgId="private-org")))
        self.assertEqual(on, dict(state="in", account="a@b.invalid", detail="Max plan"))
        self.assertEqual(da.parse_status("claude", 1, '{"loggedIn": false}')["state"], "out")
        self.assertEqual(da.parse_status("claude", 0, '{"loggedIn": true}')["account"], "")

    def test_unrecognized_output_is_unknown_and_not_echoed(self):
        for provider in da.PROVIDERS:
            for text in ("", "secret-token", "[]", "null", '{"loggedIn": "yes"}', '{"email": "a@b.invalid"}'):
                got = da.parse_status(provider, 0, text)
                self.assertEqual(got["state"], "unknown", (provider, text))
                self.assertNotIn("secret", str(got))

    def test_codex(self):
        self.assertEqual(da.parse_status("codex", 0, "Logged in using ChatGPT\n")["state"], "in")
        self.assertEqual(da.parse_status("codex", 1, "Not logged in\n")["state"], "out")
        self.assertEqual(da.parse_status("codex", 1, "Logged in using ChatGPT\n")["state"], "unknown")
        key = da.parse_status("codex", 0, "Logged in using an API key - sk-abc***xyz")
        self.assertEqual((key["state"], key["detail"]), ("in", "API key"))
        self.assertNotIn("sk-", str(key))

    def test_account_text_is_one_short_line(self):
        got = da.parse_status("claude", 0, json.dumps(dict(loggedIn=True, email="a\n\x1b[31m" + "x" * 500)))
        self.assertLessEqual(len(got["account"]), 120)
        self.assertTrue(got["account"].isprintable())


class Commands(Fakes):
    def test_only_known_actions(self):
        for provider, action in (("gemini", "status"), ("claude", "token"), ("../x", "login")):
            with self.assertRaises(ValueError):
                da.command(provider, action)

    def test_status_and_sign_out(self):
        self.assertEqual(da.read_status("claude")["account"], "test@example.invalid")
        self.assertEqual(da.read_status("codex")["state"], "in")
        self.assertTrue(da.sign_out("claude"))
        self.assertTrue(da.sign_out("codex"))
        self.assertEqual(da.read_status("claude")["state"], "out")

    def test_sign_out_is_not_claimed_without_confirmation(self):
        (self.dir / "stuck").touch()
        self.assertFalse(da.sign_out("claude"))

    def test_missing_cli_and_timeout(self):
        with mock.patch("wingsdesk.server.config.desktop_tools", return_value={}), mock.patch("shutil.which", return_value=None):
            self.assertEqual(da.read_status("claude")["state"], "missing")
            self.assertFalse(da.sign_out("claude"))
        with mock.patch.object(da, "_run", side_effect=da.subprocess.TimeoutExpired("claude", 1)):
            self.assertEqual(da.read_status("claude")["state"], "unknown")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux terminals")
    def test_sign_in_runs_the_cli_as_separate_arguments(self):
        with mock.patch("shutil.which", side_effect=lambda n: "/x/" + n if n == "xterm" else None):
            args, flags = da.login_terminal("claude")
        self.assertEqual(args[:2], ["xterm", "-e"])
        self.assertEqual(args[-3:], [str(self.dir / "claude"), "auth", "login"])
        self.assertEqual(flags, 0)
        with mock.patch("shutil.which", return_value=None), self.assertRaisesRegex(ValueError, "auth login"):
            da.login_terminal("claude")


class Watch(Fakes):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.dir / "cl"), CODEX_HOME=str(self.dir / "cx"))
        env.start()
        self.addCleanup(env.stop)
        self.files = {"claude": self.dir / "cl/.credentials.json", "codex": self.dir / "cx/auth.json"}
        for path in self.files.values():
            path.parent.mkdir()
            path.write_text("x")
        self.watch = da.LoginWatch()
        (self.dir / "calls").unlink()

    def touch(self, provider):
        path = self.files[provider]
        path.write_text(path.read_text() + "x")

    def test_idle_checks_start_no_process(self):
        for _ in range(50):
            self.assertEqual(self.watch.check(), [])
        self.assertEqual(self.calls(), [])

    def test_token_refresh_is_silent(self):
        for provider in da.PROVIDERS:
            self.touch(provider)
        self.assertEqual(self.watch.check(), [])
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.watch.check(), [])
        self.assertEqual(len(self.calls()), 2)

    def test_external_switch_is_reported_once_without_the_name(self):
        (self.dir / "claude.in").write_text("other@example.invalid")
        self.touch("claude")
        self.assertEqual(self.watch.check(), [("claude", "switched")])
        self.assertEqual(self.watch.check(), [])
        self.assertNotIn("example.invalid", repr(vars(self.watch)))

    def test_sign_out_and_in(self):
        for provider in da.PROVIDERS:
            with self.subTest(provider):
                (self.dir / (provider + ".in")).unlink()
                self.files[provider].unlink()
                self.assertEqual(self.watch.check(), [(provider, "signed_out")])
                (self.dir / (provider + ".in")).touch()
                self.files[provider].write_text("new")
                self.assertEqual(self.watch.check(), [(provider, "signed_in")])

    def test_unclear_status_is_retried_then_dropped(self):
        (self.dir / "claude.in").write_text("other@example.invalid")
        self.touch("claude")
        (self.dir / "garbled").touch()
        self.assertEqual(self.watch.check(), [])
        (self.dir / "garbled").unlink()
        self.assertEqual(self.watch.check(), [("claude", "switched")])
        (self.dir / "garbled").touch()
        self.touch("claude")
        for _ in range(20):
            self.assertEqual(self.watch.check(), [])
        self.assertLessEqual(len(self.calls()), 2 + da.LoginWatch.RETRIES + 1)

    def test_messages_carry_no_account(self):
        for provider in da.PROVIDERS:
            for kind in ("switched", "signed_in", "signed_out"):
                self.assertNotIn("@", da.change_message(provider, kind))


@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
class Window(Fakes):
    @classmethod
    def setUpClass(cls):
        from PySide6 import QtCore, QtWidgets
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.core, cls.widgets = QtCore, QtWidgets

    def run_window(self, steps):
        """Run each step(dialog) in turn while the modal window is open, then close it."""
        errors, steps = [], iter(steps)

        def find():
            return next(w for w in self.app.topLevelWidgets() if w.windowTitle() == "Accounts" and w.isVisible())

        def tick():
            dialog = find()
            if dialog.jobs:
                return self.core.QTimer.singleShot(30, tick)
            try:
                next(steps)(dialog)
            except StopIteration:
                return dialog.reject()
            except Exception as exc:
                errors.append(exc)
                return dialog.reject()
            self.core.QTimer.singleShot(30, tick)
        self.core.QTimer.singleShot(30, tick)
        da.show_accounts(None)
        if errors:
            raise errors[0]

    def answer(self, name):
        """Click a button in the next confirmation box."""
        def act():
            box = self.app.activeModalWidget()
            self.default = box.defaultButton().text()
            next(b for b in box.buttons() if b.text().replace("&", "") == name).click()
        self.core.QTimer.singleShot(60, act)

    def test_status_then_cancelled_and_confirmed_sign_out(self):
        seen = {}

        def first(d):
            seen["claude"], seen["codex"] = (d.rows[p][0].text() for p in ("claude", "codex"))
            self.answer("Cancel")
            d.rows["claude"][2].click()

        def second(d):
            seen["default"] = self.default
            seen["after_cancel"] = list(self.calls())
            self.answer("Sign out")
            d.rows["claude"][2].click()

        def third(d):
            seen["out"], seen["button"] = d.rows["claude"][0].text(), d.rows["claude"][1].text()
            seen["codex_after"] = d.rows["codex"][0].text()
        self.run_window([first, second, third])
        self.assertIn("test@example.invalid", seen["claude"])
        self.assertIn("does not report which one", seen["codex"])
        self.assertEqual(seen["default"].replace("&", ""), "Cancel")
        self.assertNotIn("claude auth logout", seen["after_cancel"])
        self.assertEqual((seen["out"], seen["button"]), ("Signed out", "Sign in…"))
        self.assertIn("Signed in", seen["codex_after"])

    def test_switch_needs_confirmation(self):
        with mock.patch.object(da, "sign_in") as sign_in:
            def cancel(d):
                self.answer("Cancel")
                d.rows["claude"][1].click()

            def accept(d):
                self.assertFalse(sign_in.called)
                self.answer("Continue to sign-in")
                d.rows["claude"][1].click()

            def check(d):
                sign_in.assert_called_once_with("claude")
            self.run_window([cancel, accept, check])

    def test_long_account_and_large_font_on_narrow_screen(self):
        email = "w" * 95 + "@example.invalid"

        def narrow(d):
            font = d.font()
            font.setPixelSize(22)
            d.setFont(font)
            d.setMaximumHeight(230)  # Keep the viewport constrained when the dialog grows to fit.
            d.resize(300, 230)
            d.show_status("claude", dict(state="in", account=email, detail="Max plan"),
                          "Sign-out could not be confirmed.")

        def check(d):
            self.assertIn(email, d.rows["claude"][0].text())
            self.assertEqual(d.scroll.horizontalScrollBar().maximum(), 0)
            self.assertGreater(d.scroll.verticalScrollBar().maximum(), 0)
            for text, enter, leave in d.rows.values():
                self.assertGreaterEqual(text.height(), text.heightForWidth(text.width()))
                self.assertGreaterEqual(enter.width(), enter.sizeHint().width())
                self.assertGreaterEqual(leave.width(), leave.sizeHint().width())
                self.assertLess(text.geometry().bottom(), enter.y())
            self.assertGreater(d.findChild(self.widgets.QDialogButtonBox).y(), d.scroll.y())

        self.run_window([narrow, check])

    def logins(self):
        env = mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.dir / "cl"), CODEX_HOME=str(self.dir / "cx"))
        env.start()
        self.addCleanup(env.stop)
        for path in (self.dir / "cl/.credentials.json", self.dir / "cx/auth.json"):
            path.parent.mkdir()
            path.write_text("x")

    def until(self, d, test, seconds=5):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not test(d):
            self.app.processEvents(self.core.QEventLoop.ProcessEventsFlag.AllEvents, 20)
            time.sleep(0.01)
        return test(d)

    def test_follows_a_sign_in_without_refresh(self):
        """suraj #3169: after signing in, the window kept the old account until Refresh was clicked."""
        self.logins()
        seen = {}
        with mock.patch.object(da, "sign_in"):
            def start(d):
                d.watch.setInterval(50)
                self.answer("Continue to sign-in")
                d.rows["claude"][1].click()

            def waiting(d):
                seen["note"] = d.rows["claude"][0].text()
                seen["idle_calls"] = len(self.calls())
                self.until(d, lambda _: False, 0.5)            # ten quiet checks of the file
                seen["idle_after"] = len(self.calls())
                # The sign-in finishes in its own terminal: the CLI writes the new login.
                (self.dir / "claude.in").write_text("new@example.invalid")
                (self.dir / "cl/.credentials.json").write_text("new")
                seen["shown"] = self.until(d, lambda d: "new@example.invalid" in d.rows["claude"][0].text())
                seen["waiting"] = set(d.signing_in)
                seen["codex"] = d.rows["codex"][0].text()
            self.run_window([start, waiting])
        self.assertIn("by itself", seen["note"])
        self.assertEqual(seen["idle_calls"], seen["idle_after"])
        self.assertTrue(seen["shown"])
        self.assertEqual(seen["waiting"], set())
        self.assertIn("Signed in", seen["codex"])

    def test_follows_changes_made_elsewhere(self):
        """Sign-out in a terminal or VS Code while the window is open, then sign-in again."""
        self.logins()
        seen = {}

        def go(d):
            d.watch.setInterval(50)
            (self.dir / "codex.in").unlink()
            (self.dir / "cx/auth.json").unlink()
            seen["out"] = self.until(d, lambda d: d.rows["codex"][0].text().startswith("Signed out"))
            (self.dir / "codex.in").touch()
            (self.dir / "cx/auth.json").write_text("again")
            seen["in"] = self.until(d, lambda d: d.rows["codex"][0].text().startswith("Signed in"))
        self.run_window([go])
        self.assertTrue(seen["out"])
        self.assertTrue(seen["in"])

    def back(self, d):
        """The user comes back to the window, for example from the browser."""
        with mock.patch.object(d, "isActiveWindow", return_value=True):
            self.app.sendEvent(d, self.core.QEvent(self.core.QEvent.Type.ActivationChange))

    def test_cancelled_sign_in_shows_the_current_account(self):
        """Coming back without finishing: the note gives way to the account that is still signed in."""
        self.logins()
        seen = {}
        with mock.patch.object(da, "sign_in"):
            def start(d):
                d.watch.setInterval(50)
                self.answer("Continue to sign-in")
                d.rows["claude"][1].click()

            def cancel(d):
                self.back(d)
                seen["shown"] = self.until(d, lambda d: d.rows["claude"][0].text().startswith("Signed in as test@"))
                seen["still_waiting"] = set(d.signing_in)
                # Signing in finishes later after all, after a second return.
                (self.dir / "claude.in").write_text("late@example.invalid")
                (self.dir / "cl/.credentials.json").write_text("late")
                seen["late"] = self.until(d, lambda d: "late@example.invalid" in d.rows["claude"][0].text())
            self.run_window([start, cancel])
        self.assertTrue(seen["shown"])
        self.assertEqual(seen["still_waiting"], {"claude"})
        self.assertTrue(seen["late"])

    def test_slow_write_is_read_once_finished(self):
        """A login file written in steps is read after it stops changing, not halfway."""
        self.logins()
        seen = {}

        def go(d):
            d.watch.setInterval(200)
            before = len(self.calls())
            path = self.dir / "cl/.credentials.json"
            for n in range(4):                       # changes faster than the check: no reading yet
                path.write_text("y" * (n + 2))
                self.until(d, lambda _: False, 0.1)
            seen["during"] = len(self.calls()) - before
            (self.dir / "claude.in").write_text("slow@example.invalid")
            path.write_text("done")
            seen["shown"] = self.until(d, lambda d: "slow@example.invalid" in d.rows["claude"][0].text())
            self.until(d, lambda _: False, 0.6)
            seen["reads"] = [c for c in self.calls()[before:] if c.startswith("claude auth status")]
        self.run_window([go])
        self.assertEqual(seen["during"], 0)
        self.assertTrue(seen["shown"])
        self.assertEqual(len(seen["reads"]), 1)

    def test_keychain_return_reads_again(self):
        """No login file (macOS keychain), with and without the config folder: every return reads the status
        until it shows the new account; an early return before that changes nothing."""
        for folder in (False, True):
            with self.subTest(folder=folder):
                home = self.dir / ("kc-folder" if folder else "kc-none")
                if folder:
                    home.mkdir()
                env = mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(home))
                env.start()
                self.addCleanup(env.stop)
                (self.dir / "claude.in").write_text("")
                seen = {}
                with mock.patch.object(da, "sign_in"), mock.patch.object(da.sys, "platform", "darwin"):
                    def start(d):
                        self.answer("Continue to sign-in")
                        d.rows["claude"][1].click()

                    def back(d):
                        seen["note"] = d.rows["claude"][0].text()
                        self.back(d)                       # too early: still the old account
                        self.until(d, lambda d: not d.jobs)
                        seen["early"] = set(d.signing_in)
                        (self.dir / "claude.in").write_text("key@example.invalid")
                        self.back(d)
                        seen["shown"] = self.until(d, lambda d: "key@example.invalid" in d.rows["claude"][0].text())
                        seen["waiting"] = set(d.signing_in)
                    self.run_window([start, back])
                self.assertIn("Refresh", seen["note"])
                self.assertEqual(seen["early"], {"claude"})
                self.assertTrue(seen["shown"])
                self.assertEqual(seen["waiting"], set())

    def test_without_login_file_asks_for_refresh(self):
        """macOS keeps Claude's login in the keychain: nothing to follow, so the note keeps naming Refresh."""
        env = mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.dir / "none"))
        env.start()
        self.addCleanup(env.stop)
        seen = {}
        with mock.patch.object(da, "sign_in"), mock.patch.object(da.sys, "platform", "darwin"):
            def start(d):
                self.answer("Continue to sign-in")
                d.rows["claude"][1].click()

            def check(d):
                seen["note"] = d.rows["claude"][0].text()
            self.run_window([start, check])
        self.assertIn("choose Refresh", seen["note"])

    def test_close_while_checking_does_not_block(self):
        with mock.patch.object(da, "read_status", side_effect=lambda p: time.sleep(1.5)):
            self.core.QTimer.singleShot(50, lambda: self.app.activeModalWidget().reject())
            started = time.monotonic()
            da.show_accounts(None)
            self.assertLess(time.monotonic() - started, 1)


if __name__ == "__main__":
    unittest.main()
