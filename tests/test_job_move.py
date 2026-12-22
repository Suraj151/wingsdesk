"""A private channel becomes a shared one: its jobs go along, whole, once, and with every old link still right."""
import json
import unittest
from unittest.mock import Mock, patch

from tests import test_sharing_host as base
from wingsdesk.server import job_copies, job_move, mcp_bridge, state
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.store import MessageStore


class JobMove(unittest.IsolatedAsyncioTestCase):
    invite, join = base.Sharing.invite, base.Sharing.join

    async def asyncSetUp(self):
        await base.Sharing.asyncSetUp(self)
        self.busy, self.sessions = {}, []
        (self.home / "up").mkdir()
        state.config["images"] = {"upload_dir": str(self.home / "up")}
        self.told = []
        self.enterContext(patch.multiple(state, jobs=JobStore(str(self.home / "jobs.json")), router=Mock(is_agent=lambda n: n in ("bot", "bot-2")),
            agents=Mock(get_status=lambda: {n: dict(busy=b, label=n.title()) for n, b in self.busy.items()}),
            session_store=Mock(list_all=lambda: self.sessions)))
        self.enterContext(patch.object(mcp_bridge, "jobs", state.jobs))
        state.registry.is_agent_family = lambda n: False
        state.jobs.on_change(lambda action, data: self.told.append((action, data)))

    def make(self, title, channel="one", by="Maya", **more):
        return state.jobs.create(title, "job", channel, by, **more)["id"]

    def there(self):
        return state.sharing.work(state.sharing.rooms["one"]).jobs

    def titles(self):
        return [j["title"] for j in self.there().list_all()]

    async def test_everything_of_a_job_goes_along(self):
        (self.home / "up/a.png").write_bytes(b"picture")
        self.store.add("Maya", "OLD SECRET", channel="one")
        anchor = self.store.add("Maya", "OLD ANCHOR", channel="one")["id"]
        elsewhere = self.make("elsewhere", "two")
        job = self.make("Pump", body="Fix the pump", assignee="bot", anchor_msg_id=anchor)
        other = self.make("Valve")
        state.jobs.add_message(job, "Maya", "see this", attachments=[dict(name="plan.png", url="/uploads/a.png"), dict(name="lost.txt", url="/uploads/no.txt")])
        state.jobs.ask(job, ["bot"])
        state.jobs.add_message(job, "bot", "done so far")
        state.jobs.update_status(other, "archived")
        before = {j["id"]: j for j in json.loads(json.dumps(state.jobs.list_all(channel="one")))}
        await self.join(await self.invite())
        self.assertEqual([j["id"] for j in state.jobs.list_all()], [elsewhere], "the other private channel is untouched")
        rows = {j["id"]: j for j in self.there().list_all()}
        self.assertEqual(set(rows), {job, other}, "the numbers stay")
        for n, was in before.items():
            for field in ("uid", "title", "body", "status", "sort_order", "created_at", "updated_at", "created_by"):
                self.assertEqual(rows[n][field], was[field], field)
            self.assertEqual([(m["sender"], m["time"], m["uid"], m["id"]) for m in rows[n]["messages"]], [(m["sender"], m["time"], m["uid"], m["id"]) for m in was["messages"]])
        row = rows[job]
        self.assertEqual((row["assignee"], row["asked"], row["anchor_msg_id"], row["channel"]), ("Maya/bot", ["Maya/bot"], None, state.sharing.rooms["one"]))
        said = [m for m in row["messages"] if m["sender"] in ("Maya", "bot")]
        self.assertEqual([(m["member_id"], m["kind"], m.get("owner")) for m in said], [("owner", "person", None), ("owner", "agent", "Maya")])
        self.assertIn("“lost.txt” is no longer there", said[0]["text"])
        file, = said[0]["attachments"]
        seen = await self.guest.post("work", json=dict(method="GET", path=""))
        self.assertIn("Fix the pump", seen.text)
        self.assertNotIn("OLD", seen.text)
        got = await self.guest.get("files/" + file["file_id"])
        self.assertEqual((got.status_code, got.content), (200, b"picture"))
        self.assertIn(("moved", dict(id=job, channel="one", number=job)), self.told)

    async def test_an_interrupted_move_is_finished_and_nothing_is_twice(self):
        for title in ("a", "b", "c"):
            state.jobs.add_message(self.make(title), "Maya", "hello " + title)
        real = JobStore.hand_over
        def crash(store, job, *rest):
            if job["title"] == "b":
                raise OSError("the power went")
            return real(store, job, *rest)
        with patch.object(JobStore, "hand_over", crash), self.assertLogs(level="ERROR"):
            await self.join(await self.invite())
        self.assertEqual((self.titles(), [j["title"] for j in state.jobs.list_all()]), (["a", "b"], ["b", "c"]))
        host, room = state.sharing, state.sharing.rooms["one"]
        state.jobs = JobStore(str(self.home / "jobs.json"))  # the next start
        host.workspaces.clear()
        state.jobs.add_message(2, "Maya", "written after the crash")
        for _ in range(2):
            job_move.to_shared(host, "one", room)
            self.assertEqual((self.titles(), state.jobs.list_all()), (["a", "b", "c"], []))
            self.assertEqual([m["text"] for m in self.there().get(2)["messages"]], ["hello b", "written after the crash"])

    async def test_a_new_job_that_can_not_be_saved_leaves_the_old_one(self):
        self.make("a")
        with patch.object(JobStore, "adopt", side_effect=OSError("disk full")), self.assertLogs(level="ERROR"):
            await self.join(await self.invite())
        self.assertEqual((self.titles(), len(state.jobs.list_all())), ([], 1))

    async def test_a_message_that_comes_during_the_move_is_not_lost(self):
        job = self.make("a")
        real, late = JobStore.adopt, []
        def adopt(store, row):
            number = real(store, row)
            if not late:
                late.append(state.jobs.add_message(job, "bot", "just now"))
            return number
        with patch.object(JobStore, "adopt", adopt):
            await self.join(await self.invite())
        self.assertEqual([m["text"] for m in self.there().get(job)["messages"]], ["just now"])
        self.assertEqual(state.jobs.list_all(), [])

    async def test_jobs_that_stay_private_say_why(self):
        working, copied, session, free = (self.make(t) for t in ("working", "copied", "session", "free"))
        state.jobs.ask(working, ["bot"])
        self.busy = {"bot": True}
        self.sessions = [dict(state="active", template_name="Review", setup=dict(job=dict(id=session)))]
        link = self.store.add("Maya", "#job", channel="one", metadata=dict(refs=[dict(type="job", id=str(copied), label="copied")]))["id"]
        card = self.store.add("Maya", "Job created", channel="one", msg_type="job_created", metadata=dict(job_id=working))["id"]
        with patch.object(job_copies, "find", lambda config, job: dict(workspace="shop") if job["title"] == "copied" else None):
            await self.join(await self.invite())
        self.assertEqual(self.titles(), ["free"])
        why = {j["title"]: j["messages"][-1]["text"] for j in state.jobs.list_all(channel="general")}
        self.assertIn("Bot is working on it right now", why["working"])
        self.assertIn("its own copy of #shop", why["copied"])
        self.assertIn("the session “Review” is working on it", why["session"])
        self.assertEqual(len([m for m in self.store.get_recent(50, "general") if "stayed private" in m["text"]]), 3)
        self.assertTrue(self.store.get_by_id(link)["metadata"]["refs"][0]["own"])
        self.assertTrue(self.store.get_by_id(card)["metadata"]["own"])
        self.assertNotIn(self.there().create("new", "job", "x", "Sam")["id"], (working, copied, session), "a number that is written somewhere is never given again")
        seen = await self.guest.post("work", json=dict(method="GET", path=""))
        self.assertIn('"free"', seen.text)
        for title in ("working", "copied", "session"):
            self.assertNotIn(f'"{title}"', seen.text)

    async def test_a_number_that_is_taken_changes_everywhere(self):
        await self.join(await self.invite())
        self.there().create("theirs", "job", "x", "Sam")
        job = self.make("mine")
        self.assertEqual(job, 1)
        tag = self.store.add("Maya", "#mine", channel="one", metadata=dict(refs=[dict(type="job", id="1", label="mine")]))["id"]
        card = self.store.add("Maya", "Job created", channel="one", msg_type="job_created", metadata=dict(job_id=1))["id"]
        far = self.store.add("Maya", "Job created", channel="two", msg_type="job_created", metadata=dict(job_id=1))["id"]
        host, room = state.sharing, state.sharing.rooms["one"]
        for _ in range(2):
            job_move.to_shared(host, "one", room)
        self.assertEqual({j["id"]: j["title"] for j in self.there().list_all()}, {1: "theirs", 2: "mine"})
        self.assertEqual(self.store.get_by_id(tag)["metadata"]["refs"][0]["id"], "2")
        self.assertEqual(self.store.get_by_id(card)["metadata"]["job_id"], 2)
        self.assertEqual(self.store.get_by_id(far)["metadata"]["job_id"], 1, "other channels are untouched")
        self.assertEqual(MessageStore(str(self.home / "log")).get_by_id(card)["metadata"]["job_id"], 2, "and it is saved")
        self.assertGreater(self.make("next", "two"), 1)
        self.assertEqual(JobStore(str(self.home / "jobs.json")).moved, {1: dict(room=room, id=2)})

    async def test_an_agent_with_the_old_number_is_told_the_new_place(self):
        job = self.make("a")
        await self.join(await self.invite())
        said = mcp_bridge._no_job(job, "bot")
        self.assertIn(f"channel='one', job_id={job}", said)
        self.assertIn("nothing was read or sent", said)
        with patch.object(type(state.sharing.policy), "guest_elsewhere", lambda *a: True):
            self.assertNotIn("one", mcp_bridge._no_job(job, "bot").replace("found", ""))
        self.assertIn("not found", mcp_bridge._no_job(99, "bot"))


if __name__ == "__main__":
    unittest.main()
