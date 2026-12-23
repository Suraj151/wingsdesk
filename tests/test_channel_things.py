"""What a channel has follows its new name, ends with the channel, and never shows up in another one."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from wingsdesk.server import channels, mcp_bridge, refs, reviews, session_setup, state, workspaces
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.router import Router
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.store import MessageStore
from wingsdesk.server.summaries import SummaryStore


class ChannelThings(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        file = lambda name: str(self.dir / name)  # noqa: E731
        self.settings = {"channels": ["general", "shop", "side"], "username": "maya"}
        self.config = {"server": {"data_dir": str(self.dir)}}
        self.messages = MessageStore(file("log.jsonl"))
        found = dict(room_settings=self.settings, config=self.config, store=self.messages, jobs=JobStore(file("jobs.json")),
                     rules=RuleStore(file("rules.json")), schedules=ScheduleStore(file("schedules.json")),
                     summaries=SummaryStore(file("summaries.json")), router=Router(["claude"]), sharing=None, session_engine=None,
                     session_store=SessionStore(file("runs.json"), templates_dir=str(Path(__file__).parents[1] / "session_templates")))
        for name, value in found.items():
            self.patch(state, name, value)
        for name in ("store", "jobs", "rules", "summaries", "room_settings", "config"):
            self.patch(mcp_bridge, name, found[name])
        self.patch(mcp_bridge, "mentions", MentionWatch())
        self.patch(mcp_bridge, "registry", None)
        self.patch(mcp_bridge, "router", None)
        for name in ("_last_read_channel", "_last_read_job_id", "_cursors"):
            self.patch(mcp_bridge, name, {})
        self.patch(channels, "_renamed", {})
        self.addCleanup(mcp_bridge._presence.pop, "claude", None)

    def patch(self, where, name, value):
        change = patch.object(where, name, value)
        change.start()
        self.addCleanup(change.stop)

    def fill(self, name="shop"):
        self.job = state.jobs.create("Add a cart", "job", name, "maya")["id"]
        self.schedule = state.schedules.create("check the orders", ["claude"], channel=name, interval_seconds=3600)["id"]
        state.summaries.write(name, "We sell shoes", "claude")
        self.messages.add("maya", "hello", channel=name)
        self.space = workspaces.local(self.config, name, "online-shop")[0]
        workspaces.link(self.dir, self.space["link_id"], self.dir)
        report = dict(id="a" * 32, channel=name, agent="claude", created=1, title="Cart")
        with reviews.closing(reviews._database(self.config)) as db, db:
            reviews.keep(db, report)
        mcp_bridge.mentions.note("claude", name, 1)
        state.router._get_ch(name)["paused"] = True

    def rename(self, old, new):
        self.settings["channels"][self.settings["channels"].index(old)] = new
        channels.rename(old, new)

    def delete(self, name):
        self.settings["channels"].remove(name)
        channels.delete(name)

    def test_everything_follows_a_new_name(self):
        self.fill()
        self.rename("shop", "store")
        self.assertEqual(state.jobs.get(self.job)["channel"], "store")
        self.assertEqual(ScheduleStore(str(self.dir / "schedules.json")).get(self.schedule)["channel"], "store", "also after a restart")
        self.assertEqual(state.summaries.get("store")["text"], "We sell shoes")
        self.assertIsNone(state.summaries.get("shop"))
        row, = workspaces.local(self.config, "store")
        self.assertEqual((row["name"], row["link_id"], row["linked"]), ("online-shop", self.space["link_id"], True))
        self.assertEqual(workspaces.local(self.config, "shop"), [])
        self.assertEqual([(r["title"], r["channel"]) for r in reviews.cards(self.config, "store")], [("Cart", "store")])
        self.assertIn("store", mcp_bridge.mentions._waiting["claude"])
        self.assertTrue(state.router.is_paused("store"))
        self.assertFalse(state.router.is_paused("shop"))

    def test_a_deleted_channel_leaves_nothing_for_a_new_one_of_its_name(self):
        self.fill()
        before = state.jobs.get(self.job)["status"]
        self.delete("shop")
        job, schedule = state.jobs.get(self.job), state.schedules.get(self.schedule)
        self.assertEqual((job["status"], job["channel"]), (before, "general"), "moves as it is")
        self.assertIn("#shop was deleted", job["messages"][-1]["text"])
        self.assertEqual((schedule["active"], schedule["channel"]), (False, "general"))
        self.settings["channels"].append("shop")
        self.assertEqual((workspaces.local(self.config, "shop"), reviews.cards(self.config, "shop"), state.summaries.get("shop")), ([], [], None))
        self.assertNotIn("claude", mcp_bridge.mentions._waiting)
        self.assertFalse(state.router.is_paused("shop"))
        self.assertTrue(self.dir.is_dir(), "the folder of a workspace stays")

    def test_the_start_finds_what_older_versions_left(self):
        for name in ("gone", "lost"):
            state.schedules.create("check", ["claude"], channel=name, interval_seconds=3600)
        job = state.jobs.create("Old one", "job", "gone", "maya")["id"]
        self.messages.add("maya", "still here", channel="lost")  # the settings file was damaged: not deleted
        channels.tidy()
        self.assertEqual([(s["channel"], s["active"]) for s in state.schedules.list_all()], [("general", False), ("lost", True)])
        self.assertEqual(state.jobs.get(job)["channel"], "general")

    def test_results_of_a_deleted_channel_stay_where_they_were_started_only(self):
        session = state.session_store.create("planning", "shop", {}, "maya", "a plan")
        row = dict(session, state="complete", output_message_id=5, setup={"origin": "side"})
        state.session_store._sessions[:] = [row]
        card = self.messages.add("system", "Result", msg_type="session_result", channel="side", metadata={"session_id": row["id"], "deleted": True})
        session_setup.mark_deleted()
        self.assertFalse(self.messages.get_by_id(card["id"])["metadata"]["deleted"], "its channel is there: an earlier start marked it wrongly")
        self.delete("shop")
        self.settings["channels"].append("shop")
        session_setup.mark_deleted()
        self.assertTrue(self.messages.get_by_id(card["id"])["metadata"]["deleted"])
        self.assertEqual(state.session_store.past("shop"), [])
        self.assertEqual(len(state.session_store.past("side")), 1)

    def test_a_message_to_the_old_name_arrives_and_one_to_nowhere_is_refused(self):
        self.rename("shop", "store")
        self.assertIn("Sent", mcp_bridge.chat_send("claude", "Done.", channel="shop"))
        self.assertEqual(self.messages.get_recent(1)[0]["channel"], "store")
        self.assertIn("Done.", mcp_bridge.chat_read("maya", channel="shop"))
        for said in (mcp_bridge.chat_send("claude", "Lost", channel="nowhere"), mcp_bridge.chat_propose_job("claude", "Lost", channel="nowhere"),
                     mcp_bridge.chat_rules("propose", "claude", rule="Lost", channel="nowhere"), mcp_bridge.chat_summary("write", "claude", "Lost", "nowhere")):
            self.assertIn("there is no channel #nowhere", said)
        self.assertEqual(len(self.messages.get_recent(10)), 1)

    def test_without_a_channel_an_agent_means_the_one_it_works_in(self):
        for text, channel in (("Everywhere", ""), ("Shop rule", "shop"), ("General rule", "general")):
            state.rules.activate(state.rules.propose(text, "maya", channel=channel)["id"])
        job = state.jobs.create("Add a cart", "job", "shop", "maya")["id"]
        self.assertIn("General rule", mcp_bridge.chat_rules("list", "claude"))
        for read in (dict(channel="shop"), dict(job_id=job)):
            mcp_bridge.chat_read("claude", channel="general")
            mcp_bridge.chat_read("claude", **read)
            told = mcp_bridge.chat_rules("list", "claude")
            self.assertIn("Shop rule", told, read)
            self.assertIn("Everywhere", told)
            self.assertNotIn("General rule", told)
            self.assertNotIn("General rule", mcp_bridge.chat_decision("list", "claude"))
            mcp_bridge.chat_propose_job("claude", "Next")
            mcp_bridge.chat_rules("propose", "claude", rule="Test first")
            mcp_bridge.chat_summary("write", "claude", "Shoes")
            self.assertEqual({m["channel"] for m in self.messages.get_recent(3)}, {"shop"}, read)

    def test_an_agent_in_a_shared_channel_reads_nothing_of_the_others(self):
        self.messages.add("maya", "private", channel="general")
        state.summaries.write("general", "private", "maya")
        self.patch(mcp_bridge, "_authenticated_instance", lambda ctx: {"name": "claude", "identity_id": 1, "epoch": 1})
        self.patch(mcp_bridge, "_work_context", {(1, 1): ("shop", 0, "room")})
        only = "Error: this task works only in #shop. Use channel='shop'."
        self.assertEqual(only, mcp_bridge.chat_resync("claude", channel="general"))
        self.assertEqual(only, mcp_bridge.chat_summary("read", "claude", channel="general"))
        self.rename("shop", "store")
        self.assertEqual(mcp_bridge._work_context[1, 1][0], "store")

    def test_tags_and_sessions_take_only_things_of_the_channel(self):
        own, other = (state.jobs.create(c, "job", c, "maya")["id"] for c in ("shop", "side"))
        for channel in ("", "shop", "side"):
            state.rules.activate(state.rules.propose(f"rule {channel}", "maya", channel=channel)["id"])
        self.assertEqual(set(refs._known("job", "shop", None)), {str(own)})
        self.assertEqual(set(refs._known("rule", "shop", None).values()), {"rule", "rule shop"})
        tmpl = state.session_store.get_template("planning")
        self.assertIn("job", session_setup.resolve(tmpl, {"job": own, "rules": [1, 2]}, "shop")[0])
        for raw in ({"job": other}, {"rules": [3]}):
            with self.assertRaises(ValueError):
                session_setup.resolve(tmpl, raw, "shop")

    def test_a_session_in_its_own_channel_finds_its_workspace(self):
        row = workspaces.local(self.config, "shop", "online-shop")[0]
        workspaces.local(self.config, "shop", "other")
        self.patch(state, "session_store", MagicMock(get_active=lambda c: {"setup": {"origin": "shop", "workspace": {"id": row["id"]}}} if c == "side" else None))
        self.assertEqual([r["name"] for r in mcp_bridge._workspaces("side")], ["online-shop"])
        self.assertEqual(mcp_bridge._workspaces("general"), [])


if __name__ == "__main__":
    unittest.main()
