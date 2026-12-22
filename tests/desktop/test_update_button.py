"""Update now, from the click to the new version, in the real window on a hidden screen. GitHub is a folder of the test.

    WD_TOOLS=/a/copy/of/.tools python -B -m unittest tests.desktop.test_update_button -v

Not part of `discover -s tests`: it copies the app's Python environment (about 800 MB) and needs what real_window.py needs.
"""
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
import unittest
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from real_window import Desk, missing, tools, until
from wingsdesk.desktop import install_app as ia

LACKING = missing()
OLD, NEW = (hashlib.sha1(name).hexdigest() for name in (b"old", b"new"))
GITHUB = '''
import json, pathlib, urllib.request
real, here = urllib.request.urlopen, pathlib.Path({here!r})
def urlopen(request, *args, **options):
    url = getattr(request, "full_url", request)
    if "github.com" not in url:
        return real(request, *args, **options)
    file = here / ("commits.json" if "api." in url else "main.zip")
    return real(file.as_uri())
urllib.request.urlopen = urlopen
'''


class Installed(Desk):
    """The same desk, but the app is installed in ~/.wingsdesk like at a user's."""

    def _prepare(self):
        super()._prepare()
        source, github, home = self.folder, self.tmp / "github", self.home / ".wingsdesk"
        github.mkdir()
        (self.tmp / "python").mkdir()
        (self.tmp / "python/sitecustomize.py").write_text(GITHUB.format(here=str(github)))
        found = json.loads((source / ".tools/desktop-paths.json").read_text())
        shutil.rmtree(source / ".tools")
        (source / "BUILD_COMMIT").write_text(OLD)
        (source / "VERSION").write_text("0.6.0")
        app = ia.install(source, home)
        shutil.copytree(tools() / "desktop-qt", app / ".tools/desktop-qt", symlinks=True)
        (app / ".tools/desktop-paths.json").write_text(json.dumps(found))
        (source / "BUILD_COMMIT").write_text(NEW)
        (source / "VERSION").write_text("0.7.0")
        self.release(source, github)
        self.folder, self.data = app, home / "data"
        self.config, self.python = home / "config/config.toml", app / ".tools/desktop-qt/bin/python"
        self.app_env.update(PYTHONPATH=str(self.tmp / "python"))

    def release(self, source, github):
        (github / "commits.json").write_text(json.dumps(
            [{"sha": NEW, "parents": [{"sha": OLD}], "commit": {"message": "Faster start"}}]))
        shutil.make_archive(str(github / "main"), "zip", source.parent, source.name)


@unittest.skipIf(LACKING, "needs " + LACKING)
class UpdateNow(unittest.TestCase):
    def setUp(self):
        self.desk = self.enterContext(Installed(1280, 860))
        self.desk.start()

    def tearDown(self):
        self.desk.shot(f"{self._testMethodName}-end")
        log = self.desk.data / ".desktop/update.log"
        print(log.read_text() if log.exists() else "no log")

    def version(self):
        return self.desk.js("fetch('/api/app-info', {headers: {'X-Session-Token': SESSION_TOKEN}}).then(r => r.json()).then(d => d.current)")

    def message(self, text):
        d = self.desk
        d.click_page("#input")
        d.type(text)
        d.key("Return")
        until("the message is kept", 10, lambda: any(m["text"] == text for m in d.messages()))

    def agent(self):
        import subprocess
        d = self.desk
        d.agent.joinpath("claude.screen").write_text("> ")
        process = subprocess.Popen([d.python, "-B", str(d.folder / "wrapper.py"), "claude", "--desktop-session", "new", "--background"],
                                   cwd=d.folder, env=d.app_env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=True)
        d.launched.append(process)
        until("the agent can be stopped", 30, lambda: list(d.data.glob(".agent-*.ready")))
        return process

    def ask(self):
        d = self.desk
        d.js("HelpMenu.openUpdate(true)")
        d.wait("!!document.querySelector('#update-dialog .update-now:not(:disabled)')", "the button")
        time.sleep(.5)
        d.shot("1-update-now")
        d.click_page(".update-now")
        until(lambda: f"the question, open now: {d.titles()}", 40, lambda: d.titles().count("Update WingsDesk") == 2)
        time.sleep(.5)
        d.shot("2-question")

    def test_from_the_click_to_the_new_version(self):
        d = self.desk
        self.message("keep this")
        config = d.config.read_bytes()
        agent = self.agent()
        self.ask()
        d.key("Escape")    # the default: nothing happens
        until("the question closes", 10, lambda: d.titles().count("Update WingsDesk") == 1)
        time.sleep(.6)
        d.shot("3-cancelled")
        self.assertIsNone(agent.poll())
        self.assertEqual(self.version(), "0.6.0")
        d.key("Return")
        d.closed("Update WingsDesk")
        d.js("document.querySelector('#update-dialog').close()")

        self.ask()
        first = d.app
        d.key("Tab", "space")
        until("the old window closes", 60, lambda: first.poll() is not None)
        time.sleep(1)
        d.shot("4-while-closed")
        self.assertEqual(agent.wait(5), 0)
        d.forget_page()
        d.ready(180)
        self.assertEqual(self.version(), "0.7.0")
        d.wait("!!document.querySelector('.update-result.ok')", "the result in the new window", 20)
        d.shot("5-updated")
        said = d.js("document.querySelector('.update-result').innerText")
        self.assertIn(f"Updated to WingsDesk 0.7.0 ({NEW[:10]})", said)
        self.assertIn("@claude", said)
        d.closed("Update WingsDesk", 15)
        self.assertTrue(any(m["text"] == "keep this" for m in d.messages()))
        self.assertEqual(d.config.read_bytes(), config)
        d.js("location.reload()")
        d.ready()
        time.sleep(1)
        self.assertFalse(d.js("!!document.querySelector('.update-result')"))   # said once

    def test_the_command_with_everything_real(self):
        """`wingsdesk update` in a terminal, with the real window, server, agent and installer."""
        import os
        import pty
        import subprocess
        from wingsdesk.desktop import terminal_command
        d = self.desk
        self.message("keep this")
        agent, first = self.agent(), d.app
        folder = d.home / ".local/bin"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "wingsdesk").write_text(terminal_command._launcher(d.folder, d.python))
        (folder / "wingsdesk").chmod(0o700)
        for answer, code in ((b"\n", 1), (b"y\n", 0), (b"", 0)):
            master, slave = pty.openpty()
            run = subprocess.Popen([folder / "wingsdesk", "update"], env=d.app_env, stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
            d.launched.append(run)
            os.close(slave)
            shown = b""
            while True:
                try:
                    part = os.read(master, 4096)
                except OSError:
                    break
                shown += part
                if answer and b"[y/N]" in shown:
                    os.write(master, answer)
                    answer = b""
            os.close(master)
            print(shown.decode())
            self.assertEqual(run.wait(5), code)
            if code:
                self.assertEqual((agent.poll(), first.poll()), (None, None))
            else:
                self.assertEqual(agent.wait(5), 0)
                d.forget_page()
                d.ready(120)
                self.assertEqual(self.version(), "0.7.0")
        self.assertIn("You already have the newest WingsDesk", shown.decode())
        self.assertTrue(any(m["text"] == "keep this" for m in d.messages()))

    def test_a_version_that_cannot_be_set_up(self):
        d = self.desk
        broken = d.tmp / "broken/wingsdesk"
        shutil.copytree(d.tmp / "app", broken)
        (broken / "requirements-desktop.txt").write_text("a-package-that-does-not-exist==9\n")
        d.release(broken, d.tmp / "github")
        self.ask()
        first = d.app
        d.key("Tab", "space")
        until("the old window closes", 60, lambda: first.poll() is not None)
        d.forget_page()
        d.ready(180)
        self.assertEqual(self.version(), "0.6.0")
        d.wait("!!document.querySelector('.update-result:not(.ok)')", "the result in the old window", 20)
        d.shot("6-back")
        said = d.js("document.querySelector('.update-result').innerText")
        self.assertIn("The version you had is back and works", said)
        self.assertIn("Details: ~/.wingsdesk/data/.desktop/update.log", said)


if __name__ == "__main__":
    unittest.main()
