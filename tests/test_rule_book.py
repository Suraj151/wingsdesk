"""The Rules page: one rule in many channels, private and team, against a real server."""
import json
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.sharing_server import Server


class RuleBook(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.server = Server(cls.tmp.name + "/host")
        cls.addClassCleanup(cls.server.stop)

    def api(self, path, body=None, method=None, headers=None):
        request = Request(f"http://127.0.0.1:{self.server.port}/api/{path}", None if body is None else json.dumps(body).encode(),
                          {**(self.server.desktop if headers is None else headers), "Content-Type": "application/json"}, method=method)
        try:
            with urlopen(request, timeout=15) as reply:
                return json.load(reply)
        except HTTPError as error:
            return dict(json.load(error), code=error.code)

    def make(self, text, **places):
        return self.api("rules/book", dict(text=text, reason="", **places))

    def active(self, channel):
        return self.api(f"rules/active?channel={channel}")["rules"]

    def test_private_channels(self):
        made = self.make("in two", channels=["one", "two"])
        self.assertEqual((made["all"], made["channels"], made["teams"], made["problems"]), (False, ["one", "two"], [], []))
        self.assertNotIn("in two", self.active("one"), "a draft is not told to agents")
        self.api("rules", dict(action="activate", id=made["id"]))
        self.assertIn("in two", self.active("one"))
        self.assertIn("in two", self.active("two"))
        self.assertNotIn("in two", self.active("general"))
        self.api(f"rules/book/{made['id']}/text", dict(text="changed once", reason=""))
        self.assertIn("changed once", self.active("one"))
        self.assertIn("changed once", self.active("two"))
        nowhere = self.api(f"rules/book/{made['id']}/channels", dict(all=False, channels=[]))
        self.assertEqual((nowhere["all"], nowhere["channels"]), (False, []))
        for channel in ("general", "one", "two"):
            self.assertNotIn("changed once", self.active(channel), "nowhere is not everywhere")
        self.assertTrue(self.api(f"rules/book/{made['id']}/channels", dict(all=True, channels=[]))["all"])
        self.assertIn("changed once", self.active("general"))

    def test_refusals(self):
        before = len(self.api("rules/book")["rules"])
        self.assertEqual(self.make("x", channels=["nowhere"])["code"], 404)
        self.assertEqual(self.make("  ", channels=["one"])["code"], 422)
        self.assertEqual(self.make("x" * 1001, all=True)["code"], 422)  # the limit is 1000 (owner, 2026-12-21); 1000 itself is kept whole
        self.assertEqual(self.api("rules/book/99999/channels", dict(all=True))["code"], 404)
        self.assertEqual(len(self.api("rules/book")["rules"]), before, "a refused rule leaves nothing behind")
        stranger = {"x-session-token": self.server.desktop["x-session-token"]}
        self.assertEqual(self.api("rules/book", dict(text="x", all=True), headers=stranger)["code"], 403)

    def test_a_channel_that_becomes_shared_keeps_its_rules(self):
        self.server = Server(self.tmp.name + "/along")
        self.addCleanup(self.server.stop)
        ids = {}
        for text, places, active in (("of this one", dict(channels=["two"]), True), ("of both", dict(channels=["one", "two"]), True),
                                     ("not yet", dict(channels=["two"]), False), ("of all", dict(all=True), True), ("elsewhere", dict(channels=["one"]), True)):
            ids[text] = self.make(text, **places)["id"]
            if active:
                self.api("rules", dict(action="activate", id=ids[text]))
        self.assertNotIn("code", self.api("sharing/two/invites", dict(uses=1)))
        there = {r["text"]: r["status"] for r in self.api("channel-work/two/rules")}
        self.assertEqual({k: v for k, v in there.items() if v == "active"}, {"of this one": "active", "of both": "active"})
        self.assertIn(there.get("not yet"), ("pending", "proposed"))
        self.assertEqual(len(there), 3, "rules for all channels and for others stay private")
        book = {r["id"]: r for r in self.api("rules/book")["rules"]}
        self.assertEqual([(t["channel"], t["status"]) for t in book[ids["of this one"]]["teams"]], [("two", "active")])
        self.assertEqual(book[ids["of both"]]["channels"], ["one"])
        self.assertIn("of both", self.active("one"))
        self.api("sharing/two/invites", dict(uses=1))
        self.assertEqual(len(self.api("channel-work/two/rules")), 3, "a second invite copies nothing twice")

    def test_a_team_channel_approves_for_itself(self):
        self.server = Server(self.tmp.name + "/crew")
        self.addCleanup(self.server.stop)
        made = self.api("sharing/two/invites", dict(uses=1))
        self.assertNotIn("code", made, made)
        rule = self.make("tested first", channels=["one", "two"])
        self.assertEqual(rule["channels"], ["one"])
        team, = rule["teams"]
        self.assertEqual((team["channel"], team["status"]), ("two", "pending"))
        copies = lambda: [r for r in self.api("channel-work/two/rules") if r["status"] != "archived"]

        # The same choice again sends nothing twice.
        self.api(f"rules/book/{rule['id']}/channels", dict(all=False, channels=["two", "one"]))
        self.assertEqual(len(copies()), 1)

        self.api("channel-work/two/rules", dict(action="activate", id=team["waits"]))
        changed = self.api(f"rules/book/{rule['id']}/text", dict(text="tested twice", reason=""))
        team, = changed["teams"]
        self.assertEqual((team["status"], team["text"]), ("changing", "tested first"), "the old words count until approval")
        changed = self.api(f"rules/book/{rule['id']}/text", dict(text="tested thrice", reason=""))
        self.assertEqual(sum(r["status"] == "pending" for r in copies()), 1, "only the newest words wait")
        self.api("channel-work/two/rules", dict(action="activate", id=changed["teams"][0]["waits"]))
        book = self.api("rules/book")
        shown = next(r for r in book["rules"] if r["id"] == rule["id"])
        self.assertEqual((shown["teams"][0]["status"], shown["teams"][0]["text"]), ("active", "tested thrice"))
        self.assertFalse([r for r in book["team_rules"] if r["status"] != "archived"], "not listed a second time")

        out = self.api(f"rules/book/{rule['id']}/channels", dict(all=False, channels=["one"]))
        self.assertEqual(out["teams"], [])
        self.assertEqual(copies(), [])
        back = self.api(f"rules/book/{rule['id']}/channels", dict(all=False, channels=["one", "two"]))
        self.assertEqual(back["teams"][0]["status"], "pending", "it is asked again")

        old = self.make("only in the team", channels=["two"])
        self.assertEqual((old["all"], old["channels"], len(old["teams"])), (False, [], 1))
        kept = next(r for r in self.api("rules") if r["id"] == old["id"])
        self.assertEqual(kept["channels"], [], "never everywhere")
        self.api("rules", dict(action="activate", id=old["id"]))
        self.assertNotIn("only in the team", self.active("one"))

        ended = self.api(f"rules/book/{rule['id']}/remove", {})
        self.assertEqual((ended["status"], ended["teams"][0]["status"], ended["channels"]), ("archived", "archived", ["one"]))
        self.assertNotIn("tested thrice", [r["text"] for r in copies()])
        self.api("rules", dict(action="activate", id=rule["id"]))
        again = self.api(f"rules/book/{rule['id']}/channels", dict(all=False, channels=["one", "two"]))
        self.assertEqual((again["status"], again["teams"][0]["status"]), ("active", "pending"), "used again: the team is asked again")
        self.assertTrue(self.api(f"rules/book/{rule['id']}/remove", dict(forever=True))["deleted"])
        self.assertEqual(len(copies()), 1, "nothing of it is left in the team")

        self.server.stop()
        self.server.start()
        again = next(r for r in self.api("rules/book")["rules"] if r["id"] == old["id"])
        self.assertEqual(again["teams"][0]["status"], "pending", "also after a restart")
        self.assertNotIn("only in the team", self.active("one"))


if __name__ == "__main__":
    unittest.main()
