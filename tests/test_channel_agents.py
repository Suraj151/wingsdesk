"""Which agents are in a private channel: wake-ups, tools, jobs, sessions, names, files and who may change it."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from tests.test_identity_contract import auth_ctx
from wingsdesk.server import channel_agents, channels, dispatch, mcp_bridge as mcp, session_setup, settings, state
from wingsdesk.server.agents import AgentTrigger
from wingsdesk.server.app import app
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.mention_watch import MentionWatch
from wingsdesk.server.registry import RuntimeRegistry
from wingsdesk.server.router import Router
from wingsdesk.server.routes import ask
from wingsdesk.server.store import MessageStore

BASES = {name: {"label": name.title(), "color": "#888"} for name in ("claude", "codex", "gemini")}


class ChannelAgents(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.registry = RuntimeRegistry(str(self.dir))
        self.registry.seed(BASES)
        self.tokens = {n: self.registry.register(n)["token"] for n in ("claude", "codex")}
        self.router = Router([*BASES], default_mention="none", online_checker=lambda: set(self.registry.get_active_names()))
        self.store, self.jobs = MessageStore(self.dir / "chat.jsonl"), JobStore(str(self.dir / "jobs.json"))
        self.room = {"channels": ["general", "design", "other"], "username": "Ben"}
        agents = AgentTrigger(self.registry, data_dir=str(self.dir))
        agents.selection_version = lambda name, channel: None if channel_agents.allowed(channel, name) else False
        self.enterContext(patch.multiple(
            state, store=self.store, registry=self.registry, router=self.router, jobs=self.jobs, agents=agents, sharing=None,
            session_engine=None, session_store=None, ws_clients=set(), room_settings=self.room, _event_loop=None,
            config={"agents": BASES, "server": {"data_dir": str(self.dir)}}, session_token="secret", desktop_key="window"))
        self.enterContext(patch.multiple(mcp, store=self.store, registry=self.registry, router=self.router, jobs=self.jobs, agents=agents,
                                         room_settings=self.room, mentions=MentionWatch(), is_online=lambda name: True,
                                         _presence={}, _cursors={}, _last_read_channel={}, _last_read_job_id={}))
        self.page = TestClient(app, client=("127.0.0.1", 5), headers={"x-session-token": "secret", "x-wingsdesk-desktop": "window"})

    def set(self, agent, added, channel="design", code=200, **kw):
        reply = self.page.post("/api/channel-agents", json=dict(channel=channel, agent=agent, added=added), **kw)
        self.assertEqual(reply.status_code, code, reply.text)
        return reply.json()

    def queue(self, name):
        path = self.dir / f"{name}_queue.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def say(self, text, channel="design", sender="Ben"):
        msg = self.store.add(sender, text, channel=channel)
        asyncio.run(dispatch._handle_new_message(msg))
        return msg

    def woken(self):
        return {n: len(self.queue(n)) for n in self.tokens}

    def last(self):
        return self.store.get_recent(1)[0]

    # --- who is in it ---

    def test_without_a_list_everyone_is_in(self):
        self.assertTrue(channel_agents.allowed("design", "claude") and channel_agents.allowed("design", "anything-new"))
        self.say("@all hello")
        self.assertEqual(self.woken(), dict(claude=1, codex=1))
        self.assertNotIn("channel_agents", self.room)

    def test_removed_gets_nothing_there_and_everything_elsewhere(self):
        self.assertEqual(self.set("codex", False), {"channel_agents": {"design": ["claude"]}})
        self.say("@all hello")
        self.assertEqual(self.woken(), dict(claude=1, codex=0))
        self.assertEqual(self.last()["sender"], "Ben", "@all says nothing about who is not in it")
        self.say("@codex hello")
        self.assertEqual(self.woken(), dict(claude=1, codex=0))
        self.assertEqual((self.last()["sender"], "codex is not in #design" in self.last()["text"]), ("system", True))
        self.say("@codex hello", "other")
        self.assertEqual(self.woken(), dict(claude=1, codex=1))

    def test_what_waited_is_not_handed_over_also_after_adding_again(self):
        from wingsdesk.agents.wrapper import _selected_entry
        path = self.dir / "codex_queue.jsonl"
        def open_():
            return [_selected_entry(path, e) for e in self.queue("codex")]
        self.say("@codex one")
        self.say("@codex elsewhere", "other")
        old = [{k: v for k, v in e.items() if k != "queued_at"} for e in self.queue("codex")]  # as before the update
        self.assertTrue(all(_selected_entry(path, e) for e in old))
        self.assertEqual(open_(), [True, True])
        self.set("codex", False)
        self.assertEqual(open_(), [False, True])
        self.assertEqual([_selected_entry(path, e) for e in old], [False, True])
        self.set("codex", True)
        self.assertEqual(open_(), [False, True])
        self.say("@codex two")
        self.assertEqual(open_(), [False, True, True])

    def test_nobody_waits_for_a_removed_agent(self):
        from unittest.mock import AsyncMock
        from wingsdesk.server import broadcast, mcp_bridge
        from wingsdesk.server.channel_activity import Activity
        from wingsdesk.server.routes import channel_agents as route
        activity = Activity(AsyncMock())
        async def run():
            with patch.object(broadcast, "_progress", activity):
                for channel in ("design", "other"):
                    activity.queued("codex", channel)
                    mcp_bridge.mentions.note("codex", channel, 1)
                activity.queued("claude", "design")
                await route.change(route.Change(channel="design", agent="codex", added=False))
                activity.heartbeat("codex", True)
                self.assertEqual({n: (r["channel"], r.get("also")) for n, r in activity.rows.items()},
                                 {"codex": ("other", None), "claude": ("design", None)})
                self.assertEqual(list(mcp_bridge.mentions._waiting["codex"]), ["other"])
                activity.timer.cancel()
        self.addCleanup(mcp_bridge.mentions.forget, "codex")
        asyncio.run(run())

    def test_an_agent_cannot_wake_one_that_is_out(self):
        self.set("codex", False)
        self.say("@codex please check", sender="claude")
        self.assertEqual(self.woken()["codex"], 0)

    def test_the_last_one_out_and_back(self):
        self.set("codex", False)
        self.assertEqual(self.set("claude", False), {"channel_agents": {"design": []}}, "nobody is not the same as no list")
        self.say("@all hello")
        self.assertEqual(self.woken(), dict(claude=0, codex=0))
        self.set("claude", True)
        self.say("@all hello again")
        self.assertEqual(self.woken(), dict(claude=1, codex=0))

    def test_twice_is_once(self):
        self.assertEqual(self.set("codex", False), self.set("codex", False))
        self.assertEqual(self.set("codex", True), self.set("codex", True))
        self.assertEqual(sorted(self.room["channel_agents"]["design"]), ["claude", "codex"])

    def test_a_new_agent_does_not_join_a_chosen_list(self):
        self.set("codex", False)
        self.registry.register("gemini")
        self.assertFalse(channel_agents.allowed("design", "gemini"))
        self.assertTrue(channel_agents.allowed("general", "gemini"))

    def test_who_is_not_running_now_but_wrote_here_stays(self):
        self.store.add("gemini", "earlier work", channel="design")
        self.set("codex", False)
        self.assertTrue(channel_agents.allowed("design", "gemini"))
        self.set("gemini", False)
        self.assertEqual(self.room["channel_agents"]["design"], ["claude"])

    # --- what its tools do ---

    def test_tools_are_closed_there(self):
        ctx = auth_ctx(self.tokens["codex"])
        self.store.add("Ben", "secret plan", channel="design")
        self.store.add("Ben", "open talk", channel="other")
        job = self.jobs.create("Plan", "job", "design", "Ben", body="secret body")["id"]
        self.set("codex", False)
        size = len(self.store.get_recent(100))
        for answer in (mcp.chat_read(sender="codex", channel="design", ctx=ctx), mcp.chat_read(sender="codex", job_id=job, ctx=ctx),
                       mcp.chat_send(sender="codex", message="hi", channel="design", ctx=ctx),
                       mcp.chat_send(sender="codex", message="hi", job_id=job, ctx=ctx),
                       mcp.chat_send(sender="codex", message="hi", channel="other", job_id=job, ctx=ctx),
                       mcp.chat_propose_job(sender="codex", title="x", channel="design", ctx=ctx)):
            self.assertIn("you are not in #design", answer)
            self.assertNotIn("secret", answer)
        self.assertEqual((len(self.store.get_recent(100)), self.jobs.get(job).get("messages", [])), (size, []))
        secret = next(m["id"] for m in self.store.get_recent(100) if m["text"] == "secret plan")
        self.jobs.add_message(job, "Ben", "in the job")
        for emoji in ("👍", ""):
            for here in (dict(message_id=secret), dict(message_id=0, job_id=job)):
                self.assertIn("you are not in #design", mcp.chat_react(sender="codex", emoji=emoji, ctx=ctx, **here))
        self.assertFalse(self.store.get_by_id(secret).get("reactions") or self.jobs.get_messages(job)[0].get("reactions"))
        self.assertIn("claude", mcp.chat_react(sender="claude", message_id=secret, ctx=auth_ctx(self.tokens["claude"])))
        everything = mcp.chat_read(sender="codex", since_id=-1, ctx=ctx)
        self.assertIn("open talk", everything)
        self.assertNotIn("secret plan", everything)
        self.assertEqual(json.loads(mcp.chat_channels(ctx=ctx)), ["general", "other"])
        self.assertIsNone(mcp.waiting_for("codex", "design"))
        self.assertIn("secret plan", mcp.chat_read(sender="claude", channel="design", ctx=auth_ctx(self.tokens["claude"])))

    def test_no_reminder_for_work_from_before(self):
        self.say("@codex hello")
        self.assertIn("design", mcp.mentions._waiting["codex"])
        self.set("codex", False)
        self.assertNotIn("design", mcp.mentions._waiting.get("codex", {}))

    def test_jobs_and_asking_later(self):
        job = self.jobs.create("Plan", "job", "design", "Ben")["id"]
        self.set("codex", False)
        self.page.post(f"/api/jobs/{job}/messages", json=dict(text="@codex @claude start", sender="Ben", ask=True)).raise_for_status()
        self.assertEqual(self.woken(), dict(claude=1, codex=0))
        self.assertEqual(ask.mark({"channel": "design"}, "Ben", "@codex hello"), {"asked": []})
        with patch.object(ask.broadcast, "_broadcast", Mock(side_effect=lambda raw: asyncio.sleep(0))):
            msg = self.store.add("Ben", "hello", channel="design", metadata={"asked": []})
            self.assertEqual(self.page.post(f"/api/messages/{msg['id']}/ask", json={"agents": ["codex"]}).status_code, 409)
        self.assertEqual(self.page.post("/api/trigger-agent", json=dict(agent="codex", message="x", channel="design")).status_code, 409)
        self.assertEqual(self.woken()["codex"], 0)

    def test_a_button_does_not_say_asked_when_nobody_was(self):
        ask = lambda: self.page.post("/api/trigger-agent", json=dict(agent="claude", message="x", channel="design"))
        self.assertEqual((ask().status_code, self.woken()["claude"]), (200, 1))
        with patch.object(state.agents, "trigger_sync", return_value=False):
            answer = ask()
        self.assertEqual((answer.status_code, "can't be asked" in answer.json()["error"]), (409, True))

    def test_sessions(self):
        self.set("codex", False)
        tmpl = dict(id="t", roles=["writer"], phases=[])
        _, words, status = session_setup.begin_with(tmpl, "design", "goal", "Ben", {"writer": "codex"})
        self.assertEqual((status, "codex is not in #design" in words), (409, True))

    # --- the list itself ---

    def test_only_the_owners_window(self):
        for headers in ({"x-wingsdesk-desktop": "wrong"}, {"x-session-token": "wrong"},
                        {"x-session-token": "", "Authorization": "Bearer " + self.tokens["codex"]}):
            self.assertEqual(self.page.post("/api/channel-agents", headers=headers, json=dict(channel="design", agent="codex", added=False)).status_code, 403)
        self.assertNotIn("channel_agents", self.room)

    def test_wrong_requests(self):
        self.set("codex", False, "nowhere", 404)
        self.set("nobody", True, code=409)
        for body in ({}, dict(channel="design", agent="codex"), dict(channel="design", agent="codex", added="yes"), dict(channel=1, agent=2, added=True)):
            self.assertIn(self.page.post("/api/channel-agents", json=body).status_code, (400, 422))
        with patch.object(state, "sharing", SimpleNamespace(rooms={"design": "r"})):
            self.set("codex", False, code=409)
        self.assertNotIn("channel_agents", self.room)

    def test_a_full_disk_changes_nothing(self):
        with patch.object(settings, "_save_settings", side_effect=OSError(28, "full")):
            self.set("codex", False, code=507)
        self.assertTrue(channel_agents.allowed("design", "codex"))

    def test_it_is_kept(self):
        self.set("codex", False)
        with patch.object(state, "room_settings", {}):
            settings._load_settings()
            self.assertEqual(channel_agents.lists(), {"design": ["claude"]})

    def test_damaged_lists(self):
        for bad in (5, [], {"design": "claude"}, {"gone": ["claude"]}, {"design": [1, None]}):
            self.room["channel_agents"] = bad
            channel_agents.clean()
            self.assertEqual(self.room["channel_agents"], {"design": []} if bad == {"design": [1, None]} else {})

    def test_channel_and_agent_names(self):
        self.set("codex", False)
        channel_agents.rename_channel("design", "shop")
        self.assertEqual(channel_agents.lists(), {"shop": ["claude"]})
        self.assertTrue(channel_agents.rename_agent("claude", "claude-1"))
        self.assertFalse(channel_agents.rename_agent("codex", "codex-1"))
        self.assertEqual(channel_agents.lists(), {"shop": ["claude-1"]})
        channel_agents.delete_channel("shop")
        self.assertEqual(channel_agents.lists(), {})

    def test_an_agent_renamed_while_it_runs(self):
        self.set("codex", False)
        mcp.migrate_identity("claude", "claude-1")
        self.assertEqual(json.loads((self.dir / "settings.json").read_text())["channel_agents"], {"design": ["claude-1"]})


if __name__ == "__main__":
    unittest.main()
