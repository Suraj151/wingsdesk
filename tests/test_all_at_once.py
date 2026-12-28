"""Several windows and agents do things in the same second: nothing of the others is lost, no number is given twice, every file can be
read, and after a restart everything is as the pages last showed it."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import random
import subprocess
import tempfile
import unittest
import zipfile

from tests.own_channels import TMP, App
from tests.page_socket import Agent, Page

AT_ONCE, EACH = 6, 12


class AllAtOnce(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="once-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)

    def setUp(self):
        self.agents = [Agent(self.app), Agent(self.app, "codex")]

    def at_once(self, *works):
        """Each work(page, n) in its own window, all of them together. -> what they gave"""
        def run(job):
            k, work = job
            with Page(self.app) as page:
                return [work(page, f"{k}-{n}") for n in range(EACH)]
        jobs = list(enumerate(works * max(1, AT_ONCE // len(works))))
        with ThreadPoolExecutor(len(jobs)) as pool:
            return [row for rows in pool.map(run, jobs) for row in rows]

    def everything(self):
        ok = self.app.ok
        rules = ok("GET", "/api/rules")
        with Page(self.app) as page:
            settings = next(e["data"] for e in page.first if e["type"] == "settings")
        return dict(messages=ok("GET", "/api/messages?limit=5000"), jobs=ok("GET", "/api/jobs"), rules=rules["rules"] if isinstance(rules, dict) else rules,
                    schedules=ok("GET", "/api/schedules"), channels=settings["channels"])

    def sound(self):
        """Numbers once, no damaged file, no error in the log, and the same after a restart."""
        before = self.everything()
        for kind in ("messages", "jobs", "rules", "schedules"):
            twice = [i for i, n in Counter(row["id"] for row in before[kind]).items() if n > 1]
            self.assertEqual(twice, [], kind)
        self.app.stop()
        self.assertNotIn("Traceback", self.app.log())
        data = self.app.root / "data"
        self.assertEqual([p.name for p in data.iterdir() if "damaged" in p.name], [])
        self.app.start()
        after = self.everything()
        for kind in before:
            self.assertEqual(before[kind], after[kind], kind)
        return after

    def say(self, page, text, channel="one", **more):
        page.send(dict(type="message", text=text, channel=channel, sender="Maya", **more))
        return text

    def test_messages_jobs_rules_and_schedules(self):
        app = self.app

        def job(page, n):
            made = app.ok("POST", "/api/jobs", dict(title=f"job {n}", channel="two", created_by="Maya"))["id"]
            app.ok("POST", f"/api/jobs/{made}/messages", dict(text=f"in {n}", sender="Maya"))
            app.ok("PATCH", f"/api/jobs/{made}", dict(status="open"))
            return f"job {n}"

        def rule(page, n):
            page.send(dict(type="rule_propose", text=f"rule {n}", author="Maya", channel="three"))
            return f"rule {n}"

        def schedule(page, n):
            app.ok("POST", "/api/schedules", dict(prompt=f"later {n}", targets=["claude"], channel="one", spec="every 9h", created_by="Maya"))
            return f"later {n}"

        said = self.at_once(lambda p, n: self.say(p, f"said {n}"), job, rule, schedule, lambda p, n: self.agents[0].call("chat_send", message=f"agent {n}", channel="one") and f"agent {n}",
                            lambda p, n: self.agents[1].call("chat_summary", action="write", text=f"summary {n}", channel="one") and None)
        got = self.sound()
        texts = Counter([m["text"] for m in got["messages"]] + [j["title"] for j in got["jobs"]] + [r["text"] for r in got["rules"]] + [s["prompt"] for s in got["schedules"]])
        self.assertEqual({t: texts[t] for t in said if t and texts[t] != 1}, {})
        self.assertTrue(all(len(j["messages"]) == 1 for j in got["jobs"] if j["title"].startswith("job ")))

    def test_clear_and_delete_while_others_write(self):
        """Only the cleared channel is emptied; what is written elsewhere stays, and what came after the clear is there."""
        rng = random.Random(4)

        def clears(page, n):
            self.say(page, "/clear", "two")

        def deletes(page, n):
            rows = self.app.ok("GET", "/api/messages?channel=three&limit=500")
            if rows:
                page.send(dict(type="delete", ids=[rng.choice(rows)["id"], 10**9]))

        kept = self.at_once(lambda p, n: self.say(p, f"stays {n}"), lambda p, n: self.say(p, f"goes {n}", "two") and None, clears, lambda p, n: self.say(p, f"some {n}", "three") and None, deletes, deletes)
        with Page(self.app) as page:
            self.say(page, "/clear", "two")
            self.say(page, "after", "two")
        rows = self.sound()["messages"]
        self.assertEqual([m["text"] for m in rows if m["channel"] == "two"], ["after"])
        texts = Counter(m["text"] for m in rows)
        self.assertEqual([t for t in kept if t and texts[t] != 1], [])

    def test_a_channel_goes_or_gets_a_name_while_others_write_in_it(self):
        """A message is in a channel that exists, or it was refused; it never waits in a channel that nobody can open."""
        for way in ("deleted", "renamed"):
            with self.subTest(way):
                name = f"short-{way}"
                with Page(self.app) as page:
                    page.send(dict(type="channel_create", name=name))
                    self.say(page, "first", name)

                def change(page, n):
                    if n.endswith("-3"):
                        page.send(dict(type="channel_delete", name=name) if way == "deleted" else dict(type="channel_rename", old_name=name, new_name="long-" + way))

                def writes(page, n):
                    self.app.call("POST", "/api/jobs", dict(title=f"{way} {n}", channel=name, created_by="Maya"))
                    self.say(page, f"{way} {n}", name)

                self.at_once(change, writes, writes)
                got = self.sound()
                self.assertNotIn(name, got["channels"])
                lost = {row["channel"] for kind in ("messages", "jobs", "schedules") for row in got[kind]} - set(got["channels"])
                self.assertEqual(lost, set())
                if way == "renamed":
                    self.assertEqual([m["text"] for m in got["messages"] if m["channel"] == "long-renamed"][0], "first")

    def test_the_same_archive_from_every_window(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("manifest.json", '{"schema_version": 1}')
            z.writestr("messages.jsonl", "\n".join(json.dumps(dict(uid=f"z{n}", sender="Ann", text=f"old {n}", channel="came", timestamp=1.0)) for n in range(300)))
        from tests.test_archive_import import Running
        answers = self.at_once(lambda p, n: (Running.upload(self, out.getvalue())[0], self.say(p, f"meanwhile {n}"))[0])
        self.assertEqual(set(answers) - {200, 409}, set())
        texts = Counter(m["text"] for m in self.sound()["messages"])
        self.assertEqual([n for n in range(300) if texts[f"old {n}"] != 1], [])
        self.assertEqual(sum(n for t, n in texts.items() if t.startswith("meanwhile")), AT_ONCE * EACH)


if __name__ == "__main__":
    unittest.main()
