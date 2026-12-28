"""An archive that is damaged, made by hand or by another version: nothing is lost here, nothing is half imported, the page always gets
an answer. And what comes in means the same as where it came from: rules hold where they held, cards lead to the same thing."""
import io
import itertools
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import zipfile

from tests.own_channels import TMP, App
from tests.page_socket import Page
from wingsdesk.server import archive
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore, applies
from wingsdesk.server.store import MessageStore
from wingsdesk.server.summaries import SummaryStore

FILE = dict(messages="messages.jsonl", jobs="jobs.json", rules="rules.json", summaries="summaries.json")
# One good record of each kind; the table puts each wrong value into each of its fields.
GOOD = dict(
    messages=dict(id=3, uid="m-1", sender="Ann", text="hello", type="chat", timestamp=100.0, time="10:00:00", channel="one", attachments=[dict(name="a.png", url="/uploads/a.png")],
                  metadata=dict(job_id=4), reply_to=1, reply_to_uid="m-0"),
    jobs=dict(id=4, uid="j-1", title="A job", type="job", body="b", status="open", channel="one", created_by="Ann", assignee="codex", created_at=100.0, updated_at=101.0,
              anchor_msg_id=3, anchor_message_uid="m-1", messages=[dict(id=0, uid="jm-1", sender="Ann", text="hi", timestamp=100.0, time="10:00:00", type="chat", attachments=[])]),
    rules=dict(id=5, uid="r-1", text="Be kind", author="Ann", reason="why", status="active", channels=["one"], created_at=100.0, archived_at=100.0),
    summaries=dict(uid="s-1", channel="one", text="All of it", author="Ann", updated_at=100.0))
WRONG = [None, 5, -1, 1e300, True, "", "x" * 300, "yesterday", [], [1], [None], {}, {"a": 1}, "h \ud83d", "<img src=x onerror=1>", "../..", "shared-abc", 10**40]


def zipped(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("manifest.json", files.pop("manifest", '{"schema_version": 1}'))
        for name, data in files.items():
            if not isinstance(data, (str, bytes)):
                data = "\n".join(map(json.dumps, data)) if name == "messages" else json.dumps(data)
            z.writestr(FILE[name], data)
    return out.getvalue()


class Import(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.open()
        self.store.add("Maya", "here before", channel="general")
        self.rules.propose("Mine", "Maya")
        self.jobs.create("My job", "job", "general", "Maya")
        self.channels = ["general"]

    def open(self):
        self.store, self.jobs = MessageStore(str(self.dir / "log.jsonl")), JobStore(str(self.dir / "jobs.json"))
        self.rules, self.summaries = RuleStore(str(self.dir / "rules.json")), SummaryStore(str(self.dir / "summaries.json"))
        self.stores = self.store, self.jobs, self.rules, self.summaries

    def load(self, blob):
        return archive.import_archive(blob, *self.stores, self.channels)

    def sound(self):
        """What was here is here, everything can be saved, sent and read again, and no file was damaged."""
        rows = [self.store.get_recent(999), self.jobs.list_all(), self.rules.list_all(), self.summaries.get_all()]
        self.assertEqual((rows[0][0]["text"], rows[1][0]["title"], rows[2][0]["text"]), ("here before", "My job", "Mine"))
        json.dumps(rows, allow_nan=False, ensure_ascii=False).encode()
        for m in rows[0]:
            self.assertTrue(isinstance(m["text"], str) and isinstance(m["sender"], str) and m["channel"] in self.channels, m)
            time.localtime(m["timestamp"])
        for j in rows[1]:
            self.assertIn(j["status"], ("open", "done", "archived"))
            self.assertIn(j["channel"], self.channels)
            self.assertTrue(all(isinstance(m["text"], str) and m["id"] == n for n, m in enumerate(j["messages"])))
        for r in rows[2]:
            self.assertIn(r["status"], ("pending", "active", "draft", "archived"))
        self.open()
        self.assertEqual(json.loads(json.dumps(rows)), json.loads(json.dumps([self.store.get_recent(999), self.jobs.list_all(), self.rules.list_all(), self.summaries.get_all()])))
        self.assertEqual([p.name for p in self.dir.iterdir() if "damaged" in p.name], [])

    def test_every_field_with_every_wrong_value(self):
        for kind, record in GOOD.items():
            for field, wrong in itertools.product(record, WRONG):
                with self.subTest(kind, field=field, value=repr(wrong)[:30]):
                    self.setUp()
                    report = self.load(zipped(**{kind: [{**record, field: wrong}]}))
                    self.assertTrue(report["ok"])
                    json.dumps(report).encode()
                    self.sound()
                    self.doCleanups()

    def test_records_that_are_none(self):
        for kind, wrong in itertools.product(GOOD, (None, 5, "x", [1], True)):
            with self.subTest(kind, value=wrong):
                self.setUp()
                other = {**GOOD[kind], "uid": "second", "text": "second", "channel": "two"}
                report = self.load(zipped(**{kind: [GOOD[kind], wrong, other]}))
                got = report["sections"][kind]
                self.assertEqual((got["created"], got["skipped"]), (2, 1))
                self.sound()
                self.doCleanups()

    def test_files_that_are_no_list(self):
        for kind, data in itertools.product(GOOD, ("", "{", '{"a": 1}', "5", "null", b"\xff\xfe\x00", "[" * 5000, "NaN")):
            with self.subTest(kind, data=data[:10]):
                before = [len(self.store.get_recent(99)), len(self.jobs.list_all()), len(self.rules.list_all()), self.summaries.get_all()]
                self.assertTrue(self.load(zipped(**{kind: data}))["ok"])
                self.assertEqual(before, [len(self.store.get_recent(99)), len(self.jobs.list_all()), len(self.rules.list_all()), self.summaries.get_all()])

    def test_not_an_archive(self):
        whole = bytearray(zipped(messages=[GOOD["messages"]] * 50))
        broken = bytes(whole[:60]) + bytes(b ^ 255 for b in whole[60:90]) + bytes(whole[90:])
        for name, blob in dict(empty=b"", words=b"no zip", cut=bytes(whole[:200]), broken=broken, no_manifest=self.bare()).items():
            with self.subTest(name):
                self.assertFalse(self.load(blob)["ok"])
        for manifest in ("[]", "5", "null", "{", b"\xff\xfe", '{"schema_version": "x"}', '{"schema_version": [1]}', '{"schema_version": 1.5}', '{"schema_version": 99}'):
            with self.subTest(manifest=manifest):
                self.assertFalse(self.load(zipped(manifest=manifest, messages=[GOOD["messages"]]))["ok"])
        self.assertEqual(len(self.store.get_recent(99)), 1)

    @staticmethod
    def bare():
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("messages.jsonl", "")
        return out.getvalue()

    def test_a_rule_holds_where_it_held(self):
        """A rule for one channel came in as a rule for every channel, and active."""
        cases = {"everywhere": ({}, None), "one": (dict(channels=["one"]), ["one"]), "two": (dict(channels=["one", "two"]), ["one", "two"]),
                 "older version": (dict(channel="one"), ["one"]), "older, everywhere": (dict(channel=""), None),
                 "team only": (dict(channels=[], teams={"shared-x": 3}), []), "damaged": (dict(channels="one"), []), "bad name": (dict(channels=["one", "Not one!"]), ["one"])}
        for (name, (more, places)), status in itertools.product(cases.items(), ("active", "draft", "pending", "archived")):
            with self.subTest(name, status=status):
                self.setUp()
                rule = {k: v for k, v in GOOD["rules"].items() if k != "channels"} | dict(status=status) | more
                self.load(zipped(rules=[rule]))
                for reopened in (False, True):
                    got = self.rules.list_all()[-1]
                    self.assertEqual(got.get("channels"), places)
                    self.assertEqual(got["status"], "archived" if places == [] else status)
                    self.assertEqual([applies(got, c) for c in ("one", "general")], [places is None or "one" in places, places is None])
                    self.open()
                self.doCleanups()

    def test_round_trip_of_rules(self):
        self.rules.bring_in([dict(uid="a", text="Only here", author="Maya", reason="", status="active", channels=["one"], created_at=1.0)])
        blob = archive.build_export(*self.stores)
        self.setUp()
        self.load(blob)
        self.assertEqual({r["text"]: r.get("channels") for r in self.rules.list_all()}["Only here"], ["one"])

    def test_cards_and_tags_lead_to_the_same_thing(self):
        """Number 4 of the archive is somebody else's number 4 here: a card there decided about the wrong rule."""
        for n in range(6):
            self.rules.propose(f"Mine {n}", "Maya")
            self.jobs.create(f"Mine {n}", "job", "general", "Maya")
        tags = [dict(type="job", id="4", name="A job", label="a"), dict(type="rule", id="5", name="Be kind", label="b"), dict(type="job", id="77", name="?", label="c"),
                dict(type="workspace", id="1", name="w", label="d"), dict(type="channel", id="one", name="one", label="e"), 5, dict(type=[1])]
        rows = [{**GOOD["messages"], "uid": f"m-{n}", "text": f"m-{n}", "metadata": meta} for n, meta in enumerate((
            dict(job_id=4), dict(rule_id=5, status="pending"), dict(job_id=77), dict(rule_id=77), dict(refs=tags), dict(job_id=[4]), dict(session_id=1, output_message_id=2, title="t")))]
        for time_ in ("first", "again, after the messages were deleted"):
            with self.subTest(time_):
                self.load(zipped(messages=rows, jobs=[GOOD["jobs"]], rules=[GOOD["rules"]]))
                job = next(j for j in self.jobs.list_all() if j["title"] == "A job")
                rule = next(r for r in self.rules.list_all() if r["text"] == "Be kind")
                got = {m["text"]: m for m in self.store.get_recent(999)}
                meta = lambda n: got[f"m-{n}"].get("metadata")
                self.assertEqual((meta(0)["job_id"], meta(1)["rule_id"]), (job["id"], rule["id"]))
                self.assertTrue(all(not (meta(n) or {}).keys() & {"job_id", "rule_id", "session_id", "output_message_id"} for n in (2, 3, 5, 6)))
                self.assertEqual([(t["type"], t["id"]) for t in meta(4)["refs"]], [("job", str(job["id"])), ("rule", str(rule["id"])), ("channel", "one")])
                self.assertEqual(got["m-1"]["reply_to"], got["m-0"]["id"])
                if time_ == "first":
                    self.assertEqual(job["anchor_msg_id"], got["m-1"]["id"])
                self.store.delete([m["id"] for m in got.values() if m["text"].startswith("m-")])

    def test_twice(self):
        blob = zipped(**{k: [v, v] for k, v in GOOD.items()})
        for created in (1, 0):
            sections = self.load(blob)["sections"]
            self.assertEqual({k: sections[k]["created"] for k in FILE}, dict.fromkeys(FILE, created))

    def test_a_save_that_fails_and_then_again(self):
        """The disk is full at each of the saves. What came is whole; the next try brings the rest, and nothing twice."""
        blob = zipped(**{k: [v] for k, v in GOOD.items()})
        for store, method in ((0, "_snapshot"), (1, "_snapshot"), (2, "_snapshot"), (3, "write")):
            with self.subTest(store):
                self.setUp()
                with mock.patch.object(self.stores[store], method, side_effect=OSError(28, "full")), self.assertRaises(Exception):
                    self.load(blob)
                self.sound()
                self.assertTrue(self.load(blob)["ok"])
                self.sound()
                self.assertEqual([len(self.store.get_recent(99)), len(self.jobs.list_all()), len(self.rules.list_all()), len(self.summaries.get_all())], [2, 2, 2, 1])
                self.doCleanups()


class Running(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="arch-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)

    def upload(self, blob):
        body = b'--B\r\nContent-Disposition: form-data; name="file"; filename="h.zip"\r\nContent-Type: application/zip\r\n\r\n' + blob + b"\r\n--B--\r\n"
        request = Request(f"http://127.0.0.1:{self.app.port}/api/import", body, {**self.app.desktop, "Content-Type": "multipart/form-data; boundary=B"})
        try:
            with urlopen(request, timeout=120) as answer:
                return answer.status, json.load(answer)
        except HTTPError as error:
            return error.code, json.load(error)

    def test_a_long_history_does_not_hold_the_app(self):
        """20 000 messages, 400 jobs with 20 messages each: the app answers others meanwhile, and the import is not one save for each."""
        messages = [{**GOOD["messages"], "uid": f"L{n}", "text": "word " * 40, "reply_to_uid": f"L{n - 1}"} for n in range(20000)]
        jobs = [{**GOOD["jobs"], "uid": f"J{n}", "messages": [dict(uid=f"J{n}-{k}", sender="Ann", text="hi", timestamp=1.0) for k in range(20)]} for n in range(400)]
        blob, slowest, done = zipped(messages=messages, jobs=jobs), [0], threading.Event()

        def others():
            while not done.is_set():
                began = time.monotonic()
                self.app.ok("GET", "/api/rules")
                slowest[0] = max(slowest[0], time.monotonic() - began)
        watcher = threading.Thread(target=others)
        watcher.start()
        began = time.monotonic()
        code, report = self.upload(blob)
        took = time.monotonic() - began
        done.set()
        watcher.join()
        print(f"\n  import {took:.1f} s, slowest other answer {slowest[0]:.2f} s", end=" ")
        self.assertEqual((code, report["sections"]["messages"]["created"], report["sections"]["jobs"]["messages_created"]), (200, 20000, 8000))
        self.assertLess(took, 60)
        self.assertLess(slowest[0], 3)

    def test_wrong_archives_get_an_answer_and_the_page_goes_on(self):
        with Page(self.app) as page:
            for name, blob in dict(words=b"x", list=zipped(manifest="[]"), jobs=zipped(jobs={"a": 1}), rules=zipped(rules=[7]), half=zipped(messages=[{**GOOD["messages"], "uid": "half", "text": "h \ud83d", "channel": "half"}])).items():
                with self.subTest(name):
                    self.assertIn(self.upload(blob)[0], (200, 400))
            page.send()
        self.assertEqual(self.app.ok("GET", "/api/messages?channel=half")[-1]["text"], "h \ufffd")
        with Page(self.app) as page:
            settings = next(e["data"] for e in page.first if e["type"] == "settings")
        self.assertIn("half", settings["channels"], "a new channel is in the list")

    @unittest.skipIf(os.geteuid() == 0, "root may write everywhere")
    def test_a_save_that_fails_says_what_to_do(self):
        data = self.app.root / "data"
        data.chmod(0o500)
        try:
            code, answer = self.upload(zipped(messages=[{**GOOD["messages"], "uid": "full"}]))
        finally:
            data.chmod(0o700)
        self.assertEqual(code, 507)
        self.assertIn("import the file again", answer["error"])
        self.assertEqual(self.upload(zipped(messages=[{**GOOD["messages"], "uid": "full"}]))[1]["sections"]["messages"]["created"], 1)


if __name__ == "__main__":
    unittest.main()
