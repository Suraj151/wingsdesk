"""An update while WingsDesk is in use: what is asked, what is stopped, and what is left as it was.

The window, the chat server and the agents are real processes with the real locks, stop files and port, in a home folder
of their own. Only their work is missing.
"""
import contextlib
import errno
import json
import os
from pathlib import Path
import shutil
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from wingsdesk.desktop import install_app as ia, programs, update_flow as uf, updates
from wingsdesk.desktop.agents import control_path, live_instances

ROOT = Path(__file__).resolve().parents[1]
OLD, NEW = "a" * 40, "b" * 40
START = f"import sys; sys.path.insert(0, {str(ROOT)!r})\n"
DESKTOP = START + '''
import json, os, subprocess, threading
from pathlib import Path
from wingsdesk.desktop.main import Instance
from wingsdesk.desktop.install_app import held
if "--check" in sys.argv: sys.exit((Path(__file__).parent / "broken").exists())
data = Path(sys.argv[sys.argv.index("--data-dir") + 1] if "--data-dir" in sys.argv else Path(__file__).parent.parent / "data")
over = threading.Event()
def leave(*agreed):
    (data / "asked").write_text(str(agreed))
    if not (data / "stay").exists(): over.set()
with Instance(data / ".desktop") as window:
    window.listen(lambda: None, leave)
    server = subprocess.Popen([sys.executable, str(Path(__file__).with_name("run.py"))], env=dict(os.environ, STUB_DATA=str(data)))
    while not held(data): over.wait(.05)
    (data / "ready").touch()
    over.wait()
    server.terminate(); server.wait()
'''
SERVER = START + '''
import json, os, time, tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from wingsdesk import former_name
data = Path(os.environ["STUB_DATA"])
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        body = b'window.__SESSION_TOKEN__="' + b"c" * 64 + b'"'
        if self.path.startswith("/api/overview"):
            known = json.loads((data / "states.json").read_text())
            rows = json.loads((data / "registry.json").read_text())["instances"] if (data / "registry.json").exists() else {}
            body = json.dumps({"hosting": (data / "hosting").exists(), "quit_reasons": {}, "agents": [
                dict(name=n, state=known.get(n, "idle"), provider=r["base"], registered_at=r["registered_at"],
                     updated=time.time() - 20, children=[]) for n, r in rows.items()]}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)
with former_name.only_server(data) as alone:
    if not alone: sys.exit(3)
    port = tomllib.loads((data.parent / "config/config.toml").read_text())["server"]["port"]
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()
'''
AGENT = START + '''
import json, os, time, uuid
from pathlib import Path
from wingsdesk.desktop.agents import StopControl
from wingsdesk.desktop.install_app import held
data = Path(sys.argv[sys.argv.index("--data-dir") + 1] if "--data-dir" in sys.argv else Path(__file__).parent.parent / "data")
base, name, how = sys.argv[1], sys.argv[2], sys.argv[3]
def change(f):
    file = data / "registry.json"
    rows = json.loads(file.read_text()) if file.exists() else {"instances": {}}
    f(rows["instances"]); part = file.with_suffix(".tmp"); part.write_text(json.dumps(rows)); part.replace(file)
token = uuid.uuid4().hex
change(lambda rows: rows.update({name: dict(name=name, base=base, token=token, state="active", registered_at=time.time() - 100)}))
if how == "outside": time.sleep(600)
control = StopControl(data, lambda: token)
while not control.requested() or how == "refuse": time.sleep(.05)
control.close()
if held(data): change(lambda rows: rows.pop(name))
'''


@unittest.skipUnless(os.name == "posix", "real processes with POSIX signals")
class Flow(unittest.TestCase):
    folder = "a user's home"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.user = Path(tmp.name).resolve() / self.folder
        self.home = self.user / ".wingsdesk"
        self.user.mkdir()
        keep = {k: v for k, v in os.environ.items() if not k.startswith("WINGSDESK_")}
        env = mock.patch.dict(os.environ, dict(keep, HOME=str(self.user)), clear=True)
        env.start()
        self.addCleanup(env.stop)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.app = ia.install(self.source("old", OLD), self.home)
        self.data = self.home / "data"
        (self.data / "wingsdesk_log.jsonl").write_text('{"id": 1, "text": "keep me"}\n')
        self.state()
        self.processes = []
        self.addCleanup(self.end)
        self.said, self.asked = [], []
        rows = [{"sha": NEW, "parents": [{"sha": OLD}], "commit": {"message": "Newer"}}]
        fetch = mock.patch.object(updates, "_fetch", return_value=rows)
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)

    def source(self, name, revision):
        source = self.user / name
        source.mkdir()
        for file in ("install_desktop.py", "wingsdesk/desktop/install_app.py"):
            (source / file).parent.mkdir(parents=True, exist_ok=True)
            (source / file).write_text(name)
        (source / "desktop.py").write_text(DESKTOP)
        (source / "run.py").write_text(SERVER)
        (source / "wrapper.py").write_text(AGENT)
        (source / "VERSION").write_text(name)
        (source / "BUILD_COMMIT").write_text(revision + "\n")
        (source / "config.toml").write_text(f'[server]\nport = {self.port}\ndata_dir = "./data"\n[agents.claude]\ncommand = "claude"\n')
        return source

    def end(self):
        for process in self.processes:
            process.kill()
            process.wait()
        for p in [*(programs.running(self.app) or ()), *(programs.running(self.user / "second copy") or ())]:
            with contextlib.suppress(OSError):
                os.kill(p.pid, signal.SIGKILL)

    def state(self, **states):
        (self.data / "states.json").write_text(json.dumps(states))

    def until(self, look, what="it"):
        end = time.monotonic() + 15
        while not look():
            self.assertLess(time.monotonic(), end, f"{what} did not happen")
            time.sleep(.03)

    def start(self, file, *args):
        process = subprocess.Popen([sys.executable, str(self.app / file), *args], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        self.processes.append(process)
        return process

    def window(self, *args, data=None):
        process = self.start("desktop.py", *args)
        self.until(((data or self.data) / "ready").exists, "the window")
        return process

    def agent(self, name="claude", how="ok", *args):
        base = name.partition("-")[0]
        process = self.start("wrapper.py", base, name, how, *args)
        data = Path(args[1]) if args else self.data

        def there():
            row = live_instances(data).get(name)
            return row and (how == "outside" or control_path(data, row["token"]).is_file())
        self.until(there, name)
        return process

    def ask(self, *answers):
        answers = list(answers)

        def ask(dialog):
            self.asked.append(dialog)
            answer = answers.pop(0) if answers else self.fail(f"Not expected: {dialog}")
            return answer() if callable(answer) else answer
        return ask

    def update(self, *answers, during=None, files=None, finish=None, source=None, **options):
        """Runs the update with these answers. `during`: happens while it downloads."""
        @contextlib.contextmanager
        def newest():
            if during:
                during()
            yield files or self.source("new", NEW)
        self.finished, self.opened = [], []
        up = uf.Update(self.home, ask=self.ask(*answers), say=self.said.append, again="run wingsdesk update again",
                       wait=options.pop("wait", 5), window_wait=options.pop("window_wait", 10), **options)
        done = up.run(source, newest, finish or (lambda app, opened: self.finished.append(opened) or 0), self.opened.append)
        self.text = "\n".join(self.said)
        self.up = up
        return done

    def unchanged(self):
        self.assertEqual((self.app / "VERSION").read_text(), "old")
        self.assertFalse((self.home / "app.new").exists())
        self.assertFalse((self.home / ia.UPDATING).exists())
        self.assertIn("keep me", (self.data / "wingsdesk_log.jsonl").read_text())

    def updated(self):
        self.assertEqual((self.app / "VERSION").read_text(), "new")
        self.assertEqual((self.home / "app.previous/VERSION").read_text(), "old")
        self.assertFalse((self.home / ia.UPDATING).exists())
        self.assertIn("keep me", (self.data / "wingsdesk_log.jsonl").read_text())

    # -- nothing runs ---------------------------------------------------------------------------------------------

    def test_nothing_runs_so_nothing_is_asked(self):
        self.assertTrue(self.update())
        self.updated()
        self.assertEqual(self.finished, [False])
        self.assertIn("WingsDesk was closed, so it stays closed", self.text)
        self.assertEqual(self.opened, [])

    def test_already_newest_downloads_nothing(self):
        self.fetch.return_value[0]["sha"] = OLD
        self.window()
        self.assertFalse(self.update(during=lambda: self.fail("downloaded")))
        self.assertIn("You already have the newest WingsDesk: old (aaaaaaaaaa)", self.text)
        self.assertFalse(self.up.failed)
        self.unchanged()

    def test_no_connection(self):
        self.fetch.side_effect = OSError
        self.assertFalse(self.update(during=lambda: self.fail("downloaded")))
        self.assertIn("GitHub could not be reached. Check the internet connection", self.text)
        self.unchanged()

    def test_an_app_that_was_not_updated_for_long_is_found_further_back(self):
        rows = [{"sha": f"{i:040x}", "parents": [{"sha": f"{i + 1:040x}"}], "commit": {"message": "x"}} for i in range(1, 251)]
        (self.app / "BUILD_COMMIT").write_text(rows[230]["sha"])
        self.fetch.side_effect = lambda branch, page=1: rows[(page - 1) * 100:page * 100]
        self.assertTrue(self.update())
        self.assertEqual(self.asked, [])

    def test_an_installed_app_updates_itself_and_not_another_one(self):
        elsewhere = self.user / "elsewhere"
        app = ia.install(self.source("second", OLD), elsewhere)
        with mock.patch.object(uf, "main", return_value=0) as main:
            self.assertEqual(ia.main(app, mock.Mock(download=True)), 0)
            self.assertEqual(ia.main(self.user / "old", mock.Mock(download=False)), 0)
        self.assertEqual([c.args[0] for c in main.call_args_list], [elsewhere, self.home])

    # -- a version that can't be compared ---------------------------------------------------------------------------

    def test_a_development_version_is_not_replaced_without_a_yes(self):
        for revision in ("d" * 40, OLD + " with local changes", "", "$Format:%H$"):
            (self.app / "BUILD_COMMIT").write_text(revision)
            with self.subTest(revision):
                self.asked.clear()
                self.assertFalse(self.update("cancel", during=lambda: self.fail("downloaded")))
                self.assertEqual(self.asked[0].default, "cancel")
                self.assertIn("can't be proven that the other one is newer", " ".join(self.asked[0].details))
                self.unchanged()
        self.assertTrue(self.update("update"))
        self.updated()

    def test_a_copy_with_local_changes_does_not_pretend_to_be_the_release(self):
        source = self.source("clone", "")
        git = ["git", "-c", "user.name=x", "-c", "user.email=x@x"]
        for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
            subprocess.run([*git, *command], cwd=source, check=True)
        head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, text=True).strip()
        self.assertEqual(ia._revision(source).decode().strip(), head)
        (source / "run.py").write_text("changed")
        self.assertEqual(ia._revision(source).decode().strip(), head + " with local changes")

    def test_repeat_local_install_compares_both_live_copies(self):
        source = self.source("local build", "")
        git = ["git", "-c", "user.name=x", "-c", "user.email=x@x"]
        for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "fixture"]):
            subprocess.run([*git, *command], cwd=source, check=True)
        asset = Path("static") / "café.bin"
        (source / asset).parent.mkdir()
        (source / asset).write_bytes(b"abc")
        subprocess.run([*git, "add", "static"], cwd=source, check=True)
        self.assertTrue(self.update("update", source=source))
        self.assertEqual((self.app / asset).read_bytes(), b"abc")
        self.asked.clear()
        self.assertTrue(self.update(source=source))
        self.assertEqual(self.asked, [])

        # Same label, size and timestamp. Neither side's cached identity can be trusted.
        for folder in (self.app, source):
            with self.subTest(folder=folder.name):
                path = folder / asset
                stamp = path.stat().st_mtime_ns
                path.write_bytes(b"xyz")
                os.utime(path, ns=(stamp, stamp))
                self.asked.clear()
                self.assertFalse(self.update("cancel", source=source))
                self.assertEqual(self.asked[0].default, "cancel")
                self.assertEqual(path.read_bytes(), b"xyz")
                self.assertFalse((self.home / "app.new").exists())
                path.write_bytes(b"abc")

        installed = self.app / asset
        renamed = installed.with_name("renamed.bin")
        installed.rename(renamed)
        self.assertFalse(self.update("cancel", source=source))
        self.assertTrue(renamed.exists())
        renamed.unlink()
        self.assertFalse(self.update("cancel", source=source))
        self.assertTrue(self.update("update", source=source))
        self.assertEqual(installed.read_bytes(), b"abc")
        self.assertIn("keep me", (self.data / "wingsdesk_log.jsonl").read_text())

    def test_installing_from_a_clone_that_goes_on_from_the_installed_version(self):
        source = self.source("clone", "")
        git = ["git", "-c", "user.name=x", "-c", "user.email=x@x"]
        for command in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
            subprocess.run([*git, *command], cwd=source, check=True)
        (self.app / "BUILD_COMMIT").write_bytes(subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source))
        self.assertFalse(self.update("cancel", source=source))
        self.unchanged()
        self.asked.clear()
        self.assertTrue(self.update("update", source=source))   # same commit, other files: asks first
        self.assertIn("were changed after the installation", " ".join(self.asked[0].details))
        self.asked.clear()
        self.assertTrue(self.update(source=source))   # the same one again: a repair
        self.assertIn("installed again to repair", self.text)
        self.assertEqual(self.asked, [])
        (source / "VERSION").write_text("new")
        subprocess.run([*git, "commit", "-qam", "y"], cwd=source, check=True)
        self.assertTrue(self.update(source=source))
        self.assertEqual(self.asked, [])
        self.fetch.assert_not_called()

    # -- agents and windows -----------------------------------------------------------------------------------------

    def test_three_agents_are_named_and_no_leaves_everything_running(self):
        window = self.window()
        agents = [self.agent("claude-1"), self.agent("claude-2"), self.agent("codex")]
        self.state(**{"claude-2": "working", "codex": "sleeping"})
        (self.data / "hosting").touch()
        self.assertFalse(self.update("cancel", during=lambda: self.fail("downloaded")))
        self.assertEqual(self.asked[0].text, "Stop these agents and update now?")
        self.assertEqual(self.asked[0].details[1:], (
            "@claude-1 is idle", "@claude-2 is working", "@codex may be working (Agent status uncertain)",
            "The WingsDesk window is open. It closes for the update.",
            "You host a team channel: your teammates are disconnected until WingsDesk is open again."))
        for part in ("Nothing was updated", "they have to be stopped first", "Let them finish, then run wingsdesk update again"):
            self.assertIn(part, self.text)
        self.assertTrue(all(p.poll() is None for p in (window, *agents)))
        self.unchanged()

    def test_yes_stops_all_updates_and_opens_again(self):
        window = self.window()
        agents = [self.agent("claude-1"), self.agent("claude-2"), self.agent("codex")]
        self.state(**{"claude-2": "working"})
        (self.data / "hosting").touch()
        self.assertTrue(self.update("update"))
        self.updated()
        for process in (window, *agents):
            self.assertEqual(process.wait(5), 0)
        self.assertEqual(self.finished, [True])
        self.assertEqual((self.data / "asked").read_text(), "(True,)")   # the window doesn't ask about teammates again
        self.assertIn("Stopped: @claude-1, @claude-2, @codex.", self.text)

    def test_only_the_window(self):
        window = self.window()
        self.assertTrue(self.update("update"))
        self.assertEqual(self.asked[0].text, "Close WingsDesk and update now?")
        self.assertEqual(window.wait(5), 0)
        self.assertEqual((self.data / "asked").read_text(), "()")

    def test_agents_that_outlived_the_window(self):
        window, agent = self.window(), self.agent()
        os.kill(window.pid, signal.SIGKILL)   # a crash: the server stays too
        window.wait()
        self.assertTrue(self.update("update"))
        self.assertIn("A WingsDesk chat server is running without a window. It stops for the update.", self.asked[0].details)
        self.assertEqual(agent.wait(5), 0)
        self.assertEqual(programs.running(self.app), [])
        self.updated()

    def test_an_agent_without_window_and_server(self):
        agent = self.agent()
        self.assertTrue(self.update("update"))
        self.assertIn("@claude may be working", self.asked[0].details[1])
        self.assertEqual(agent.wait(5), 0)
        self.updated()

    def test_the_list_of_agents_from_before_a_power_cut(self):
        agent = self.agent()
        agent.kill()
        agent.wait()
        self.assertTrue(self.update())   # nothing runs, so nothing is asked and nothing waits
        self.updated()

    def test_an_agent_that_does_not_stop(self):
        window, agent = self.window(), self.agent("claude", "refuse")
        self.assertFalse(self.update("update", wait=1))
        self.assertIn("Not every agent could be stopped. @claude: it did not stop within 1 seconds", self.text)
        self.assertTrue(self.up.failed)
        self.assertIsNone(window.poll())
        self.assertIsNone(agent.poll())
        self.unchanged()
        self.said.clear()
        self.assertFalse(self.update(wait=1))   # and the next time it is still noticed
        self.assertIn(f"claude (process {agent.pid})", self.text)

    def test_an_agent_that_was_not_started_by_the_app_is_never_stopped(self):
        self.window()
        agent = self.agent("claude", "outside")
        self.assertFalse(self.update())
        self.assertIn(f"claude (process {agent.pid})", self.text)
        self.assertIsNone(agent.poll())
        self.unchanged()

    def test_an_agent_that_starts_during_the_download(self):
        self.window()
        self.assertFalse(self.update("update", "cancel", during=lambda: self.agent("codex")))
        self.assertEqual(self.asked[1].details[0], "Something changed in the meantime. This is running now:")
        self.assertIn("@codex is idle", self.asked[1].details)
        self.assertIn("codex", live_instances(self.data))
        self.unchanged()

    def test_an_agent_that_gets_work_during_the_download(self):
        self.window()
        agent = self.agent()
        self.assertFalse(self.update("update", "cancel", during=lambda: self.state(claude="working")))
        self.assertIn("@claude is working", self.asked[1].details)
        self.assertIsNone(agent.poll())
        self.unchanged()

    def test_unsaved_text_keeps_the_window_open(self):
        window = self.window()
        self.agent()
        (self.data / "stay").touch()
        self.assertFalse(self.update("update", window_wait=1))
        self.assertIn("WingsDesk stayed open. Save your text there", self.text)
        self.assertIn("Stopped: @claude", self.text)
        self.assertIsNone(window.poll())
        self.assertEqual(self.opened, [])
        self.assertFalse((self.data / ".desktop/confirm-quit").exists())   # it does not quit later by surprise
        self.unchanged()

    def test_another_project_window_and_its_agent(self):
        other = self.user / "other project/data"
        other.mkdir(parents=True)
        self.window()
        (other.parent / "config").mkdir()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        (other.parent / "config/config.toml").write_text(f"[server]\nport = {port}\n")
        (other / "states.json").write_text('{"claude": "working"}')
        second = self.window("--data-dir", str(other), "--port", str(port), data=other)
        agent = self.agent("claude", "ok", "--data-dir", str(other))
        self.assertTrue(self.update("update"))
        self.assertIn("@claude is working", self.asked[0].details)
        self.assertIn("2 WingsDesk windows are open. They close for the update.", self.asked[0].details)
        self.assertEqual((second.wait(5), agent.wait(5)), (0, 0))
        self.assertIn("Open your other project windows again", self.text)

    def test_another_installation_is_left_alone(self):
        real, self.app = self.app, self.user / "second copy"
        shutil.copytree(real, self.app)
        (self.user / "data").mkdir()
        (self.user / "config").mkdir()
        shutil.copy(self.home / "config/config.toml", self.user / "config")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            (self.user / "config/config.toml").write_text(f"[server]\nport = {s.getsockname()[1]}\n")
        (self.user / "data/states.json").write_text("{}")
        window = self.window(data=self.user / "data")
        agent = self.start("wrapper.py", "claude", "claude", "ok")
        self.app = real
        self.assertTrue(self.update())
        self.assertEqual((window.poll(), agent.poll()), (None, None))
        self.updated()

    # -- things that go wrong ---------------------------------------------------------------------------------------

    def test_download_cut_off(self):
        window, agent = self.window(), self.agent()
        good = self.source("new", NEW)
        archive = Path(shutil.make_archive(str(self.user / "new"), "zip", self.user, good.name))
        archive.write_bytes(archive.read_bytes()[:-300])
        up = uf.Update(self.home, ask=self.ask("update"), say=self.said.append, again="try", wait=5)
        with mock.patch("builtins.print"):
            self.assertFalse(up.run(None, lambda: ia.newest(archive.as_uri()), None, None))
        self.assertIn("The newest version could not be downloaded", self.said[-1])
        self.assertIsNone(window.poll())
        self.assertIsNone(agent.poll())
        self.unchanged()

    def test_disk_full_is_noticed_before_anything_is_stopped(self):
        window, agent, copied = self.window(), self.agent(), []
        copy = shutil.copy2

        def full(a, b):
            copied.append(a)
            if len(copied) > 4:
                raise OSError(errno.ENOSPC, "No space left on device")
            return copy(a, b)
        with mock.patch.object(ia.shutil, "copy2", full):
            self.assertFalse(self.update("update"))
        self.assertIn("Is there enough free disk space?", self.text)
        self.assertEqual((window.poll(), agent.poll()), (None, None))
        self.unchanged()

    def test_the_folder_cannot_be_replaced(self):
        self.window()
        (self.app / ".tools").mkdir()
        rename = Path.rename

        def refuse(path, target):
            if path == self.home / "app.new":
                raise PermissionError(errno.EACCES, "Permission denied")
            return rename(path, target)
        with mock.patch.object(Path, "rename", refuse):
            self.assertFalse(self.update("update"))
        self.assertIn("could not be replaced: Permission denied", self.text)
        self.assertTrue((self.app / ".tools").is_dir())
        self.assertEqual(self.opened, [self.app])
        self.unchanged()

    def tools(self):
        python = self.app / ".tools/desktop-qt/bin/python"
        python.parent.mkdir(parents=True)
        python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        python.chmod(0o700)

    def test_a_new_version_that_cannot_be_set_up_is_taken_back(self):
        self.window()
        self.tools()
        self.assertFalse(self.update("update", finish=lambda app, opened: 1))
        self.assertIn("The version you had is back and works", self.text)
        self.assertEqual(self.opened, [self.app])
        self.assertTrue(self.up.failed)
        self.unchanged()
        self.assertTrue((self.app / ".tools/desktop-qt").is_dir())
        self.processes.append(subprocess.Popen([str(self.app / ".tools/desktop-qt/bin/python"), str(self.app / "desktop.py")]))
        self.until(lambda: ia.held(self.data, ".desktop/instance.lock"), "the old version")

    def test_two_updates_at_once(self):
        inner = []

        def second():
            with self.assertRaisesRegex(ia.InstallError, "Another update is already running"):
                uf.Update(self.home, ask=None, say=inner.append, again="").run(None, None, None, None)
        self.assertTrue(self.update(during=second))
        self.updated()

    def test_ctrl_c_while_downloading(self):
        window = self.window()

        def stop():
            raise KeyboardInterrupt
        self.assertFalse(self.update("update", during=stop))
        self.assertIn("Stopped. Nothing was updated.", self.text)
        self.assertIsNone(window.poll())
        self.unchanged()

    # -- the power goes off -------------------------------------------------------------------------------------------

    def test_a_start_after_a_power_cut_uses_the_complete_version(self):
        for broken in (False, True):
            with self.subTest(broken=broken):
                shutil.rmtree(self.home)
                shutil.rmtree(self.user / "old")
                shutil.rmtree(self.user / "new", ignore_errors=True)
                ia.install(self.source("old", OLD), self.home)
                self.tools()
                ia.stage(self.source("new", NEW), self.home)
                (self.home / ia.UPDATING).touch()
                ia.swap(self.home)
                if broken:
                    (self.app / "broken").touch()
                with mock.patch.object(ia.former_name, "only_server", return_value=contextlib.nullcontext(False)):
                    self.assertFalse(ia.settle(self.app))   # an update that is still going on is left alone
                self.assertEqual(ia.settle(self.app), broken)
                self.assertEqual((self.app / "VERSION").read_text(), "old" if broken else "new")
                self.assertTrue((self.app / ".tools/desktop-qt").is_dir())
                self.assertFalse((self.home / ia.UPDATING).exists())
                self.assertFalse(ia.settle(self.app))

    # -- the terminal ---------------------------------------------------------------------------------------------------

    def terminal(self, typed, *flags):
        """The real command in a terminal of its own. Returns (exit code, everything it showed)."""
        import pty
        code = START + f'''
from pathlib import Path
from wingsdesk.desktop import install_app as ia, installer, updates
updates._fetch = lambda branch, page=1: [{{"sha": {NEW!r}, "parents": [{{"sha": {OLD!r}}}], "commit": {{"message": "x"}}}}]
ia.ZIP = {self.archive.as_uri()!r}
ia.finish = lambda app: __import__("subprocess").CompletedProcess([], 0)
sys.argv = ["install_desktop.py", "--download", "--no-launch", *{flags!r}]
installer.main()
'''
        pid, fd = pty.fork()
        if not pid:
            signal.signal(signal.SIGINT, signal.SIG_DFL)  # as in a terminal; a test run in the background ignores Ctrl+C
            os.execv(sys.executable, [sys.executable, "-B", "-c", code])
        shown, sent, end = b"", False, time.time() + 120
        with contextlib.suppress(OSError):
            while select.select([fd], [], [], max(0, end - time.time()))[0] and (part := os.read(fd, 4096)):
                shown += part
                if b"[y/N]" in shown and not sent:
                    sent = True
                    os.write(fd, typed)
        if time.time() >= end:
            os.kill(pid, signal.SIGKILL)
        os.close(fd)
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), shown.decode()

    def test_the_answers_in_a_terminal(self):
        new = self.source("new", NEW)
        self.archive = Path(shutil.make_archive(str(self.user / "new"), "zip", self.user, new.name))
        window, agent = self.window(), self.agent()
        for typed in (b"\n", b"n\n", b"maybe\n", b"\x04", b"\x03"):
            with self.subTest(typed):
                code, shown = self.terminal(typed)
                self.assertEqual(code, 1)
                self.assertIn("Stop this agent and update now? [y/N]", shown)
                self.assertIn("Nothing was updated. Running agents use the program files", shown)
                self.assertNotIn("Traceback", shown)
                self.assertEqual((window.poll(), agent.poll()), (None, None))
                self.unchanged()
        code, shown = self.terminal(b"y\n")
        self.assertEqual(code, 0, shown)
        self.assertIn("Updated to WingsDesk new (bbbbbbbbbb)", shown)
        self.updated()

    def test_a_script_has_to_agree_in_advance(self):
        self.window()
        ask = uf.terminal_ask(False)
        with mock.patch.object(uf.sys, "stdin", None), mock.patch("builtins.print") as said:
            self.assertEqual(ask(uf.quit_flow.Dialog("Go on?", (), ())), "cancel")
            self.assertIn("--yes", str(said.mock_calls))
            self.assertEqual(uf.terminal_ask(True)(uf.quit_flow.Dialog("Go on?", (), ())), "update")


class Programs(unittest.TestCase):
    """How the other systems list their programs: one text for a whole command."""
    app = Path("/Users/Ann Lee/.wingsdesk/app")

    def test_from_ps(self):
        py = f"{self.app}/.tools/desktop-qt/bin/python"
        found = programs.running(self.app, [
            (10, 1, f"{py} {self.app}/desktop.py", ""), (11, 10, f"{py} {self.app}/run.py", ""),
            (12, 1, f"{py} {self.app}/wrapper.py claude --desktop-session new --data-dir /Users/Ann Lee/x y/data --port 20001 --background", ""),
            (13, 12, "tmux attach", ""), (14, 1, f"{py} /Users/Ann Lee/dev/wrapper.py claude", ""),
            (15, 1, f"{py} {self.app}/install_desktop.py --download", ""), (16, 1, f"vim {self.app}/run.python", "")])
        self.assertEqual([(p.pid, p.kind, p.agent, p.data, p.port) for p in found],
                         [(10, "window", "", "", 0), (11, "server", "", "", 0), (12, "agent", "claude", "/Users/Ann Lee/x y/data", 20001)])

    def test_python_that_starts_itself_again_is_one_program(self):
        command = f'"C:\\py.exe" "{self.app}/wrapper.py" "codex" "--data-dir" "C:\\Ann Lee\\data"'
        found = programs.running(self.app, [(20, 1, command, ""), (21, 20, command, "")])
        self.assertEqual([(p.pid, p.agent, p.data) for p in found], [(20, "codex", "C:\\Ann Lee\\data")])


if __name__ == "__main__":
    unittest.main()
