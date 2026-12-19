"""Rename and remove a session result; the jobs of a deleted channel stay within reach."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI
from starlette.testclient import TestClient

from wingsdesk.server import state
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.routes import sessions
from wingsdesk.server.session_store import SessionStore


class Results(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = str(Path(tmp.name) / "sessions.json")
        templates = Path(tmp.name) / "types"
        templates.mkdir()
        (templates / "plan.json").write_text('{"id": "plan", "name": "Planning", "roles": ["a"], "phases": [{"name": "P", "participants": ["a"], "is_output": true}]}')
        self.store = SessionStore(self.path, str(templates))
        self.done = self.store.create("plan", "general", {"a": "claude"}, "maya", goal="Plan the online shop")["id"]
        self.store.complete(self.done, 7)
        self.running = self.store.create("plan", "general", {"a": "claude"}, "maya", goal="Next")["id"]
        messages = MagicMock()
        messages.get_by_id.return_value = dict(id=7, sender="claude", text="The plan")
        self.told = AsyncMock()
        for change in (patch.object(state, "session_store", self.store), patch.object(state, "store", messages),
                       patch.object(state, "room_settings", {"channels": ["general"]}), patch.object(sessions, "_broadcast", self.told),
                       patch.object(state, "session_token", "key")):
            change.start()
            self.addCleanup(change.stop)
        app = FastAPI()
        app.include_router(sessions.routes)
        self.page = TestClient(app, client=("127.0.0.1", 5000), headers={"X-Session-Token": "key"})
        self.titles = lambda: [r["title"] for r in self.page.get("/api/sessions/past").json()]

    def test_rename(self):
        day = self.store.get(self.done)["updated_at"]
        self.assertEqual(self.titles(), ["Plan the online shop"])
        self.assertEqual(self.page.patch(f"/api/sessions/{self.done}/result", json={"name": "  Shop   plan "}).status_code, 200)
        self.assertEqual(self.titles(), ["Shop plan"])
        self.assertEqual((self.store.get(self.done)["updated_at"], self.store.get(self.done)["goal"]), (day, "Plan the online shop"))
        self.told.assert_awaited_once()
        for bad in ({"name": "  "}, {"name": 5}, {}, []):
            self.assertEqual(self.page.patch(f"/api/sessions/{self.done}/result", json=bad).status_code, 400)
        self.assertEqual([s["result_name"] for s in SessionStore(self.path).past("general")], ["Shop plan"], "also after a restart")

    def test_remove(self):
        self.assertEqual(self.page.delete(f"/api/sessions/{self.done}/result").status_code, 200)
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.page.delete(f"/api/sessions/{self.done}/result").status_code, 404)
        self.assertEqual(self.page.patch(f"/api/sessions/{self.done}/result", json={"name": "x"}).status_code, 404)
        state.store.delete.assert_not_called()

    def test_not_a_running_session_and_only_this_window(self):
        self.assertEqual(self.page.delete(f"/api/sessions/{self.running}/result").status_code, 404)
        agent = {"X-Session-Token": "", "Authorization": "Bearer agent"}
        self.assertEqual(self.page.delete(f"/api/sessions/{self.done}/result", headers=agent).status_code, 403)
        self.assertEqual(self.page.patch(f"/api/sessions/{self.done}/result", json={"name": "x"}, headers=agent).status_code, 403)
        self.assertEqual(self.titles(), ["Plan the online shop"])


class JobsOfADeletedChannel(unittest.TestCase):
    def test_they_move_to_general_as_they_are(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = JobStore(str(Path(tmp) / "jobs.json"))
            kept = store.create("Other", "job", "help", "maya")["id"]
            active = store.create("Fix the cart", "job", "shop", "maya")["id"]
            closed = store.create("Old", "job", "shop", "maya", status="archived")["id"]
            store.add_message(active, "maya", "Please check")
            told = []
            store.on_change(lambda action, job: told.append((action, job["id"], job["channel"])))
            store.delete_channel("shop")
            self.assertEqual(told, [("update", active, "general"), ("update", closed, "general")])
            again = JobStore(str(Path(tmp) / "jobs.json"))
            self.assertEqual([(j["id"], j["channel"], j["status"], len(j["messages"])) for j in again.list_all()],
                             [(kept, "help", "done", 0), (active, "general", "done", 2), (closed, "general", "archived", 1)])  # each with a line that says where it came from


if __name__ == "__main__":
    unittest.main()
