"""A card is answered once: by two windows, twice in a row, after the rule was decided elsewhere, and after a restart."""
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.own_channels import TMP, App
from tests.page_socket import Agent

LOG = "wingsdesk_log.jsonl"
CARD = {"activate": ("resolve_rule_proposal", {"action": "activate"}), "draft": ("resolve_rule_proposal", {"action": "draft"}),
        "dismiss": ("resolve_rule_proposal", {"action": "dismiss"}), "demote": ("demote_rule_proposal", {})}
KEPT = {"activate": "active", "draft": "draft", "dismiss": None, "demote": None}


class Cards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="cards-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)
        cls.agent = Agent(cls.app)
        cls.count = itertools.count()

    def newest(self, kind):
        return [m for m in self.app.ok("GET", "/api/messages?limit=500") if m["type"] == kind][-1]

    def test_a0_the_very_first_message(self):
        """Its number is 0, which is not "no number"."""
        card, title = self.job()
        self.assertEqual(card, 0)
        self.assertEqual([self.accept(card, title), self.accept(card, title)], [200, 409])
        self.assertEqual(self.newest("job_proposal")["metadata"]["status"], "accepted")

    def rule(self):
        self.agent.call("chat_rules", action="propose", rule=f"Rule {next(self.count)}", reason="a test", channel="general")
        card = self.newest("rule_proposal")
        return card["id"], card["metadata"]["rule_id"]

    def status(self, rule):
        rows = self.app.ok("GET", "/api/rules")
        rows = rows["rules"] if isinstance(rows, dict) else rows
        return next((r["status"] for r in rows if r["id"] == rule), None)

    def answer(self, card, action):
        path, body = CARD[action]
        return self.app.call("POST", f"/api/messages/{card}/{path}", body)[0]

    def test_a_rule_card_answered_twice(self):
        for first, second in itertools.product(CARD, CARD):
            with self.subTest(first, then=second):
                card, rule = self.rule()
                self.assertEqual(self.answer(card, first), 200)
                self.assertGreaterEqual(self.answer(card, second), 400)
                self.assertEqual(self.status(rule), KEPT[first], "the first answer counts")

    def test_a_rule_decided_in_the_panel_first(self):
        """The card still has its buttons. Dismissing it removed the active rule."""
        for state, action in itertools.product(("activate", "make_draft"), CARD):
            with self.subTest(state, then=action):
                card, rule = self.rule()
                self.panel(state, rule)
                was = self.status(rule)
                self.answer(card, action)
                self.assertEqual(self.status(rule), "active" if action == "activate" else was)

    def panel(self, action, rule):
        from tests.page_socket import Page
        with Page(self.app) as page:
            page.send({"type": {"activate": "rule_activate", "make_draft": "rule_make_draft"}[action], "id": rule})

    def job(self):
        self.agent.call("chat_propose_job", title=f"Job {next(self.count)}", body="Do it", channel="general")
        card = self.newest("job_proposal")
        return card["id"], card["metadata"]["title"]

    def accept(self, card, title):
        return self.app.call("POST", "/api/jobs", dict(title=title, body="Do it", channel="general", created_by="claude", anchor_msg_id=card))[0]

    def jobs(self, title):
        return sum(j["title"] == title for j in self.app.ok("GET", "/api/jobs"))

    def test_a_job_is_made_once(self):
        for way in ("one after the other", "at the same moment", "after a restart"):
            with self.subTest(way):
                card, title = self.job()
                if way == "at the same moment":
                    with ThreadPoolExecutor(8) as pool:
                        codes = sorted(pool.map(lambda _: self.accept(card, title), range(8)))
                    self.assertEqual(codes, [200] + [409] * 7)
                else:
                    self.assertEqual(self.accept(card, title), 200)
                    if way == "after a restart":
                        self.app.stop()
                        self.app.start()
                    self.assertEqual(self.accept(card, title), 409)
                self.assertEqual(self.jobs(title), 1)
                self.assertEqual(self.app.call("POST", f"/api/messages/{card}/demote", {})[0], 409, "an accepted card is not dismissed")
                self.assertEqual(self.newest("job_proposal")["metadata"]["status"], "accepted")
        type(self).agent = Agent(self.app)

    def test_an_ordinary_message_can_become_several_jobs(self):
        self.agent.call("chat_send", message="two things", channel="general")
        number = self.app.ok("GET", "/api/messages?limit=1")[-1]["id"]
        for n in range(2):
            self.assertEqual(self.accept(number, "From a message"), 200)
        self.assertEqual(self.jobs("From a message"), 2)

    def test_odd_drafts_can_be_dismissed(self):
        """What an agent wrote in a session draft is not always what it should be."""
        self.app.stop()
        log = self.app.root / "data" / LOG
        odd = [None, {}, {"template": 5}, {"template": {"name": 5, "phases": "x"}}, {"template": {"name": "A", "phases": [None, 5, {"participants": "claude"}, {"participants": [5], "prompt": 7}]}}]
        with log.open("a") as out:
            for n, meta in enumerate(odd):
                for kind in ("session_draft", "job_proposal"):
                    out.write(json.dumps(dict(id=90000 + 2 * n + (kind == "job_proposal"), sender="claude", text="draft", type=kind, channel="general", timestamp=1, time="1", metadata=meta)) + "\n")
        self.app.start()
        for n in range(2 * len(odd)):
            with self.subTest(odd[n // 2], job=n % 2):
                self.assertEqual(self.app.call("POST", f"/api/messages/{90000 + n}/demote", {})[0], 200)
        type(self).agent = Agent(self.app)

    def test_the_first_message_as_a_session_draft(self):
        """Number 0 again: the saved template and the started session come from the card."""
        with tempfile.TemporaryDirectory(prefix="first-", dir=TMP) as tmp:
            app = App(Path(tmp) / "maya")
            try:
                app.stop()
                template = dict(name="Mine", description="x", roles=["maker"], phases=[dict(name="Make", participants=["maker"], prompt="Go", turn_order="sequential")])
                (app.root / "data").mkdir(exist_ok=True)
                (app.root / "data" / LOG).write_text(json.dumps(dict(id=0, sender="claude", text="draft", type="session_draft", channel="general", timestamp=1,
                                                                      time="1", metadata=dict(valid=True, template=template))) + "\n")
                app.start()
                Agent(app)
                self.assertEqual(app.call("POST", "/api/sessions/save-draft", dict(message_id=0))[0], 200)
                code, got = app.call("POST", "/api/sessions/start", dict(draft_message_id=0, channel="general", cast=dict(maker="claude"), goal="g", started_by="Maya"))
                self.assertEqual((code, got.get("template_name")), (200, "Mine"), got)
            finally:
                app.stop()


if __name__ == "__main__":
    unittest.main()
