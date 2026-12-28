"""chat_expect, the wake-up text and the owner's routes: who may see and change what the owner expects."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from wingsdesk.server import mcp_bridge as bridge, state
from wingsdesk.server.expectations import ExpectationStore
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.router import Router
from wingsdesk.server.routes import expectations as pages
from wingsdesk.server.routes.sharing import guard, owner_window
from wingsdesk.server.store import MessageStore

ASK = "wherever we attach a channel the user can type its name"


class ExpectTool(unittest.TestCase):
    def test_job_needs_evidence_and_a_different_reviewer(self):
        ledger = self.points.ledger("general", "", 7)
        msg = dict(id=0, channel="general", text="check switch")
        ledger.assigned("general", msg, "claude")
        self.assertTrue(bridge._job_pending("general", "", 7))
        ledger.add(msg, [dict(words="check switch", when="switch", scope="task")], "claude")
        ledger.report(1, "general", 0, "delivered", "checked", "claude")
        self.assertTrue(bridge._job_pending("general", "", 7))
        ledger.check(1, "general", 0, True, "verified", "codex")
        self.assertFalse(bridge._job_pending("general", "", 7))

    def test_paused_work_reports_without_waking_peer(self):
        self.call("add", message_id=self.m, points=[dict(words=ASK, scope="task", when="channel")])
        bridge.router.max_hops = 0
        self.assertFalse(bridge.router.get_targets("claude", "@codex hello", "general"))
        self.assertTrue(bridge.router.is_paused("general"))
        sent = bridge.chat_send("claude", "Checked the field", [], reply_to=self.m, channel="general")
        self.assertIn("Sent", sent)
        self.assertIn("Reported", self.call("report", message_id=self.m, id=1, state="delivered", proof="selected"))
        self.assertFalse(bridge.router.get_targets("claude", "@codex check", "general"))
        self.assertTrue(bridge.router.is_paused("general"))

    def test_team_channel_without_job(self):
        msg = self.store.add("maya", "inspect the display", channel="team",
                             sharing=dict(shared_channel_id="room1", member_id="owner"))
        with patch.dict(bridge._work_context, {("claude", 1): ("team", 0, "room1")}), patch.object(
                bridge, "_work", return_value=dict(room="room1")):
            opts = dict(channel="team", message_id=msg["id"])
            self.assertIn("Taken down", self.call("add", **opts, points=[
                dict(words="inspect the display", when="display", scope="task")]))
            self.assertIn("inspect the display", self.call("list", **opts))
            self.assertIn("Reported", self.call("report", **opts, id=1, state="delivered", proof="screen"))
            self.assertFalse(self.points.pending_tasks())

    def test_job_and_room_isolation(self):
        message = dict(id=0, sender="maya", text="inspect circuit", kind="person")
        thread = dict(channel="general", messages=[message])
        args = dict(message_id=0, points=[dict(words="inspect circuit", scope="task", when="inspection")])
        with patch.object(bridge, "jobs", SimpleNamespace(get=lambda n: thread)):
            self.assertIn("Taken down", self.call("add", job_id=3, **args))
            self.assertNotIn("inspect circuit", self.call("list", job_id=4, message_id=0))
            self.assertNotIn("inspect circuit", self.call("list", message_id=0))
            self.assertIn("inspect circuit", self.call("list", job_id=3, message_id=0))
        with patch.dict(bridge._work_context, {("claude", 1): ("team", 3, "room1")}), patch.object(
                bridge, "_work", side_effect=lambda ctx, ch, method, path: dict(room="room1") if path == "active" else thread):
            self.assertNotIn("inspect circuit", self.call("list", channel="team", job_id=3, message_id=0))
            self.assertIn("Taken down", self.call("add", channel="team", job_id=3, **args))
            self.assertIn("inspect circuit", self.call("list", channel="team", job_id=3, message_id=0))
            self.assertNotIn("inspect circuit", self.call("list", channel="general", job_id=3, message_id=0))
            self.assertNotIn("inspect circuit", self.call("list", channel="team", job_id=4, message_id=0))

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.settings = dict(channels=["general", "work", "team"], channel_agents={"work": ["codex"]})
        self.store = MessageStore(str(root / "messages.jsonl"))
        self.points = ExpectationStore(str(root / "expectations.json"))
        self.guest = False
        self.inst = dict(name="claude", identity_id="local", epoch=1)
        sharing = SimpleNamespace(rooms={"team": "room1"}, store=None,
                                  policy=SimpleNamespace(guest_elsewhere=lambda name: self.guest))
        self.enterContext(patch.multiple(state, room_settings=self.settings, sharing=sharing, expectations=self.points))
        self.enterContext(patch.multiple(
            bridge, room_settings=self.settings, store=self.store, registry=None, router=Router(["claude", "codex"], default_mention="none"),
            _work_context={}, _open_reminders={}, _asked_about={}, _presence={}, _cursors={}, _last_read_job_id={}, _last_read_channel={}, _empty_read_count={},
            mentions=MentionWatch(), on_read=None, _save_cursors=lambda: None))
        self.enterContext(patch.object(bridge, "_authenticated_instance", side_effect=lambda ctx: self.inst))
        self.m = self.store.add("maya", f"@all {ASK}")["id"]

    def call(self, action, sender="claude", **more):
        self.inst = dict(name=sender, identity_id=sender, epoch=1)
        return bridge.chat_expect(action, sender, **more)

    def add(self, sender="claude", **more):
        return self.call("add", sender, message_id=more.pop("message_id", self.m),
                         points=[dict(words=ASK, when="choosing channels in any form", scope="channel", **more)])

    def test_from_request_to_checked(self):
        self.assertIn("Taken down", self.add())
        self.assertIn("Open points: [1]", bridge._still_open("claude", "general"))
        self.assertEqual(bridge._still_open("codex", "general"), "")
        sent = bridge.chat_send("claude", "I start", [], channel="general")
        self.assertIn("Open points: [1]", sent)
        self.assertIn("proof is missing", self.call("report", message_id=self.m, id=1, state="delivered"))
        self.assertIn("Nothing is open", self.call("report", message_id=self.m, id=1, state="delivered", proof="typed ship, one channel left"))
        self.assertNotIn("Open points", bridge.chat_send("claude", "Done", [], channel="general"))
        self.assertIn("Another agent", self.call("check", message_id=self.m, id=1, proof="fine"))
        self.assertIn("checked by codex", self.call("check", "codex", message_id=self.m, id=1, proof="also with 150 channels"))
        listed = self.call("list", message_id=self.m)
        self.assertIn("delivered, checked by codex", listed)
        self.assertIn(ASK, bridge.expected("codex", "general"))

    def test_open_points_only_when_changed_or_restarted(self):
        self.add()
        send = lambda: bridge.chat_send("claude", "Checking", [], channel="general")
        self.assertIn("Open points", send())
        self.assertNotIn("Open points", send())
        self.inst["epoch"] += 1
        self.assertIn("Open points", send())
        self.assertNotIn("Open points", send())

    def test_only_words_of_a_person_here(self):
        agent = self.store.add("codex", ASK)["id"]
        system = self.store.add("system", ASK, msg_type="system")["id"]
        guest = self.store.add("maya", ASK, sharing=dict(origin="guest", member_id="m2", shared_channel_id="room1"))["id"]
        other = self.store.add("maya", ASK, channel="work")["id"]
        for wrong in (agent, system, guest, other, 999, -1, 0 if self.m else 99):
            self.assertIn("is not a message of a person", self.add(message_id=wrong), wrong)
        self.assertEqual(self.points.lasting("general"), [])

    def test_private_stays_private(self):
        self.add()
        for refused in (self.call("list", channel="team"), self.call("add", channel="team", message_id=self.m, points=[])):
            self.assertIn("private channels only", refused)
        self.assertEqual(bridge.expected("claude", "team"), "")
        self.assertIn("not in #work", self.call("list", channel="work"))      # the owner left claude out there
        self.assertEqual(bridge.expected("claude", "work"), "")
        self.assertNotIn(ASK, bridge.expected("codex", "work"))
        self.assertNotIn(ASK, self.call("list", "codex", channel="work"))
        self.assertIn("no point 1", self.call("replace", "codex", channel="work", id=1, newer=2))
        self.guest = True                                                       # it works for a member of another team
        self.assertIn("private channels only", self.call("list"))
        self.assertEqual(bridge.expected("claude", "general"), "")
        self.guest = False
        self.inst = dict(name="claude", identity_id="claude", epoch=1)
        with patch.dict(bridge._work_context, {bridge._key(self.inst): ("team", 0, "room1")}):
            self.assertIn("private channels only", self.call("list"))

    def test_channel_becomes_shared(self):
        self.add()
        self.assertIn("Open points", bridge._still_open("claude", "general"))
        self.guest = True
        self.assertEqual(bridge._still_open("claude", "general"), "")
        self.guest = False
        state.sharing.rooms["general"] = "room2"
        self.assertEqual((bridge._still_open("claude", "general"), bridge.expected("claude", "general")), ("", ""))
        self.assertIn("private channels only", self.call("list"))

    def test_reminded_once_when_nothing_was_taken_down(self):
        def send(text="I start now"):
            return bridge.chat_send("claude", text, [], channel="general")
        self.assertIn(f"Nothing was taken down from message {self.m}", send())
        self.assertNotIn("Nothing was taken down", send())
        self.store.add("maya", "@claude thanks")
        self.assertNotIn("Nothing was taken down", send())     # small talk
        self.store.add("maya", "@codex please change the colour now")
        self.assertNotIn("Nothing was taken down", send())     # not asked
        n = self.store.add("maya", "@claude please change the colour now")["id"]
        self.call("add", "codex", message_id=n, points=[dict(words="change the colour", when="colours")])
        self.assertNotIn("Nothing was taken down", send())     # the other agent did it

    def test_deleted_messages(self):
        self.store.on_delete(self.points.cleared)
        n = self.store.add("maya", "@claude change the colour")["id"]
        self.add()
        self.call("add", message_id=n, points=[dict(words="change the colour", when="colours")])
        self.store.clear(channel="general")
        self.assertEqual([r["id"] for r in self.points.lasting("general")], [1])  # a decision outlives "Clear chat"
        self.assertEqual(self.points.of_request("general", n), [])
        self.points.deleted([self.m])                                              # this very message was deleted
        self.assertEqual(self.points.lasting("general"), [])

    def test_agent_cannot_make_it_wider(self):
        out = self.call("add", message_id=self.m, points=[dict(words=ASK, when="choosing channels", scope="everywhere")])
        self.assertIn("The person decides whether 1 holds everywhere", out)
        self.assertEqual(self.points.get(1)["scope"], "channel")
        self.assertIn("Unknown action", self.call("scope", id=1))

    def test_wake_up_text(self):
        first = bridge.expected("claude", "general")
        self.assertIn("chat_expect(action='add')", first)
        self.assertLessEqual(len(first), 900)
        self.add()
        self.store.add("maya", "@claude build the skill form")
        text = bridge.expected("claude", "general")
        self.assertIn("[1] choosing channels in any form", text)
        self.assertLessEqual(len(text), 900)
        self.assertNotIn("\n", text)

    def test_owner_routes(self):
        self.add()
        self.call("report", message_id=self.m, id=1, state="delivered", proof="seen")
        app = FastAPI()
        app.include_router(pages.routes)
        self.assertGreaterEqual(TestClient(app).get("/api/expectations?channel=general").status_code, 400)  # not without the owner's window
        app.dependency_overrides.update({guard: lambda: None, owner_window: lambda: None})
        web = TestClient(app)
        self.assertEqual(web.get("/api/expectations/counts?channel=general").json()["counts"], {str(self.m): {"delivered": 1}})
        self.assertEqual(web.get("/api/expectations/counts?channel=team").json()["counts"], {})
        self.assertEqual(web.get("/api/expectations?channel=team").json(), {"points": [], "team": True})
        self.assertEqual(len(web.get(f"/api/expectations?channel=general&request={self.m}").json()["points"]), 1)
        body = dict(channel="general", request=self.m, note="only the names, not the ids")
        self.assertEqual(web.post("/api/expectations/1/reject", json=body).json()["reports"][0]["state"], "not_delivered")
        self.assertIn("only the names", self.call("list", message_id=self.m))  # the next agent reads why
        self.assertEqual(web.post("/api/expectations/1/reject", json=dict(body, request=77)).status_code, 409)
        self.assertEqual(web.put("/api/expectations/1/scope", json={"scope": "everywhere"}).json()["scope"], "everywhere")
        self.assertIn("[1] choosing channels", bridge.expected("codex", "work"))
        self.assertEqual(web.put("/api/expectations/1/scope", json={"scope": "world"}).status_code, 422)
        self.assertEqual(web.put("/api/expectations/9/scope", json={"scope": "task"}).status_code, 409)
        self.assertEqual([web.delete("/api/expectations/1").status_code for _ in range(2)], [200, 200])


if __name__ == "__main__":
    unittest.main()
