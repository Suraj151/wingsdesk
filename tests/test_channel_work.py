import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI, HTTPException
import httpx

from wingsdesk.server import state
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.store import MessageStore
from wingsdesk.server.routes import channel_work, sharing, shared, rules
from wingsdesk.sharing.guest import Guest
from wingsdesk.sharing.host import InviteOptions
from wingsdesk.sharing.member_agents import MemberAgents


class Work(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = root
        self.instances = {
            "codex": dict(identity_id="codex", epoch=1, state="active", label="Codex", name="codex")
        }
        self.agents = Mock(trigger=AsyncMock(), is_available=lambda name: True)
        self.enterContext(
            patch.multiple(
                state,
                sharing=None,
                store=MessageStore(str(root / "log")),
                room_settings=dict(username="Alice", channels=["alpha", "beta", "general"]),
                registry=Mock(get_all=lambda: self.instances, get_all_names=lambda: list(self.instances)),
                agents=self.agents,
                jobs=JobStore(str(root / "jobs.json")),
                rules=RuleStore(str(root / "rules.json")),
                desktop_key="window",
                session_token="token",
                config={"server": {"data_dir": str(root)}},
            )
        )
        app = FastAPI()
        app.include_router(channel_work.routes)
        app.include_router(rules.routes)
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://localhost/api/channel-work/",
                headers={"x-session-token": "token", "x-wingsdesk-desktop": "window"},
            )
        )
        self.host = sharing.current(create=True)
        self.addAsyncCleanup(sharing.shutdown)
        await self.host.start()
        self.events = AsyncMock()
        g = Guest(root / "member", self.events, vault=Mock())
        self.enterContext(patch.object(shared, "guest", g))
        self.addAsyncCleanup(g.close)
        g.local = MemberAgents(g, lambda: self.instances, AsyncMock())
        await g.open()
        self.guest = g
        for name in ["alpha", "beta"]:
            url = self.host.invite(name, InviteOptions(agents=["codex"]))["invite"]
            key = (await g.join(url, "Asha", ["codex"]))["channel"]["key"]
            m = g.get(key)
            await asyncio.wait_for(m.ready.wait(), 5)
            if name == "alpha":
                self.key, self.m = key, m
        self.events.reset_mock()

    async def call(self, channel, method="GET", path="", code=200, **data):
        response = await self.client.request(method, channel + path, json=data)
        self.assertEqual(response.status_code, code, response.text[:300])
        return response.json()

    async def test_member_and_agent_see_only_shared_work(self):
        from wingsdesk.server import mcp_bridge as bridge
        from wingsdesk.server.session_store import SessionStore

        sessions = SessionStore(str(self.root / "private_sessions.json"))
        self.enterContext(patch.object(state, "session_store", sessions))
        sessions.create("plan", "general", {}, "Alice", goal="private goal", plan={"name": "Private", "phases": []})
        self.assertEqual(sessions.get_active("general")["goal"], "private goal")
        state.jobs.create("private job", "task", "general", "Alice")
        state.rules.propose("private rule", "Alice", active=True, channel="general")
        await self.call("alpha", "POST", "/jobs", title="shared job")
        member = await self.call(self.key)
        self.assertEqual([j["title"] for j in member["jobs"]], ["shared job"])
        self.assertEqual(member["rules"], [])
        self.assertNotIn("private goal", str(member))
        await self.call(self.key, "GET", "/sessions", 404)

        inst = self.instances["codex"]
        self.enterContext(patch.object(state, "_event_loop", asyncio.get_running_loop()))
        self.enterContext(patch.object(bridge, "_authenticated_instance", return_value=inst))
        self.enterContext(patch.multiple(bridge, _work_context={}, _last_read_channel={}, _last_read_job_id={}))
        run = asyncio.to_thread
        jobs = await run(bridge._work, None, self.key, "GET", "jobs")
        self.assertEqual([j["title"] for j in jobs], ["shared job"])
        self.assertEqual(await run(bridge._work, None, self.key, "GET", "rules"), [])
        self.assertIsNone(await run(bridge._work, None, self.key, "GET", "sessions"))
        shared = await run(bridge._work, None, self.key, "GET", "active")
        bridge.bind_work(inst, self.key, 0, shared["room"])
        for path in ("jobs", "rules", "sessions"):
            self.assertIsNone(await run(bridge._work, None, "general", "GET", path))

    async def test_separate(self):
        state.jobs.create("private", "job", "alpha", "owner")
        state.rules.propose("private", "owner")
        self.assertEqual((await self.call("alpha"))["jobs"], [])
        job = await self.call(self.key, "POST", "/jobs", title="shared", status="open", created_by="Fake")
        self.assertEqual(job["created_by"], "Asha")
        self.assertEqual(job["creator_id"], self.m.member_id)
        self.assertEqual((await self.call("alpha"))["jobs"][0]["title"], "shared")
        self.assertEqual((await self.call("beta"))["jobs"], [])
        self.assertEqual(len(state.jobs.list_all()), 1)
        await self.call("beta", "GET", "/jobs/1", 404)
        self.host.settings["channels"].append("renamed")
        self.host.rename("alpha", "renamed")
        self.assertEqual((await self.call("renamed"))["jobs"][0]["title"], "shared")
        self.host.workspaces.clear()
        self.assertEqual((await self.call("renamed"))["jobs"][0]["title"], "shared")

    async def test_stale_shared_editor(self):
        job = await self.call("alpha", "POST", "/jobs", title="Start", status="open")
        path = f"/jobs/{job['id']}"
        rule = await self.call(self.key, "POST", "/rules", action="add", text="First", reason="Keep")
        for first, second in [("alpha", self.key), (self.key, "alpha")]:
            before, after = job["title"], job["title"] + " ✨"
            job = await self.call(first, "PATCH", path, expected_title=before, title=after)
            error = await self.call(second, "PATCH", path, 412, expected_title=before, title="Overwrite", status="done")
            self.assertIn("changed", error["detail"])
            current = (await self.call(second))["jobs"][0]
            self.assertEqual((current["title"], current["status"]), (after, "open"))
            before, after = rule["text"], rule["text"] + " ✓"
            rule = await self.call(first, "POST", "/rules", action="edit", id=rule["id"], expected_text=before, text=after)
            error = await self.call(second, "POST", "/rules", 412, action="edit", id=rule["id"], expected_text=before, text="Overwrite")
            self.assertIn("changed", error["detail"])
            current = (await self.call(second))["rules"][0]
            self.assertEqual((current["text"], current["reason"]), (after, "Keep"))
        await self.call(self.key, "PATCH", path, 422, expected_title=None, title="Bad")
        await self.call("alpha", "POST", "/rules", 422, action="edit", id=rule["id"], expected_text=[], text="Bad")

    async def test_rules(self):
        r = await self.call(self.key, "POST", "/rules", action="propose", text="Check tests", reason="QA")
        self.assertEqual(r["status"], "pending")
        await self.call(self.key, "POST", "/rules", action="activate", id=r["id"])
        result = await self.call(self.key)
        self.assertEqual(result["rules"][0]["status"], "active")
        self.assertTrue(result["can_approve"])
        await self.call(self.key, "POST", "/rules", action="delete", id=r["id"])
        self.assertEqual((await self.call("alpha"))["rules"][0]["status"], "archived")
        restored = await self.call("alpha", "POST", "/rules", action="restore", id=r["id"])
        self.assertEqual(restored["status"], "active")
        self.assertEqual((await self.call("beta"))["rules"], [])
        self.assertFalse(state.rules.list_all())

    async def test_shared_job_reactions(self):
        await self.call("alpha", "POST", "/jobs", title="job", assignee="Alice/codex")
        await self.call(self.key, "POST", "/jobs/1/messages", text="hello")
        path = "/jobs/1/messages/0/react"
        for who, emoji, expected in [
            (self.key, "👍", {"Asha": "👍"}),
            ("alpha", "👍", {"Asha": "👍", "Alice": "👍"}),
            (self.key, "😂", {"Asha": "😂", "Alice": "👍"}),
            ("alpha", "", {"Asha": "😂"}),
            (self.key, "😂", {}),
        ]:
            result = await self.call(who, "POST", path, emoji=emoji, sender="fake")
            self.assertEqual(result["reactions"], expected)
            history = await self.call(self.key, "GET", "/jobs/1/messages")
            self.assertEqual(history[0].get("reactions", {}), expected)
        await self.call(self.key, "POST", path, 422, emoji="abc")
        await self.call("beta", "POST", path, 404, emoji="👍")
        await self.call(self.key, "DELETE", "/jobs/1/messages/0")
        await self.call(self.key, "POST", path, 404, emoji="👍")
        self.agents.trigger.assert_not_called()

    async def test_thread(self):
        await self.call("alpha", "POST", "/jobs", title="job", assignee="Alice/codex")
        self.agents.trigger.assert_not_called()
        await self.call(self.key, "POST", "/jobs/1/messages", text="@Alice/codex hello")
        self.agents.trigger.assert_not_called()
        await self.call("alpha", "POST", "/jobs/1/messages", text="@codex hello")
        self.agents.trigger.assert_awaited_once()
        self.assertEqual(self.agents.trigger.call_args.kwargs["job_id"], 1)
        await self.call(self.key, "DELETE", "/jobs/1/messages/1", 403)
        await self.call(self.key, "DELETE", "/jobs/1?permanent=true", 403)
        await self.call(self.key, "DELETE", "/jobs/1/messages/0")
        await self.call("alpha", "DELETE", "/jobs/1?permanent=true", 403)
        await self.call(self.key, "DELETE", "/jobs/1")
        restored = await self.call("alpha", "PATCH", "/jobs/1", status="restore")
        self.assertEqual(restored["status"], "done")
        self.assertTrue(restored["messages"])

    async def test_a_message_sent_again_is_stored_and_asked_once(self):
        """The answer was lost, or the person clicked Cancel: the words are there, and the same send comes again."""
        import io
        from starlette.datastructures import UploadFile
        from wingsdesk.server.routes import jobs as private
        await self.call("alpha", "POST", "/jobs", title="Job")
        upload = UploadFile(io.BytesIO(b"hi"), filename="test.txt", size=2)
        file = (await self.host.files.upload(self.host.rooms["alpha"], self.m.member_id, upload, "", lambda: None))["file"]["file_id"]
        for who, more in ((self.key, dict(file_ids=[file])), ("alpha", {})):
            words = dict(text="@Alice/codex go", client_id="one", **more)
            first = await self.call(who, "POST", "/jobs/1/messages", **words)
            self.assertEqual((await self.call(who, "POST", "/jobs/1/messages", **words))["id"], first["id"])
            await self.call(who, "POST", "/jobs/1/messages", text="@Alice/codex go", client_id="two")  # the same words on purpose
            await self.call(who, "POST", "/jobs/1/messages", text="@Alice/codex go")
            for wrong in ("", "x" * 129, 5, ["one"]):
                await self.call(who, "POST", "/jobs/1/messages", 422, text="no", client_id=wrong)
        self.assertEqual(len(await self.call("alpha", path="/jobs/1/messages")), 6, "each sender's own, though both say one")
        self.assertEqual(self.agents.trigger.await_count, 3)
        # A private channel
        app = FastAPI()
        app.include_router(private.routes)
        self.agents.trigger.reset_mock()
        with patch.object(state, "router", Mock(get_targets=lambda *_: ["codex"])), patch.object(state, "registry", None), \
                patch("wingsdesk.server.routes.jobs.channel_agents.allowed", lambda *_: True):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as page:
                job = state.jobs.create("Mine", "job", "general", "Alice")["id"]
                send = lambda **more: page.post(f"/api/jobs/{job}/messages", json=dict(text="@codex go", sender="Alice", **more))  # noqa: E731
                ids = [(await send(client_id=c)).json()["id"] for c in ("one", "one", "two")]
                self.assertEqual((ids, (await send(client_id="x" * 129)).status_code), ([0, 0, 1], 422))
                self.assertNotIn("repeated", (await send(client_id="one")).json())
        self.assertEqual(self.agents.trigger.await_count, 2)

    async def test_a_message_sent_again_does_what_the_first_try_did_not(self):
        """Asking one of two agents fails: the person reads "not sent". The same send asks the other one, and stores nothing."""
        from wingsdesk.server.routes import jobs as private
        reached, broken = [], {"claude"}

        async def trigger(name, **_):
            await asyncio.sleep(0)
            if name in broken:
                raise OSError("no space")
            reached.append(name)
        self.agents.trigger.side_effect = trigger
        app = FastAPI()
        app.include_router(private.routes)
        job = state.jobs.create("Mine", "job", "general", "Alice")["id"]
        with patch.object(state, "router", Mock(get_targets=lambda *_: ["codex", "claude"])), patch.object(state, "registry", None), \
                patch("wingsdesk.server.routes.jobs.channel_agents.allowed", lambda *_: True):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://localhost") as page:
                send = lambda key: page.post(f"/api/jobs/{job}/messages", json=dict(text="@all go", sender="Alice", client_id=key))  # noqa: E731
                self.assertEqual((await send("one")).status_code, 500)
                self.assertEqual((await send("one")).status_code, 500, "still not asked, and still said so")
                broken.clear()
                self.assertEqual([r.status_code for r in await asyncio.gather(send("one"), send("one"))], [200, 200])
                self.assertEqual((reached, len(state.jobs.get_messages(job))), (["codex", "claude"], 1))
                # Deleted meanwhile: the same words are a new message.
                state.jobs.delete_message(job, 0)
                self.assertEqual((await send("one")).json()["id"], 1)
                self.assertEqual(reached, ["codex", "claude"] * 2)
        # A team channel: the file belongs to the message, and the agent is asked, though the first try stopped before both.
        import io
        from starlette.datastructures import UploadFile
        reached.clear()
        await self.call("alpha", "POST", "/jobs", title="Job")
        room = self.host.rooms["alpha"]
        file = (await self.host.files.upload(room, "owner", UploadFile(io.BytesIO(b"hi"), filename="test.txt", size=2), "", lambda: None))["file"]["file_id"]
        words, work = dict(text="@Alice/codex go", client_id="one", file_ids=[file]), self.host.work(room)
        with patch.object(work, "finish", side_effect=OSError("no space")), self.assertRaises(OSError):
            await self.call("alpha", "POST", "/jobs/1/messages", **words)
        said = await self.call("alpha", "POST", "/jobs/1/messages", **words)
        self.assertEqual((said["id"], reached, len(await self.call("alpha", path="/jobs/1/messages"))), (0, ["codex"], 1))
        self.assertEqual(self.host.one("SELECT uid FROM files WHERE file_id=?", file)[0], "job:" + said["uid"])
        again = await self.call("alpha", "POST", "/jobs/1/messages", **words)
        self.assertEqual((again["id"], reached), (0, ["codex"]))
        self.assertFalse({"unfinished", "repeated"} & {*said, *again, *(await self.call("alpha", path="/jobs/1/messages"))[0]})
        # Two members' agents have the same name, and a person can be called like an agent.
        add = lambda member, agent: work.jobs.add_message(1, "codex", "done", member_id=member, agent=agent, client_id="x")["id"]  # noqa: E731
        self.assertEqual([add("m1", "Ben"), add("m2", "Eve"), add("m1", None), add("m1", "Ben"), add("m2", "Eve")], [1, 2, 3, 1, 2])

    async def test_member_job_mention(self):
        await self.call("alpha", "POST", "/jobs", title="Job")
        await self.call(self.key, "POST", "/jobs/1/messages", text="@Asha/codex go")
        async with asyncio.timeout(4):
            while not self.guest.local.trigger.await_count:
                await asyncio.sleep(0.02)
        self.assertEqual(self.guest.local.trigger.call_args.kwargs["job_id"], 1)
        self.assertEqual(self.guest.local.trigger.call_args.kwargs["channel"], self.key)

    async def test_agent_reply_bound_to_channel(self):
        from wingsdesk.server import mcp_bridge as bridge
        inst = self.instances["codex"]
        state.registry.resolve_token.return_value = inst
        self.enterContext(patch.object(state, "_event_loop", asyncio.get_running_loop()))
        self.enterContext(patch.object(bridge, "_authenticated_instance", return_value=inst))
        for name in ("_work_context", "_last_read_channel", "_last_read_job_id"):
            self.enterContext(patch.object(bridge, name, {}))
        state.jobs.create("private", "job", "general", "owner")
        for channel in ("alpha", "beta"):
            await self.call(channel, "POST", "/jobs", title=channel)
        result = await self.client.get("http://localhost/api/rules/active",
            params=dict(channel=self.key, job_id=1), headers={"authorization": "Bearer fake"})
        self.assertEqual(result.status_code, 200)
        self.assertIn("room", result.json())
        run = asyncio.to_thread
        self.assertIn("alpha", await run(bridge.chat_read, sender="codex", job_id=1))
        self.assertIn("Error", await run(bridge.chat_send, "codex", "wrong", channel="beta"))
        self.assertIn("Sent", await run(bridge.chat_send, "codex", "correct @codex"))
        self.assertIn("Proposed", await run(bridge.chat_rules, "propose", "codex", "Check tests"))
        self.assertEqual((await self.call("alpha"))["jobs"][0]["messages"][0]["text"], "correct @Asha/codex")
        self.assertFalse((await self.call("beta"))["jobs"][0]["messages"])
        self.assertFalse(state.jobs.list_all()[0]["messages"])
        self.assertFalse(state.rules.list_all())

    async def test_an_agent_in_shared_work_never_reaches_private_channels(self):
        """Synthetic private and shared channels. First task, changed job, reconnect, restart of the app, back to the owner."""
        from wingsdesk.server import mcp_bridge as bridge
        inst = self.instances["codex"]
        state.registry.resolve_token.return_value = inst
        state.registry.configure_mock(**{"family_instance_count.return_value": 1, "is_agent_family.return_value": False,
                                         "is_registered.return_value": True, "is_pending.return_value": False, "get_bases.return_value": {}, "may_return.side_effect": lambda: [inst]})
        self.enterContext(patch.object(state, "_event_loop", asyncio.get_running_loop()))
        self.enterContext(patch.object(bridge, "_authenticated_instance", side_effect=lambda ctx: inst))
        for name in ("_work_context", "_last_read_channel", "_last_read_job_id", "_cursors", "_empty_read_count"):
            self.enterContext(patch.object(bridge, name, {}))
        private_job = state.jobs.create("private job", "job", "general", "owner")["id"]
        self.enterContext(patch.multiple(
            bridge, _CURSORS_FILE=self.root / "cursors.json", store=state.store, jobs=state.jobs, rules=state.rules,
            registry=state.registry, room_settings=state.room_settings,
            summaries=Mock(get=lambda channel: dict(text="private summary"))))
        state.store.add("Alice", "private words", channel="general")
        state.rules.propose("private rule", "Alice", active=True, channel="general")
        for title in ("first", "second"):
            await self.call("alpha", "POST", "/jobs", title=title)

        async def woken(channel, job=0):
            result = await self.client.get("http://localhost/api/rules/active", params=dict(channel=channel, job_id=job),
                                           headers={"authorization": "Bearer fake"})
            self.assertEqual(result.status_code, 200)

        async def tools():
            run = asyncio.to_thread
            return dict(read=await run(bridge.chat_read, "codex", channel="general"),
                        job=await run(bridge.chat_read, "codex", job_id=private_job, channel="general"),
                        resync=await run(bridge.chat_resync, "codex", channel="general"),
                        summary=await run(bridge.chat_summary, "read", "codex", channel="general"),
                        rules=await run(bridge.chat_rules, "list", "codex", channel="general"),
                        names=await run(bridge.chat_channels),
                        send=await run(bridge.chat_send, "codex", "from shared work", channel="general"),
                        propose=await run(bridge.chat_propose_job, "codex", "title", channel="general"))

        async def closed(when):
            for tool, answer in (await tools()).items():
                with self.subTest(when, tool=tool):
                    self.assertNotIn("private", answer)
                    self.assertNotIn("general", answer)
                    if tool != "names":
                        self.assertIn("Error", answer)
            self.assertEqual(len(state.store.get_recent(50, channel="general")), before, when)

        def restart():
            bridge._work_context.clear()
            bridge._load_cursors()

        before = len(state.store.get_recent(50, channel="general"))
        await woken("alpha")
        await closed("first task")
        await woken("alpha", 1)
        await closed("a job")
        await woken("alpha", 2)
        await closed("another job")
        self.assertEqual("Error: this task works only in job_id=2 of #alpha. Use job_id=2.",
                         await asyncio.to_thread(bridge.chat_read, "codex", job_id=1))
        restart()  # the agent works on in its terminal and calls again with the same registration
        await closed("restart of the app")
        self.assertEqual("Error: this task works only in job_id=2 of #alpha. Use job_id=2.",
                         await asyncio.to_thread(bridge.chat_read, "codex", job_id=1))
        self.host.settings["channels"].append("renamed")
        self.host.rename("alpha", "renamed")
        bridge.migrate_cursors_rename("alpha", "renamed")
        restart()
        self.assertEqual(bridge._work_context[bridge._key(inst)][0], "renamed")
        await closed("renamed channel and restart")

        await woken("general")
        answers = await tools()
        self.assertIn("private words", answers["read"])
        self.assertIn("general", answers["names"])
        self.assertIn("Sent", answers["send"])
        restart()
        self.assertIn("general", await asyncio.to_thread(bridge.chat_channels))

        before = len(state.store.get_recent(50, channel="general"))
        await woken("renamed")
        (self.root / "work_limits.json").write_text("{damaged")
        restart()
        await closed("damaged file")
        await woken("general")
        self.assertIn("private summary", (await tools())["summary"])

        # A limit that cannot be saved would be gone after a restart, so the shared task is not handed over.
        with patch.object(bridge.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                await woken("renamed")

    async def test_attachment_bound_to_author_and_job(self):
        import io
        from starlette.datastructures import UploadFile
        await self.call("alpha", "POST", "/jobs", title="files")
        upload = UploadFile(io.BytesIO(b"hi"), filename="test.txt", size=2)
        result = await self.host.files.upload(self.host.rooms["alpha"], self.m.member_id,
                                              upload, "", lambda: None)
        ids = [result["file"]["file_id"]]
        for who, status in (("alpha", 404), (self.key, 200), (self.key, 404)):
            await self.call(who, "POST", "/jobs/1/messages", status, text="file", file_ids=ids)

    async def test_member_and_agent_shared_changes(self):
        from wingsdesk.server import mcp_bridge as bridge
        inst = self.instances["codex"]
        self.enterContext(patch.object(state, "_event_loop", asyncio.get_running_loop()))
        self.enterContext(patch.object(bridge, "_authenticated_instance", return_value=inst))
        self.enterContext(patch.object(bridge, "_work_context", {}))
        notices = self.enterContext(patch.object(self.host, "notice", wraps=self.host.notice))

        async def agent(kind, action, rid=0, text=""):
            result = await asyncio.to_thread(bridge.chat_channel_work, "codex", self.key, kind, action, rid, text)
            self.assertNotIn("Error", result)
            return result

        await agent("job", "add", text="Fix cart")
        self.assertIn("Asha’s agent codex added", notices.call_args.args[1])
        await agent("job", "edit", 1, "Fix cart now")
        await agent("job", "edit", 1, "Fix checkout")
        self.assertEqual(notices.call_count, 2)
        await agent("job", "remove", 1)
        self.assertIn("removed", notices.call_args.args[1])
        await self.call(self.key, "PATCH", "/jobs/1", status="restore")
        self.assertIn("restored", notices.call_args.args[1])
        await self.call(self.key, "POST", "/rules", action="add", text="Test first")
        await agent("rule", "edit", 1, "Test twice")
        self.assertEqual((await self.call("alpha"))["rules"][0]["text"], "Test first")
        await self.call(self.key, "POST", "/rules", action="activate", id=2)
        self.assertEqual((await self.call("alpha"))["rules"][0]["text"], "Test twice")
        await agent("rule", "remove", 1)
        await self.call("alpha", "POST", "/rules", action="edit", id=1, text="New")
        await self.call(self.key, "POST", "/rules", 409, action="activate", id=3)
        await agent("rule", "remove", 1)
        await self.call(self.key, "POST", "/rules", action="activate", id=4)
        self.assertEqual((await self.call("alpha"))["rules"][0]["status"], "archived")
        self.assertEqual((await self.call("beta"))["rules"], [])

    async def test_a_read_doesnt_search_for_a_host_known_to_be_away(self):
        """Pages that read many channels (Rules, all jobs) must not wait seconds for a host that is away. Its own connection
        keeps looking for it; once that finds it, reads go through again. Changes still try."""
        await self.call(self.key, "POST", "/rules", action="propose", text="Kept by the host", reason="QA")
        calls = self.enterContext(patch.object(self.m.link, "call", wraps=self.m.link.call))
        await self.m.stop()  # its connection is held still here, so that it can't say "live" in between
        self.m.status = "offline"
        began = asyncio.get_running_loop().time()
        work = lambda: sum(c.args[:2] == ("POST", "/work") for c in calls.call_args_list)  # not the connection's own
        await self.call(self.key, code=503)
        self.assertLess(asyncio.get_running_loop().time() - began, .5)
        self.assertEqual(work(), 0)
        await self.call(self.key, "POST", "/rules", action="propose", text="A change still tries", reason="QA")
        self.assertEqual(work(), 1)
        self.m.status = "live"  # what its connection says when the host answers again
        self.m.start()
        self.assertEqual({r["text"] for r in (await self.call(self.key))["rules"]}, {"Kept by the host", "A change still tries"})

    async def test_the_same_rule_change_twice_is_done_once(self):
        """Two clicks on Approve (or a request sent again) approve once and say it once, in the channel and on the page."""
        notices = self.enterContext(patch.object(self.host, "notice", wraps=self.host.notice))
        r = await self.call(self.key, "POST", "/rules", action="propose", text="Ask first", reason="QA")
        for action, status in (("activate", "active"), ("delete", "archived"), ("restore", "active")):
            before = notices.call_count
            first, again = await asyncio.gather(*(self.call(self.key, "POST", "/rules", action=action, id=r["id"]) for _ in range(2)))
            self.assertEqual((first["status"], again["status"]), (status, status))
            self.assertEqual(notices.call_count - before, 1, (action, [c.args[1] for c in notices.call_args_list[before:]]))
            self.assertEqual(sum(x["id"] == r["id"] for x in (await self.call(self.key))["rules"]), 1)

    async def test_agent_cannot_approve_or_remove_rules_directly(self):
        from wingsdesk.sharing.work import Actor
        from fastapi import HTTPException
        room = self.host.work(self.host.rooms["alpha"])
        actor = Actor("owner", "owner", "codex")
        for action in ("add", "activate", "delete", "restore", "edit"):
            with self.assertRaises(HTTPException) as error:
                await room.run("alpha", actor, "POST", "rules", dict(action=action, id=1, text="Test"))
            self.assertEqual(error.exception.status_code, 403)
        self.assertFalse(room.snapshot(actor)["can_approve"])

    async def test_the_line_about_an_edited_file_never_has_its_name(self):
        from wingsdesk.sharing.work import Actor
        self.host.letters.offer(self.host.rooms["alpha"], "owner", {"ids": []})
        made = (await channel_work.execute("alpha", "POST", "workspaces", {"name": "shop"}))["id"]
        mark, me = "a1" * 12, self.m.member_id
        body = dict(workspace=made, file=mark, people=["owner", me, me, "stranger"])
        with self.assertRaises(HTTPException):  # no copy of it yet
            await channel_work.execute("alpha", "POST", "edited", body)
        await channel_work.execute("alpha", "POST", "copies", {"ids": [made]})
        await channel_work.execute("alpha", "POST", "edited", body)
        await channel_work.execute("alpha", "POST", "edited", body)  # the same again at once is no news
        lines = [m for m in state.store.get_recent(50, channel="alpha") if "edited a file" in m["text"]]
        self.assertEqual([(m["text"], m["file"]) for m in lines], [("Alice and Asha edited a file in Alice/shop.", mark)])
        await channel_work.execute("alpha", "POST", "edited", body | dict(people=[me], said=3, done=1))
        self.assertEqual(state.store.get_recent(1, channel="alpha")[0]["text"], "Asha discussed a file in Alice/shop: 3 new messages, 1 done.")
        with self.assertRaises(HTTPException):
            await channel_work.execute("alpha", "POST", "edited", body | dict(said=-1))
        async with asyncio.timeout(5):
            while not any(m.get("file") == mark for m in self.m.messages.values()):
                await asyncio.sleep(.02)
        with self.assertRaises(HTTPException):  # only for an own copy
            await channel_work.execute(self.key, "POST", "edited", body)
        room = self.host.work(self.host.rooms["alpha"])
        for actor, change in ((Actor("owner", "Alice", "codex"), {}), (Actor("owner", "Alice", ""), dict(file="src/cart.py")),
                              (Actor("owner", "Alice", ""), dict(file=None)), (Actor("owner", "Alice", ""), dict(people=[])), (Actor("owner", "Alice", ""), dict(people="me"))):
            with self.assertRaises(HTTPException, msg=change):
                await room.run("alpha", actor, "POST", "edited", body | change)

    async def test_quick_messages_come_at_once_in_order_and_only_to_their_member(self):
        got, came = [], []
        self.host.quick_came = lambda channel, sender, body: came.append((channel, sender, body))
        async def send(event):
            if event.get("type") == "quick":
                got.append((event["channel"], event["sender"], event["body"]["n"]))
        self.guest.send = send
        room, me = self.host.rooms["alpha"], self.m.member_id
        async with asyncio.timeout(5):
            while (room, me) not in self.host.quick.boxes:
                await asyncio.sleep(.02)
        for n in range(300):
            self.host.quick.send(room, "owner", {"to": me, "body": {"n": n}})
        async with asyncio.timeout(5):
            while len(got) < 300:
                await asyncio.sleep(.02)
        self.assertEqual(got, [(self.key, "owner", n) for n in range(300)])
        await self.m.link.call("POST", "/quick", {"to": "owner", "body": {"n": 1}})
        self.assertEqual(came, [("alpha", me, {"n": 1})])
        for bad in ({"to": me, "body": []}, {"to": "x", "body": {}}, {"to": None, "body": {}}, {"to": "owner", "body": {}}):
            with self.assertRaises(HTTPException, msg=bad):
                self.host.quick.send(room, "owner", bad)
        # Nobody takes them: they don't pile up.
        box = self.host.quick.boxes[room, me]
        self.m.quick.cancel()
        for n in range(1500):
            self.host.quick.send(room, "owner", {"to": me, "body": {"n": n, "x": "y" * 20000}})
        self.assertLessEqual(box.bytes, 8_100_000)
        self.assertEqual(box.bytes, sum(r[4] for r in box.rows))
        self.host.quick.forget(room, me)
        with self.assertRaises(HTTPException):
            self.host.quick.send(room, "owner", {"to": me, "body": {}})

