"""Skills: the store, the page's routes against a real server, # tags in messages and the agent tool."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from tests.sharing_server import Server
from wingsdesk.server import mcp_bridge as bridge, refs, state
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.skills import MAX_BODY_CHARS, SkillError, SkillStore
from wingsdesk.server.store import MessageStore


class Store(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.root / "skills.json"
        self.skills = SkillStore(str(self.path))

    def test_create_read_update_delete_and_restart(self):
        made = self.skills.create("release-checklist", "  Steps   before a release ", "1. tests\n2. notes", "maya")
        self.assertEqual((made["name"], made["description"], made["status"]), ("release-checklist", "Steps before a release", "active"))
        self.assertNotIn("channels", made, "missing is all channels")
        self.assertEqual(len(made["uid"]), 36)
        changed = self.skills.update(made["id"], "release-steps", "New line", "body 2", ["one"])
        self.assertEqual((changed["name"], changed["channels"], changed["uid"]), ("release-steps", ["one"], made["uid"]))
        self.assertGreaterEqual(changed["updated"], made["updated"])
        again = SkillStore(str(self.path))
        self.assertEqual(again.get(made["id"])["body"], "body 2")
        self.assertEqual(again.by_uid(made["uid"])["name"], "release-steps")
        self.assertEqual(again.delete(made["id"])["name"], "release-steps")
        self.assertIsNone(again.get(made["id"]))
        self.assertIsNone(again.delete(made["id"]))
        self.assertEqual(SkillStore(str(self.path)).list_all(), [])
        self.assertIsNone(self.skills.update(9999, "x", "y", "z"))

    def test_names_and_limits(self):
        for bad in ("", "  ", "Has Caps", "with space", "-lead", "trail-", "double--hyphen", "9starts-digit", "ünïcode", "a" * 65, "x/y", None):
            with self.subTest(bad=bad), self.assertRaises(SkillError):
                self.skills.create(bad, "d", "b", "maya")
        self.skills.create("a" * 64, "d", "b", "maya")
        self.skills.create("ok-1", "d" * 300, "b" * MAX_BODY_CHARS, "maya")
        with self.assertRaises(SkillError):
            self.skills.create("long-desc", "d" * 301, "b", "maya")
        with self.assertRaises(SkillError):
            self.skills.create("long-body", "d", "b" * (MAX_BODY_CHARS + 1), "maya")
        with self.assertRaises(SkillError):
            self.skills.create("empty", "d", "   \n", "maya")
        with self.assertRaises(SkillError):
            self.skills.create("empty", "  ", "b", "maya")
        with self.assertRaisesRegex(SkillError, "already"):
            self.skills.create("ok-1", "d", "b", "maya")
        other = self.skills.create("ok-2", "d", "b", "maya")
        with self.assertRaisesRegex(SkillError, "already"):
            self.skills.update(other["id"], "ok-1", "d", "b")
        self.assertEqual(len(self.skills.list_all()), 3, "refused ones leave nothing")

    def test_channels(self):
        everywhere = self.skills.create("all", "d", "b", "maya")
        one = self.skills.create("one-only", "d", "b", "maya", ["one", "one"])
        nowhere = self.skills.create("nowhere", "d", "b", "maya", [])
        self.assertEqual(one["channels"], ["one"], "a channel once")
        self.assertEqual({s["name"] for s in self.skills.for_channel("one")}, {"all", "one-only"})
        self.assertEqual({s["name"] for s in self.skills.for_channel("two")}, {"all"})
        self.assertIsNone(self.skills.named("one-only", "two"))
        self.assertIsNone(self.skills.named("nowhere", "one"), "an empty list is nowhere")
        self.assertEqual(self.skills.named("all", "anything")["id"], everywhere["id"])
        self.skills.update(nowhere["id"], "nowhere", "d", "b", None)
        self.assertIsNotNone(self.skills.named("nowhere", "one"), "None is all channels again")

    def test_proposal_is_not_used_until_accepted(self):
        made = self.skills.create("asked-often", "d", "b", "claude", ["one"], status="proposed")
        self.assertEqual(self.skills.for_channel("one", active_only=True), [])
        self.assertIsNone(self.skills.named("asked-often", "one"))
        self.assertEqual(self.skills.accept(made["id"])["status"], "active")
        self.assertEqual(self.skills.named("asked-often", "one")["uid"], made["uid"])

    def test_damaged_file_is_kept_and_damaged_rows_are_safe(self):
        self.path.write_text("{not json")
        with patch("wingsdesk.sharing.safe_db.tell"):
            store = SkillStore(str(self.path))
        self.assertEqual(store.list_all(), [])
        self.assertTrue(list(self.root.glob("skills.json.damaged-*")), "the damaged file is kept")
        self.path.write_text(json.dumps({"skills": [{"id": 1, "uid": "u", "name": "x", "body": "b", "description": "d",
                                                      "channels": "one", "status": "weird"}]}))
        row, = SkillStore(str(self.path)).list_all()
        self.assertEqual((row["channels"], row["status"]), ([], "proposed"), "damaged: nowhere and not active, never everywhere")

    def test_channel_renamed_and_deleted(self):
        both = self.skills.create("both", "d", "b", "maya", ["one", "two"])
        only = self.skills.create("only", "d", "b", "maya", ["one"])
        asked = self.skills.create("asked", "d", "b", "claude", ["one"], status="proposed")
        everywhere = self.skills.create("everywhere", "d", "b", "maya")
        seen = []
        self.skills.on_change(lambda action, row: seen.append((action, row["name"])))
        self.skills.rename_channel("one", "uno")
        self.assertEqual(self.skills.get(both["id"])["channels"], ["uno", "two"])
        self.assertEqual(self.skills.named("only", "uno")["id"], only["id"])
        self.assertIsNone(self.skills.named("only", "one"))
        self.skills.delete_channel("uno")
        self.assertEqual(self.skills.get(both["id"])["channels"], ["two"])
        self.assertEqual(self.skills.get(only["id"])["channels"], [], "kept, used nowhere: its words are not lost")
        self.assertIsNone(self.skills.get(asked["id"]), "a proposal goes with its channel")
        self.assertNotIn("channels", self.skills.get(everywhere["id"]))
        self.assertIn(("delete", "asked"), seen)
        self.assertEqual(SkillStore(str(self.path)).get(both["id"])["channels"], ["two"])

    def test_ids_are_not_reused_after_restart(self):
        a = self.skills.create("a", "d", "b", "maya")
        b = self.skills.create("b", "d", "b", "maya")
        self.skills.delete(a["id"])
        c = SkillStore(str(self.path)).create("c", "d", "b", "maya")
        self.assertGreater(c["id"], b["id"])


class Routes(unittest.TestCase):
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

    def test_full_cycle(self):
        made = self.api("skills", dict(name="route-cycle", description="Do it", body="# Steps\n1. a", all=False, channels=["one"]))
        self.assertNotIn("code", made, made)
        self.assertEqual((made["all"], made["channels"], made["author"], made["status"]), (False, ["one"], "Maya", "active"))
        self.assertIn("route-cycle", [s["name"] for s in self.api("skills?channel=one")["skills"]])
        self.assertNotIn("route-cycle", [s["name"] for s in self.api("skills?channel=two")["skills"]])
        self.assertIn("route-cycle", [s["name"] for s in self.api("skills")["skills"]])
        self.assertEqual(self.api(f"skills/{made['id']}")["body"], "# Steps\n1. a")
        changed = self.api(f"skills/{made['id']}", dict(name="route-cycle-2", description="Do it", body="b", all=True, since=made["updated"]), "PUT")
        self.assertEqual((changed["name"], changed["all"], changed["channels"]), ("route-cycle-2", True, []))
        late = self.api(f"skills/{made['id']}", dict(name="route-cycle-3", description="x", body="y", all=True, since=made["updated"]), "PUT")
        self.assertEqual(late["code"], 409, "a change made elsewhere meanwhile is not overwritten")
        self.assertEqual(self.api(f"skills/{made['id']}")["name"], "route-cycle-2")
        self.assertTrue(self.api(f"skills/{made['id']}", method="DELETE")["deleted"])
        self.assertEqual(self.api(f"skills/{made['id']}")["code"], 404)
        self.assertEqual(self.api(f"skills/{made['id']}", method="DELETE")["code"], 404)
        self.assertEqual(self.api(f"skills/{made['id']}", dict(name="x", description="x", body="x"), "PUT")["code"], 404)

    def test_refusals(self):
        before = len(self.api("skills")["skills"])
        ok = dict(description="d", body="b", all=True)
        self.assertEqual(self.api("skills", dict(ok, name="Bad Name"))["code"], 422)
        self.assertEqual(self.api("skills", dict(ok, name="x", all=False, channels=["deleted-one"]))["code"], 404)
        self.assertEqual(self.api("skills", dict(ok, name="x", extra=1))["code"], 422)
        self.assertEqual(self.api("skills", dict(ok, name="x", body="b" * 100_001))["code"], 422)
        self.assertEqual(self.api("skills", dict(ok, name="x", all="yes"))["code"], 422)
        self.assertNotIn("code", self.api("skills", dict(ok, name="refusal-dup")))
        self.assertIn("already", self.api("skills", dict(ok, name="refusal-dup"))["detail"])
        self.assertEqual(len(self.api("skills")["skills"]), before + 1, "a refused skill leaves nothing behind")
        stranger = {"x-session-token": self.server.desktop["x-session-token"]}
        self.assertEqual(self.api("skills", headers=stranger)["code"], 403, "only the owner's window")
        self.assertEqual(self.api("skills", dict(ok, name="y"), headers=stranger)["code"], 403)
        self.assertEqual(self.api("skills", headers={})["code"], 403)

    def test_accept(self):
        made = self.api("skills", dict(name="accept-me", description="d", body="b", all=True))["id"]
        self.assertEqual(self.api(f"skills/{made}/accept", {})["status"], "active")
        self.assertEqual(self.api("skills/99999/accept", {})["code"], 404)


class TagsAndAgents(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.skills = SkillStore(str(root / "skills.json"))
        self.a = self.skills.create("arduino-basics", "Wiring", "Use 5 V.", "maya", ["work"])
        self.b = self.skills.create("station-layout", "Layout", "Sensors on top.", "maya")
        self.c = self.skills.create("general-only", "G", "only general", "maya", ["general"])
        self.settings = dict(channels=["general", "work"], channel_agents={})
        self.store = MessageStore(str(root / "messages.jsonl"))
        self.enterContext(patch.multiple(state, room_settings=self.settings, sharing=None))
        self.enterContext(patch.object(state, "skills", self.skills, create=True))
        self.enterContext(patch.multiple(bridge, room_settings=self.settings, store=self.store, registry=None,
                                          _work_context={}, _presence={}, _cursors={}, _last_read_job_id={},
                                          _last_read_channel={}, _empty_read_count={}, mentions=MentionWatch(),
                                          on_read=None, _save_cursors=lambda: None))
        self.enterContext(patch.object(bridge, "_authenticated_instance", return_value=None))

    def tag(self, skill, label=None):
        return dict(type="skill", id=skill["uid"], name="ignored", label=label or skill["name"])

    def test_several_skills_in_one_message(self):
        raw = [self.tag(self.a), self.tag(self.b), self.tag(self.c)]
        found = refs.check(raw, "@claude #arduino-basics #station-layout build the station #general-only", "work", lambda: [])
        self.assertEqual([f["name"] for f in found], ["arduino-basics", "station-layout"], "both resolve; another channel's skill doesn't")
        hints = refs.explain(found, "work")
        self.assertTrue(all("chat_skills(action='read'" in h["use"] for h in hints))
        self.assertIn(self.a["uid"], hints[0]["use"])

    def test_tag_must_stand_in_the_text_and_name_comes_from_here(self):
        self.assertEqual(refs.check([self.tag(self.a)], "no tag here", "work", lambda: []), [])
        forged = dict(self.tag(self.a), id="not-a-uid")
        self.assertEqual(refs.check([forged], "#arduino-basics", "work", lambda: []), [])
        self.skills.create("draft", "d", "b", "claude", ["work"], status="proposed")
        draft = self.skills.list_all()[-1]
        self.assertEqual(refs.check([self.tag(draft)], "#draft", "work", lambda: []), [], "a proposal is no skill yet")

    def test_deleted_skill_in_old_message(self):
        self.skills.delete(self.a["id"])
        self.assertEqual(refs.check([self.tag(self.a)], "#arduino-basics", "work", lambda: []), [])

    def test_chat_skills_list_read_propose(self):
        listed = bridge.chat_skills("list", sender="claude", channel="work")
        self.assertIn("#arduino-basics: Wiring", listed)
        self.assertIn("#station-layout", listed)
        self.assertNotIn("general-only", listed)
        self.assertIn("Use 5 V.", bridge.chat_skills("read", sender="claude", name="#arduino-basics", channel="work"))
        self.assertTrue(bridge.chat_skills("read", sender="claude", name="general-only", channel="work").startswith("Error:"))
        self.assertTrue(bridge.chat_skills("read", sender="claude", name="", channel="work").startswith("Error:"))
        self.assertTrue(bridge.chat_skills("list", sender="claude", channel="no-such").startswith("Error:"))
        self.assertTrue(bridge.chat_skills("dance", sender="claude", channel="work").startswith("Unknown action"))
        said = bridge.chat_skills("propose", sender="claude", name="weekly-report", description="Weekly", body="Steps", channel="work")
        self.assertIn("Proposed skill #weekly-report", said)
        made = self.skills.list_all()[-1]
        self.assertEqual((made["status"], made["channels"], made["author"]), ("proposed", ["work"], "claude"))
        self.assertTrue(bridge.chat_skills("read", sender="claude", name="weekly-report", channel="work").startswith("Error:"), "pending is not readable")
        self.assertNotIn("weekly-report", bridge.chat_skills("list", sender="claude", channel="work"))
        card = [m for m in self.store.get_recent(10, channel="work") if m.get("type") == "skill_proposal"]
        self.assertEqual(card[-1]["metadata"]["skill_uid"], made["uid"])
        self.assertTrue(bridge.chat_skills("propose", sender="claude", name="weekly-report", description="d", body="b", channel="work").startswith("Error:"), "a taken name is refused")
        self.assertTrue(bridge.chat_skills("propose", sender="claude", name="Bad Name", description="d", body="b", channel="work").startswith("Error:"))


if __name__ == "__main__":
    unittest.main()
