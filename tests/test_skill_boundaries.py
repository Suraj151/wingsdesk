"""Skill references must never expand visibility or enable agent membership."""
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import tempfile
import unittest
from unittest.mock import patch

from wingsdesk.server import mcp_bridge as bridge, refs, state
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.skills import SkillStore
from wingsdesk.server.store import MessageStore
from wingsdesk.sharing import guest


class SkillBoundaries(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = str(root / "skills.json")
        self.skills = SkillStore(self.path)
        self.row = self.skills.create("board-check", "Inspect", "local body", "maya", ["work"])
        self.settings = dict(channels=["general", "work"], channel_agents={"work": ["codex"]})
        self.inst = dict(name="codex", identity_id="local", epoch=1)
        self.store = MessageStore(str(root / "messages.jsonl"))
        self.enterContext(patch.multiple(state, room_settings=self.settings, sharing=None))
        self.enterContext(patch.object(state, "skills", self.skills, create=True))
        self.enterContext(patch.multiple(bridge, room_settings=self.settings, store=self.store, registry=None,
                                          _work_context={}, _presence={}, _cursors={}, _last_read_job_id={},
                                          _last_read_channel={}, _empty_read_count={}, mentions=MentionWatch(),
                                          on_read=None, _save_cursors=lambda: None))
        self.enterContext(patch.object(bridge, "_authenticated_instance", return_value=self.inst))

    def test_private_scope_and_proposals_survive_restart(self):
        self.skills.create("draft", "Pending", "secret", "agent", ["work"], status="proposed")
        self.skills.create("nowhere", "No channels", "secret", "maya", [])
        store = SkillStore(self.path)
        self.assertEqual(store.for_channel("general", active_only=True), [])
        self.assertEqual(store.for_channel("work", active_only=True), [self.row])
        self.assertIsNone(store.named("board-check", "general"))
        self.assertIsNone(store.named("draft", "work"))
        self.assertIsNone(store.named("nowhere", "work"))

    def test_deleted_skill_identity_never_rebound(self):
        self.skills.delete(self.row["id"])
        store = SkillStore(self.path)
        self.assertIsNone(store.named("board-check", "work"))
        replacement = store.create("board-check", "New", "different", "maya", ["general"])
        self.assertNotEqual(replacement["uid"], self.row["uid"])
        self.assertIsNone(store.named("board-check", "work"))

    def test_historical_skill_reference_after_recreation(self):
        uid = self.row["uid"]
        tag = dict(type="skill", id=uid, name="board-check")
        hint = refs.explain([tag], "work")[0]["use"]
        self.assertIn(f"uid='{uid}'", hint)
        self.assertIn("channel='work'", hint)
        def read():
            return bridge.chat_skills("read", channel="work", name="board-check", uid=uid)
        self.assertIn("local body", read())
        self.skills.delete(self.row["id"])
        self.assertTrue(read().startswith("Error:"))
        state.skills = SkillStore(self.path)
        new = state.skills.create("board-check", "Replacement", "other body", "maya", ["work"])
        self.assertTrue(read().startswith("Error:"))
        self.assertNotIn("other body", read())
        self.assertIn("other body", bridge.chat_skills("read", channel="work",
                      name="board-check", uid=new["uid"]))

    def test_member_removed_between_reads(self):
        self.store.add("maya", "@codex use #board-check", channel="work")
        self.store.add("maya", "still visible", channel="general")
        self.assertIn("board-check", bridge.chat_read(channel="work", since_id=-1))
        self.settings["channel_agents"]["work"].clear()
        self.assertIn("not in #work", bridge.chat_read(channel="work", since_id=-1))
        result = bridge.chat_read(channel="", since_id=-1)
        self.assertIn("still visible", result)
        self.assertNotIn("board-check", result)

    def test_team_agent_cannot_probe_private_channels(self):
        bridge._work_context[bridge._key(self.inst)] = ("launch", 0, "room")
        self.store.add("maya", "@codex use #board-check", channel="work")
        denied = bridge.chat_read(channel="work", since_id=-1)
        self.assertEqual(denied, bridge.chat_read(channel="nonexistent", since_id=-1))
        self.assertEqual("Error: this task works only in #launch. Use channel='launch'.", denied)

    def test_team_messages_cannot_bind_private_skills(self):
        raw = dict(id=1, sender="maya", text="#board-check",
                   refs=[dict(type="skill", id=str(self.row["id"]), label="board-check", body="secret")])
        self.assertFalse(guest._message(raw, "team").get("refs"))

    def test_only_visible_selected_uid_resolves(self):
        tag = dict(type="skill", id=self.row["uid"], label="board-check", name="forged", body="forged")
        def selected(channel):
            return refs.check([tag], "use #board-check", channel, lambda: [])
        self.assertEqual(selected("general"), [])
        self.assertEqual(selected("work"), [dict(type="skill", id=self.row["uid"],
                                                 label="board-check", name="board-check")])
        self.assertFalse(refs.check([tag], "#board-check", "work", lambda: [], kinds=refs.SHARED))
        self.skills.delete(self.row["id"])
        self.skills.create("board-check", "New", "different", "maya", ["work"])
        self.assertEqual(selected("work"), [])

    def test_owner_window_required_for_all_routes(self):
        from wingsdesk.server.routes import skills
        app = FastAPI()
        app.include_router(skills.routes)
        self.enterContext(patch.multiple(state, desktop_key="owner-window", session_token="local"))
        client = self.enterContext(TestClient(app, client=("127.0.0.1", 9000)))
        client.headers["x-session-token"] = "local"
        data = dict(name="test", description="Test", body="Instructions")
        for verb, suffix in (("GET", ""), ("GET", "/1"), ("POST", ""), ("PUT", "/1"),
                             ("POST", "/1/accept"), ("DELETE", "/1")):
            response = client.request(verb, "/api/skills" + suffix, json=data)
            self.assertEqual(response.status_code, 403, (verb, suffix, response.text))
            self.assertNotIn("local body", response.text)
        client.headers["x-wingsdesk-desktop"] = "owner-window"
        self.assertEqual(client.get("/api/skills/1").json()["body"], "local body")
        self.assertEqual(client.get("/api/skills?channel=general").json()["skills"], [])
        self.skills.create("all-private", "Default", "private", "maya")
        with patch.object(state, "sharing", SimpleNamespace(rooms={"team": "room"})):
            response = client.get("/api/skills?channel=team")
            self.assertEqual(response.json()["skills"], [])
            self.assertEqual(response.headers["cache-control"], "no-store")
            data.update(all=False, channels=["work", "team"])
            self.assertEqual(client.post("/api/skills", json=data).status_code, 422)
        self.skills.delete(1)
        self.assertEqual(client.get("/api/skills/1").status_code, 404)

    def test_mcp_checks_membership_and_deletion_at_read_time(self):
        def read(channel):
            return bridge.chat_skills("read", channel=channel, name="#board-check")
        self.assertIn("local body", read("work"))
        self.assertNotIn("local body", bridge.chat_skills("list", channel="work"))
        self.assertTrue(read("general").startswith("Error:"))
        self.settings["channel_agents"]["work"].clear()
        for action in ("read", "list", "propose"):
            response = bridge.chat_skills(action, channel="work", name="board-check", sender="maya")
            self.assertIn("not in #work", response)
            self.assertNotIn("local body", response)
        self.settings["channel_agents"]["work"].append("codex")
        self.assertIn("local body", read("work"))
        self.skills.delete(self.row["id"])
        self.assertTrue(read("work").startswith("Error:"))

    def test_mcp_team_scope_never_uses_private_skills(self):
        self.skills.create("all-private", "Default", "private", "maya")
        bridge._work_context[bridge._key(self.inst)] = ("launch", 0, "room")
        for channel in ("", "work", "launch", "general", "nonexistent"):
            for action in ("list", "read", "propose"):
                response = bridge.chat_skills(action, name="all-private", channel=channel)
                self.assertIn("private channels only", response)
                self.assertNotIn("all-private", response)

    def test_mcp_proposal_requires_human_acceptance(self):
        with patch("wingsdesk.server.events._on_skill_change"):
            response = bridge.chat_skills("propose", name="inspect", description="Safe",
                                          body="Pending instructions", channel="work", sender="maya")
        self.assertIn("Proposed", response)
        proposed = self.skills.list_all()[-1]
        self.assertEqual(proposed["author"], "codex")
        self.assertEqual(proposed["status"], "proposed")
        self.assertEqual(proposed["channels"], ["work"])
        self.assertNotIn("Pending instructions", self.store.get_recent(1)[0]["text"])
        for action in ("read", "list", "accept", "delete"):
            result = bridge.chat_skills(action, channel="work", name="inspect")
            self.assertNotIn("Pending instructions", result)
        self.assertEqual(self.skills.get(proposed["id"])["status"], "proposed")
        self.skills.accept(proposed["id"])
        self.assertIn("Pending instructions", bridge.chat_skills("read", channel="work", name="inspect"))
