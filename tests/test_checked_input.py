"""Every route and every page event with values nobody should send: answered in words, never a bare server error, and the page keeps
its connection. The routes come from route_contract.json, so a new route is tested from its first day.
"""
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import unittest

from tests.own_channels import TMP, App
from tests.page_socket import ConnectionClosed, Page
from wingsdesk.server.checked_input import number, wrong
from wingsdesk.whole_text import loads, whole

HALF = "cut \ud83d"
ODD = [None, "", HALF, "x" * 3000, 5, -1, 1.5, True, [], [HALF], [None], {}, {"a": []}, 10 ** 30, 1e308, "shared-x", "../../etc/passwd", "\0"]
FIELDS = ("text title body channel type sender attachments status assignee created_by anchor_msg_id ordered_ids resolution agent message prompt "
          "targets spec one_shot send_at send_at_date refs action template_id draft_message_id message_id goal cast setup name label color base "
          "path data id ids emoji choice other rule_ids agents channels scope note words description folder workspace url model kind servers "
          "preset reason expected cursor owner author decision old_name new_name reply_to job_id uid active started_by source_msg_id known member").split()
# These leave this computer, open a window, start a program or replace the whole room.
SKIP = ("/api/open-path", "/api/export", "/api/import", "/api/voice", "/api/agent-tools", "/api/local-models", "/api/nearby", "/api/version_check",
        "/api/shared/preview", "/api/shared/join", "/api/team/", "/docs", "/redoc", "/openapi")
EVENTS = ("react older_history message delete todo_add todo_toggle todo_remove decision_propose rule_propose decision_approve rule_activate "
          "decision_unapprove rule_deactivate rule_make_draft decision_edit rule_edit decision_delete rule_delete rule_remind update_settings rename_agent "
          "name_pending channel_create channel_rename channel_delete typing member_presence nothing_known").split()


class Parts(unittest.TestCase):
    def test_whole(self):
        for text, want in {"": "", "plain": "plain", "😀 ok": "😀 ok", "\ud83d": "\ufffd", "a\ude00b": "a\ufffdb",
                           "\ud83d\ud83d": "\ufffd\ufffd", "हिन्दी": "हिन्दी"}.items():
            self.assertEqual(whole(text), want)
        self.assertEqual(whole({HALF: [HALF, 5, None, {"x": HALF}]}), {"cut \ufffd": ["cut \ufffd", 5, None, {"x": "cut \ufffd"}]})

    def test_loads(self):
        self.assertEqual(loads(r'{"a": "\ud83d\ude00"}'), {"a": "😀"}, "two halves in JSON are one whole emoji")
        self.assertEqual(loads(rb'{"a": "\uD83D"}'), {"a": "\ufffd"})
        self.assertEqual(loads(r'{"a": "\\ud83d"}'), {"a": "\\ud83d"}, "the letters of the escape are ordinary text")
        self.assertEqual(loads(b'{"a": "\xed\xa0\xbd"}'), {"a": "\ufffd" * 3})
        for bad in ('{"a": NaN}', '{"a": Infinity}', "[" * 100000, "{", b"\xff\xfe", "9" * 5000):
            with self.assertRaises(ValueError, msg=bad[:20]):
                loads(bad)

    def test_number(self):
        for value, want in ((7, 7), ("7", 7), ("007", 7), (-1, -1), (True, None), ("-1", None), (1.0, None), (None, None), ("", None), ("٣", None),
                            (10 ** 30, None), ("9" * 40, None), ([1], None)):
            self.assertEqual(number(value), want, repr(value))

    def test_wrong(self):
        for good in ({}, {"title": None}, {"id": "a-word"}, {"anchor_msg_id": "12"}, {"ids": [1, "2"]}, {"targets": []}, {"note": True}):
            self.assertEqual(wrong(good), "", good)
        for bad in ([], None, "x", {"title": 5}, {"channel": ["one"]}, {"anchor_msg_id": "x"}, {"ids": 5}, {"ids": [None]}, {"targets": [1]},
                    {"attachments": ["x"]}, {"cast": []}):
            self.assertTrue(wrong(bad), bad)
        self.assertTrue(wrong({"id": "a-word"}, event=True))


class Running(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="odd-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)

    def setUp(self):
        self.read = len(self.app.log())

    def healthy(self):
        """Another window opens, everything is listed, and the next ordinary message arrives."""
        with Page(self.app) as page:
            page.ws.send(json.dumps(dict(type="message", text="still here", channel="general", sender="Maya")))
            while page._until("message")[-1]["data"]["text"] != "still here":
                pass
        for path in ("messages", "jobs", "rules", "schedules", "skills", "expectations", "sessions/past", "sessions/templates", "status"):
            status, got = self.app.call("GET", "/api/" + path)
            self.assertLess(status, 500, f"{path}: {got}")
        # Also what no page is told: an error in a background task.
        errors = re.findall(r"\n(\w+(?:Error|Exception)\b.*)", self.app.log()[self.read:])
        self.assertEqual(errors, [], "in the log of the server")

    def test_every_route(self):
        rng, asked, bad = random.Random(26), 0, []
        for route in json.loads(Path(__file__).with_name("route_contract.json").read_text())["routes"]:
            path = route["path"]
            if path.startswith(SKIP) or not route["methods"]:
                continue
            path = re.sub(r"\{[^}]*(id|index|number)\}", "1", path).replace("{action}", "pause")
            path = re.sub(r"\{[^}]*\}", "one", path)
            for method in set(route["methods"]) - {"HEAD"}:
                bodies = [None] if method == "GET" else (
                    [None, 5, "x", [], [HALF], {}] + [dict.fromkeys(FIELDS, v) for v in ODD]
                    + [{k: rng.choice(ODD) for k in rng.sample(FIELDS, 25)} for _ in range(4)])
                for body in bodies:
                    status, got = self.app.call(method, path, body)
                    asked += 1
                    if status >= 500:
                        bad.append(f"{method} {route['path']} {str(body)[:80]!r}: {status} {str(got)[:80]}")
        self.assertGreater(asked, 2000)
        self.assertEqual(bad, [], f"{len(bad)} of {asked}")
        self.healthy()

    def test_every_event(self):
        rng, bad = random.Random(27), []
        for kind in EVENTS:
            cases = [dict.fromkeys(FIELDS, v) for v in ODD] + [{k: rng.choice(ODD) for k in rng.sample(FIELDS, 25)} for _ in range(6)]
            cases += [dict(case, channel="general") for case in cases] + [{}]
            page = Page(self.app)
            for case in cases:
                try:
                    page.send(dict(case, type=kind))
                except ConnectionClosed:
                    bad.append(f"{kind} {str(case)[:80]}")
                    page = Page(self.app)
            page.ws.close()
        self.assertEqual(bad, [], len(bad))
        self.healthy()

    def test_words_that_are_not_an_event(self):
        with Page(self.app) as page:
            for raw in ("", "x", "5", "[]", "null", "{", '{"type": NaN}', "[" * 100000, '{"type": ["message"]}', '{"type": {}}'):
                page.send(raw)
        self.healthy()

    def test_refused_in_words(self):
        """What the page shows to a person names the field."""
        for path, body, words in (("/api/jobs", {"title": ["x"]}, "“title” must be text."), ("/api/jobs", [], "Send one JSON object."),
                                  ("/api/jobs", {"title": "x", "anchor_msg_id": "first"}, "“anchor_msg_id” must be a number.")):
            self.assertEqual(self.app.call("POST", path, body), (400, {"error": words}))
        uid = "11111111-1111-4111-8111-111111111111"
        with Page(self.app) as page:
            got = page.send(dict(type="message", text=5, channel="general", uid=uid))
        self.assertIn(uid, [e.get("unsent") for e in got], "the page gives the text back to the person")


if __name__ == "__main__":
    unittest.main()
