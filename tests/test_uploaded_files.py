"""An uploaded file is deleted together with the last message that uses it, on every way a message can go (as in Slack).

Only temporary folders. The table: each way to remove x who else still uses the file.
"""
import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest import mock
import uuid

from tests.own_channels import TMP, App, wait
from tests.page_socket import Page
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.store import MessageStore
from wingsdesk.server.uploaded_files import LIST, UploadedFiles, names


def attached(name, label="plan.pdf"):
    return [dict(name=label, url="/uploads/" + name, kind="file")]


class Stores(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.up, self.data = self.dir / "uploads", self.dir / "data"
        self.up.mkdir()
        self.data.mkdir()
        self.open()

    def open(self):
        self.files = UploadedFiles(self.up, self.data)
        self.chat, self.jobs = MessageStore(str(self.data / "log.jsonl")), JobStore(str(self.data / "jobs.json"))
        self.chat.files = self.jobs.files = self.files

    def upload(self, name=None):
        name = name or uuid.uuid4().hex + ".pdf"
        (self.up / name).write_text("x")
        return name

    def there(self, name):
        self.files.wait()
        return (self.up / name).exists()

    def message(self, name, channel="one"):
        return self.chat.add("Maya", "look", channel=channel, attachments=attached(name))

    def job(self, name):
        job = self.jobs.create("A job", "job", "one", "Maya")["id"]
        self.jobs.add_message(job, "Maya", "look", attachments=attached(name))
        return job

    # {way: (put a message with this file, then remove it)}
    def ways(self):
        return {
            "one message": (self.message, lambda m: self.chat.delete([m["id"]])),
            "Clear chat": (self.message, lambda m: self.chat.clear("one")),
            "every channel cleared": (self.message, lambda m: self.chat.clear()),
            "deleted channel": (self.message, lambda m: self.chat.delete_channel("one")),
            "deleted job": (self.job, lambda j: self.jobs.delete(j)),
            "deleted message of a job": (self.job, lambda j: self.jobs.delete_message(j, 0)),
            "job moved to the members": (self.job, lambda j: self.jobs.hand_over(self.jobs.get(j), "room", 1, "team")),
        }

    # {who still uses it: put that there}
    def users(self):
        write = lambda file, data: lambda n: (self.data / file).write_text(json.dumps(data(n)))
        return {
            "nobody": lambda n: None,
            "another message": lambda n: self.message(n, "general"),
            "a job": self.job,
            "words of a message": lambda n: self.chat.add("claude", f"see /uploads/{n} again", channel="general"),
            "description of a job": lambda n: self.jobs.create("x", "job", "general", "Maya", body=f"![plan](/uploads/{n})"),
            "a rule": write("rules.json", lambda n: {"epoch": 1, "rules": [dict(id=1, text=f"as in /uploads/{n}")]}),
            "a summary": write("summaries.json", lambda n: {"one": dict(text=f"/uploads/{n}")}),
            "a proof": write("expectations.json", lambda n: {"points": [dict(reports=[dict(proof=f"(/uploads/{n})")])]}),
            "a session's result": write("session_runs.json", lambda n: [dict(id=1, result=f"/uploads/{n}.")]),
            "a schedule": write("schedules.json", lambda n: [dict(id="a", prompt=f"/uploads/{n}")]),
            "a kept copy of a damaged file": lambda n: (self.data / "jobs.json.damaged-1").write_text(f'[{{"url": "/uploads/{n}"'),
            "a damaged line of the chat": lambda n: (self.data / "log.jsonl.damaged-lines").write_text(f'{{"url": "/uploads/{n}"\n'),
        }

    def test_every_way_and_every_other_user(self):
        for way, user in itertools.product(self.ways(), self.users()):
            if way == "every channel cleared" and user in ("another message", "words of a message"):
                continue  # they go too
            with self.subTest(way, used_by=user):
                self.setUp()
                name, other = self.upload(), self.upload()
                put, remove = self.ways()[way]
                item = put(name)
                self.message(other, "general")
                self.users()[user](name)
                self.assertTrue(remove(item) is not None or way in ("Clear chat", "every channel cleared", "deleted channel"))
                self.assertEqual(self.there(name), user != "nobody")
                self.assertEqual(self.there(other), way != "every channel cleared", "a file of another message")
                self.assertFalse((self.data / LIST).exists())
                self.doCleanups()

    def test_the_last_of_several(self):
        name = self.upload()
        rows = [self.message(name) for _ in range(4)]
        for row in rows[:-1]:
            self.chat.delete([row["id"]])
            self.assertTrue(self.there(name))
        self.chat.delete([rows[-1]["id"]])
        self.assertFalse(self.there(name))

    def test_the_last_message_goes_while_a_look_is_running(self):
        """The look still found the file in use. Its second message goes before the look has ended: the next look deletes the file."""
        name = self.upload()
        first, second, look = self.message(name), self.message(name), self.files._used

        def used(waiting):
            found = look(waiting)
            self.files._used = look
            self.assertEqual(found, {name})
            self.chat.delete([second["id"]])
            return found
        self.files._used = used
        self.chat.delete([first["id"]])
        self.files.wait()  # the first look, which asks for the second
        self.assertFalse(self.there(name))
        self.assertFalse((self.data / LIST).exists())

    def test_a_look_between_the_list_and_the_save(self):
        """Another deletion's look runs when the name is on the list already and the message is not gone yet."""
        name = self.upload()
        rows = [self.message(name)]
        with self.files.releasing(rows):
            self.files.sweep()
            self.assertTrue((self.up / name).exists())
            self.chat.files = None
            self.chat.delete([rows[0]["id"]])
        self.assertFalse(self.there(name))
        self.assertFalse((self.data / LIST).exists())

    def test_two_at_once(self):
        name = self.upload()
        self.chat.delete([self.message(name)["id"], self.message(name)["id"]])
        self.assertFalse(self.there(name))

    def test_the_file_can_not_be_deleted(self):
        """The message goes all the same, the log says it, and the next start tries again."""
        gone, stuck = self.upload(), self.upload()
        (self.up / gone).unlink()
        for name in (gone, stuck):
            with self.subTest(name == gone and "missing" or "read-only folder"):
                row = self.message(name)
                with mock.patch.object(Path, "unlink", autospec=True, side_effect=self.refuse(stuck)):
                    self.assertEqual(self.chat.delete([row["id"]]), [row["id"]])
                    if name == stuck:
                        with self.assertLogs("wingsdesk.server.uploaded_files", "WARNING") as said:
                            self.chat.delete([self.message(name)["id"]])
                            self.files.wait()
                        self.assertIn(stuck, str(said.output))
                    self.files.wait()
                self.assertEqual(self.chat.get_recent(9), [])
        self.assertTrue(self.there(stuck))
        self.open()
        self.files.later()
        self.assertFalse(self.there(stuck))
        self.assertFalse((self.data / LIST).exists())

    @staticmethod
    def refuse(name):
        real = Path.unlink

        def unlink(path, missing_ok=False):
            if path.name == name:
                raise PermissionError(13, "Permission denied")
            return real(path, missing_ok=missing_ok)
        return unlink

    @unittest.skipIf(os.geteuid() == 0, "root may delete everything")
    def test_a_folder_that_is_really_read_only(self):
        name = self.upload()
        row = self.message(name)
        self.up.chmod(0o500)
        try:
            self.assertEqual(self.chat.delete([row["id"]]), [row["id"]])
            self.assertTrue(self.there(name))
        finally:
            self.up.chmod(0o700)

    def test_the_list_can_not_be_saved(self):
        name = self.upload()
        row = self.message(name)
        with mock.patch("wingsdesk.server.uploaded_files.write_json", side_effect=OSError(28, "full")):
            self.assertEqual(self.chat.delete([row["id"]]), [row["id"]])
        self.assertTrue(self.there(name), "left behind, never the other way round")

    def test_the_messages_can_not_be_saved(self):
        for way, (put, remove) in self.ways().items():
            with self.subTest(way):
                name = self.upload()
                item = put(name)
                store = self.chat if isinstance(item, dict) else self.jobs
                with mock.patch.object(store, "_snapshot", side_effect=OSError(28, "full")), self.assertRaises(OSError):
                    remove(item)
                self.assertTrue(self.there(name))
                self.files.later()  # the next start
                self.assertTrue(self.there(name), "the message is still there, so its file stays")

    def test_a_stop_at_every_moment(self):
        """Killed after the list, after the messages, or between the files: the next start finishes it, and never deletes too much."""
        for moment in ("before the messages", "after the messages", "between the files"):
            with self.subTest(moment):
                self.setUp()
                first, second = self.upload(), self.upload()
                rows = [self.message(first), self.message(second)]
                with mock.patch.object(self.files, "later"):  # the process is gone before this
                    if moment == "before the messages":
                        with mock.patch.object(self.chat, "_rewrite_jsonl", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                            self.chat.clear("one")
                    else:
                        self.chat.delete([r["id"] for r in rows])
                if moment == "between the files":
                    (self.up / first).unlink()
                self.open()
                self.files.later()
                self.assertEqual(self.there(second), moment == "before the messages")
                self.assertEqual(self.there(first), moment == "before the messages")
                self.assertFalse((self.data / LIST).exists())
                self.doCleanups()

    def test_somebody_who_listens_fails(self):
        """The messages are gone all the same, and whoever cleared them can tell every window."""
        heard = []
        self.chat.on_delete(lambda ids: 1 / 0)
        self.chat.on_delete(heard.extend)
        for remove in (lambda m: self.chat.clear("one"), lambda m: self.chat.delete([m["id"]])):
            row = self.message(self.upload())
            remove(row)
            self.assertEqual((self.chat.get_recent(9), heard.pop()), ([], row["id"]))

    def test_something_that_can_not_be_read(self):
        """Then nobody knows who uses the file: it stays, and the next start looks again."""
        name = self.upload()
        row = self.message(name)
        real = Path.read_bytes
        with mock.patch.object(Path, "read_bytes", autospec=True, side_effect=lambda p: (_ for _ in ()).throw(PermissionError(13, "no")) if p.name == "jobs.json" else real(p)):
            self.jobs.create("x", "job", "one", "Maya")
            self.chat.delete([row["id"]])
            self.assertTrue(self.there(name))
        self.files.later()
        self.assertFalse(self.there(name))

    def test_only_uploads(self):
        """Nothing outside the folder, whatever stands in a message or in the list."""
        secret = self.dir / "secret.txt"
        secret.write_text("x")
        for url in ("/uploads/../secret.txt", "/uploads/%2e%2e/secret.txt", "/uploads/", "/uploads/.", "/uploads/..", "/uploads/.hidden", "/uploads/a/b", str(secret),
                    "https://example.org/uploads/x.png", "/api/sharing/one/files/x", None, 5, ["/uploads/x"]):
            self.assertEqual(names([dict(attachments=[dict(url=url)])]), set(), url)
        for odd in (None, 5, "x", {"attachments": None}, {"attachments": 5}, {"attachments": [None, 5, {}]}):
            self.assertEqual(names([odd]), set())
        (self.data / LIST).write_text(json.dumps(["../secret.txt", 5, None, "..", "x"]))
        self.files.later()
        self.files.wait()
        self.assertTrue(secret.exists())
        for text in ("", "{", "{}", "5"):
            (self.data / LIST).write_text(text)
            self.files.later()
            self.files.wait()

    def test_a_link_is_removed_and_not_what_it_leads_to(self):
        kept = self.dir / "original.pdf"
        kept.write_text("x")
        name = uuid.uuid4().hex + ".pdf"
        (self.up / name).symlink_to(kept)
        self.chat.delete([self.message(name)["id"]])
        self.assertFalse(self.there(name))
        self.assertTrue(kept.exists())

    def test_a_long_history(self):
        with (self.data / "log.jsonl").open("w") as log:
            for n in range(60000):
                log.write(json.dumps(dict(id=n, sender="Maya", text="word " * 60, channel="one" if n % 60 == 0 else "general",
                                          attachments=attached(f"{n:032x}.pdf") if n % 60 == 0 else [])) + "\n")
        self.open()
        for n in range(0, 60000, 60):
            self.upload(f"{n:032x}.pdf")
        kept = self.upload()
        began = time.monotonic()
        self.chat.clear("one")
        self.files.wait()
        self.assertEqual([p.name for p in self.up.iterdir()], [kept])
        self.assertLess(time.monotonic() - began, 30)


class Running(unittest.TestCase):
    """The real app: the ways a person has, and a restart."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="files-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)
        cls.up = cls.app.root / "up"

    def test_each_way(self):
        app = self.app
        ways = {
            "delete": lambda n, m: dict(type="delete", ids=[m]), "/clear": lambda n, m: dict(type="message", text="/clear", channel=n, sender="Maya"),
            "channel": lambda n, m: dict(type="channel_delete", name=n)}
        for n, (way, event) in enumerate(ways.items()):
            for restart in (False, True):
                with self.subTest(way, restart_before=restart):
                    channel, name, shared = f"files-{n}-{int(restart)}", uuid.uuid4().hex + ".png", uuid.uuid4().hex + ".png"
                    self.up.mkdir(exist_ok=True)
                    for file in (name, shared):
                        (self.up / file).write_text("x")
                    with Page(app) as page:
                        page.send(dict(type="channel_create", name=channel))
                        page.send(dict(type="message", text="a", channel=channel, sender="Maya", attachments=attached(name) + attached(shared)))
                        page.send(dict(type="message", text="b", channel="general", sender="Maya", attachments=attached(shared)))
                    number = app.ok("GET", f"/api/messages?channel={channel}")[-1]["id"]
                    if restart:
                        app.stop()
                        app.start()
                    with Page(app) as page:
                        page.send(event(channel, number))
                    wait(lambda: not (self.up / name).exists(), way)
                    self.assertTrue((self.up / shared).exists())

    def test_a_job(self):
        app = self.app
        for permanent in (True, False):
            name = uuid.uuid4().hex + ".png"
            self.up.mkdir(exist_ok=True)
            (self.up / name).write_text("x")
            job = app.ok("POST", "/api/jobs", dict(title="A job", channel="one", created_by="Maya"))["id"]
            app.ok("POST", f"/api/jobs/{job}/messages", dict(text="look", sender="Maya", attachments=attached(name)))
            app.ok("DELETE", f"/api/jobs/{job}" + "?permanent=true" * permanent)
            if permanent:
                wait(lambda: not (self.up / name).exists(), "deleted job")
            else:
                time.sleep(.5)
                self.assertTrue((self.up / name).exists(), "a closed job keeps its files")
                app.ok("DELETE", f"/api/jobs/{job}/messages/0")
                wait(lambda: not (self.up / name).exists(), "deleted message of a job")


if __name__ == "__main__":
    unittest.main()
