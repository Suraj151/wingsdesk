"""Two local clients, one isolated host database and a real loopback listener."""
import asyncio
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
import httpx

from tests.sharing_room import Traces
from wingsdesk.message_limits import MESSAGE_BYTES, MESSAGE_CHARS
from wingsdesk.server import dispatch, mcp_bridge, state
from wingsdesk.server.routes import sharing
from wingsdesk.server.store import MessageStore


class Sharing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Exercise legacy loopback credentials without exposing the test host on a real LAN.
        async def local(lan,channel,options):
            await lan.host.start()
            return lan.host.invite(channel,options)
        self.enterContext(patch("wingsdesk.sharing.lan.Lan.invite",local))
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(directory)
        self.traces = Traces(self, self.home)
        self.store = MessageStore(str(self.home / "log"))
        self.agents = {}
        self.settings = dict(username="Maya", channels=["general", "one", "two"])
        self.enterContext(patch.multiple(state, sharing=None, store=self.store,
            room_settings=self.settings, registry=Mock(get_all_names=lambda: ["Bot2"], get_all=lambda: self.agents, get_instance=lambda name: self.agents.get(name)),
            desktop_key="owner-window", session_token="private", config={"server": {"data_dir": directory}, "agents": {"bot": {}}}))
        # A test room owns its database for exactly the lifetime of its temporary directory.
        from wingsdesk.server.routes import workspace_use
        self.enterContext(patch.object(workspace_use, "_access", None))
        def close_access():
            if workspace_use._access is not None:
                workspace_use._access.db.close()
        self.addCleanup(close_access)
        app = FastAPI()
        app.include_router(sharing.routes)
        self.owner = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost/api/sharing/",
            headers={"x-session-token": "private"}))
        self.addAsyncCleanup(sharing.shutdown)

    async def invite(self, channel="one", uses=1, selected=None):
        if selected is None:
            selected = [name for name, agent in self.agents.items() if agent["state"] == "active"]
        res = await self.owner.post(channel+"/invites", json={"uses": uses, "agents": selected},
                                    headers={"x-wingsdesk-desktop": state.desktop_key})
        res.raise_for_status()
        url, secret = res.json()["invite"].split("#")
        self.guest = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=url, trust_env=False, event_hooks={"response": [self.traces.look]}))
        return secret

    async def test_the_first_invite_takes_the_workspaces_along(self):
        from wingsdesk.server import workspaces
        folder = self.home / "project"
        folder.mkdir()
        made = await workspaces.create("one", "shop", workspaces.pick(workspaces.directory(state.config), folder)["pick"])
        await self.join(await self.invite())
        row, = await workspaces.entries("one")
        self.assertEqual((row["id"], row["name"], row["link_id"], row["linked"]), (made["id"], "shop", made["link_id"], True))

    async def join(self, code, name="Sam"):
        res = await self.guest.post("join", json={"invite": code, "name": name})
        res.raise_for_status()
        self.guest.headers["Authorization"] = "Bearer " + res.json()["token"]
        return res.json()["member_id"]

    async def test_an_error_of_the_listener_is_shown_with_its_trace(self):
        await self.join(await self.invite())
        with patch.object(state.sharing, "info", side_effect=OSError(28, "No space left on device")):
            with self.assertRaisesRegex(AssertionError, r"(?s)500 from GET /sync.*MB free.*No space left on device"):
                await self.guest.get("sync")

    async def test_reading_needs_no_room_on_the_disk(self):
        """A full disk stops what is new. It must not stop members from reading what is there."""
        await self.join(await self.invite())
        host = state.sharing
        host.db.execute("PRAGMA query_only=ON")
        self.addCleanup(host.db.execute, "PRAGMA query_only=OFF")
        self.assertEqual((await self.guest.get("sync")).status_code, 200)

    async def test_clearing_a_long_channel_is_one_write(self):
        """One write per message held up the only thread of the server, and with it every page and member."""
        await self.join(await self.invite())
        host = state.sharing
        for i in range(1200):
            host.record(self.store.add("Maya", f"note {i}", channel="one", _bulk=True, **host.mark("one")))
        kept = self.store.add("Maya", "stays", channel="two")
        numbers = {r[0] for r in host.db.execute("SELECT id FROM feed WHERE removed IS NULL")}
        self.assertGreaterEqual(len(numbers), 1200)
        before = (await self.guest.get("sync")).json()
        writes = []
        host.db.set_trace_callback(lambda sql: writes.append(sql) if sql.startswith("COMMIT") else None)
        self.store.clear(channel="one")
        host.db.set_trace_callback(None)
        self.assertLessEqual(len(writes), 6)
        self.assertEqual(host.db.execute("SELECT count(*) FROM feed WHERE removed IS NULL").fetchone()[0], 0)
        self.assertFalse([m for m in host.messages.values() if m["channel"] == "one"])
        after = (await self.guest.get("sync", params={"since": max(numbers), "revision": before["revision"]})).json()
        self.assertEqual(set(after["removed"]), numbers)
        self.assertEqual(self.store.get_by_id(kept["id"])["text"], "stays")

    async def test_shared_find(self):
        self.store.add("Maya", "PRIVATE", channel="one")
        self.store.add("Maya", "PRIVATE", channel="two")
        who = await self.join(await self.invite())
        for i in range(3):
            (await self.guest.post("messages", json=dict(client_id=str(i), text=f"Board {i}"))).raise_for_status()
        async def search(**options):
            return await self.guest.post("find", json=options)
        self.assertTrue((await search(probe=True)).json()["available"])
        host = state.sharing
        for i in range(270):
            host.record(self.store.add("Maya", f"archive-{i}", channel="one", _bulk=True, **host.mark("one")))
        self.assertEqual((await search(text="archive-269")).json()["total"]["value"], 1)
        self.assertEqual((await search(text="PRIVATE")).json()["items"], [])
        self.assertEqual((await search(filters={"channel":["two"]})).status_code, 400)
        self.assertEqual((await search(text="[", regex=True)).status_code, 400)
        page = (await search(text="board", limit=1)).json()
        self.assertEqual(page["total"]["value"], 3)
        self.assertEqual(page["items"][0]["excerpt"], "Board 2")
        query = dict(text="board", limit=1, cursor=page["next_cursor"])
        self.assertEqual((await search(**query)).json()["items"][0]["excerpt"], "Board 1")
        await self.owner.post("one/revoke", json={"member_id":who})
        self.assertEqual((await search(**query)).status_code, 403)

    async def test_shared_discussion_replies(self):
        from wingsdesk.sharing.guest import Guest
        from wingsdesk.sharing.member_agents import MemberAgents
        from wingsdesk.server.router import Router

        self.agents = {"lead": dict(label="Lead", state="active", identity_id="lead", epoch=1)}
        secret = await self.invite(uses=2)
        host = state.sharing
        room = host.rooms["one"]
        trigger = AsyncMock()
        self.enterContext(patch.multiple(state, router=Router(["lead"], max_hops=3),
                                        session_engine=None, agents=Mock(trigger=trigger)))
        self.enterContext(patch.object(mcp_bridge, "mentions"))
        self.enterContext(patch.object(dispatch, "broadcast", new_callable=AsyncMock))

        async def until(check):
            async with asyncio.timeout(6):
                while not check():
                    await asyncio.sleep(.02)

        async def join(name):
            inst = dict(name="bot", identity_id=name, epoch=1, label="Bot", state="active")
            local = Guest(self.home/name, AsyncMock(), vault=Mock())
            self.addAsyncCleanup(local.close)
            calls = AsyncMock()
            local.local = MemberAgents(local, lambda: {"bot":inst}, calls)
            await local.open()
            key = (await local.join(str(self.guest.base_url)+"#"+secret, name, ["bot"]))["channel"]["key"]
            m = local.get(key)
            await until(lambda: local.local.rows(key)[0]["offer"])
            offer = local.local.rows(key)[0]["offer"]
            host.relay.ask("one", "owner", offer)
            await until(lambda: m.public()["requests"])
            await local.local.change(m, "decide", id=m.public()["requests"][0]["id"], allow=True)
            return local, m, calls, inst

        a, first, calls, inst = await join("East")
        b, second, other, inst2 = await join("West")

        def post(sender, text, **kw):
            msg = self.store.add(sender, text, channel="one", sharing=dict(shared_channel_id=room, member_id="owner", **kw))
            host.record(msg)
            return msg

        post("lead", "@East/bot no request", origin="agent")
        await until(lambda: any("no matching active request" in x["text"] for x in first.messages.values()))
        calls.assert_not_called()
        request = post("Maya", "@lead please check")
        host.discussions.start(request, "lead")
        post("lead", "`@East/bot` quoted", origin="agent")
        post("lead", "@East/bot review", origin="agent")
        await until(lambda: calls.await_count)
        self.assertIn("Request from Maya", calls.call_args.kwargs["prompt"])
        self.assertTrue(calls.call_args.kwargs["guest"])
        await a.local.tool(inst, first.key, 0, 20, "@Maya/lead answer")
        answer = next(m for m in host.messages.values() if m["text"] == "@Maya/lead answer")
        await dispatch._handle_new_message(answer)
        trigger.assert_awaited_once()
        self.assertTrue(trigger.call_args.kwargs["guest"])
        await dispatch._handle_new_message(answer)
        trigger.assert_awaited_once()
        follow = self.store.add("lead", "@East/bot continue discussion", channel="one", reply_to=request["id"],
                                sharing=dict(shared_channel_id=room, member_id="owner", origin="agent"))
        host.record(follow)
        host.record(follow)
        await until(lambda: calls.await_count == 2)
        post("lead", "@West/bot over limit", origin="agent")
        await until(lambda: any("stopped after 3" in x["text"] for x in second.messages.values()))
        other.assert_not_called()
        post("Maya", "@East/bot continue")
        await until(lambda: calls.await_count == 3)
        await a.local.tool(inst, first.key, 0, 20, "@West/bot second opinion")
        await until(lambda: other.await_count == 1)
        self.assertIn("Request from Maya", other.call_args.kwargs["prompt"])
        calls.assert_awaited()
        with host.db:
            host.db.execute("DELETE FROM relay_requests WHERE writer='owner'")
        await b.local.tool(inst2, second.key, 0, 20, "@East/bot after revocation")
        await until(lambda: any("access unavailable" in x["text"] for x in first.messages.values()))
        self.assertEqual(calls.await_count, 3)

    async def test_member_owned_agent(self):
        from wingsdesk.sharing.guest import Guest, SharedError
        from wingsdesk.sharing.member_agents import MemberAgents
        from wingsdesk.agents.wrapper import _selected_entry
        from wingsdesk.server.routes import shared
        from wingsdesk.sharing.live import clean, snapshot
        import time
        secret = await self.invite(uses=2)
        invite = str(self.guest.base_url)+"#"+secret
        calls = AsyncMock()
        inst = dict(name="bot",identity_id="own",epoch=1,label="Bot",state="active")
        local = Guest(self.home/"guest",AsyncMock(),vault=Mock())
        self.addAsyncCleanup(local.close)
        local.local = MemberAgents(local,lambda:{"bot":inst},calls)
        await local.open()
        key = (await local.join(invite,"Asha",["bot"]))["channel"]["key"]
        m = local.get(key)
        async def until(check):
            async with asyncio.timeout(5):
                while not check():
                    await asyncio.sleep(.02)
        await until(lambda: local.local.rows(key)[0]["offer"])
        host = state.sharing
        room = host.rooms["one"]
        offer = host.relay.access(room,"owner")[0]
        self.assertEqual(offer["tag"],"Asha/bot")
        # Fail before uploading anything to an older host or a disconnected one.
        await until(lambda: m.agent_images)
        for status, supported in (("live", False), ("offline", True)):
            with patch.object(m, "status", status), patch.object(m, "agent_images", supported), patch.object(m.link, "call") as request:
                with self.assertRaises(SharedError):
                    await local.local.tool(inst, key, 0, 20, "picture", image_path=str(self.home / "picture.png"))
                request.assert_not_called()
        self.assertFalse(host.relay.access(room,m.member_id))
        await self.join(secret,"Bob")
        self.assertEqual((await self.guest.post("/messages",json=dict(agent_id=offer["id"],client_id="x",text="fake"))).status_code,409)
        async def post(text):
            msg=self.store.add("Maya",text,channel="one",sharing=dict(shared_channel_id=room,member_id="owner"))
            host.record(msg)
            await until(lambda:any(a["text"]==text for a in m.messages.values()))
        await post("@all denied")
        calls.assert_not_called()
        host.relay.ask("one","owner",offer["id"])
        await until(lambda:m.public()["requests"])
        req=m.public()["requests"][0]
        await local.local.change(m,"decide",id=req["id"],allow=False)
        await post("@Asha/bot still denied")
        calls.assert_not_called()
        host.relay.ask("one","owner",offer["id"])
        await until(lambda:m.public()["requests"] and m.public()["requests"][0]["id"]!=req["id"])
        await local.local.change(m,"decide",id=m.public()["requests"][0]["id"],allow=True)
        await post("@Asha/bot hello")
        calls.assert_awaited_once()
        entry = calls.call_args.kwargs
        queue = local.data/"bot_queue.jsonl"
        self.assertTrue(_selected_entry(queue,entry))
        with patch.object(shared,"guest",local), patch.object(state,"_event_loop",asyncio.get_running_loop()), patch.object(
                mcp_bridge,"_authenticated_instance",return_value=inst):
            answer = await asyncio.to_thread(mcp_bridge._member_tool,None,key)
            self.assertTrue(json.loads(answer)[-1]["allowed"])
            self.assertIn("Sent to",await asyncio.to_thread(mcp_bridge._member_tool,None,key,text="@all agent reply @bot"))
        await until(lambda:any(a["kind"]=="agent" for a in m.messages.values()))
        calls.assert_awaited_once()
        self.assertEqual(list(m.messages.values())[-1]["owner"],"Asha")
        self.assertEqual(list(m.messages.values())[-1]["text"], "@all agent reply @Asha/bot")
        from wingsdesk.sharing.live import Live
        progress = Mock(states={}, rows={"bot":dict(channel=key,activity="waiting:approval",since=time.time())})
        feed = Live(local,lambda:host,progress)
        self.addAsyncCleanup(feed.close)
        feed.presence("window", "busy")
        feed.type("window",key,True)
        await until(lambda: m.member_id in host.relay.signals.get(room,{}))
        signal = host.relay.signals[room][m.member_id][1]
        self.assertTrue(signal["typing"])
        self.assertEqual(signal["agents"][0]["activity"],"waiting:approval")
        # Steady states are sent once, not every few seconds, and stay as long as that computer is there.
        pause = dict(activity="waiting:limited", since=time.time(), until=time.time()+600)
        progress.rows = {}
        progress.states = {"bot": pause, "private": dict(activity="working", since=time.time())}
        states = lambda: (feed.shown.get("one") or {}).get("states")
        await until(lambda: states() == {m.member_id: [dict(name="bot", **pause)]})
        self.assertNotIn("private", str(host.relay.signals[room][m.member_id]))
        feed.type("window", key, False)
        await until(lambda: not host.relay.signals[room][m.member_id][1]["typing"])
        sent = host.relay.signals[room][m.member_id][0]
        await asyncio.sleep(4)
        self.assertEqual(host.relay.signals[room][m.member_id][0], sent, "nothing new, nothing sent")
        self.assertEqual(states(), {m.member_id: [dict(name="bot", **pause)]})
        # The other way, with the agent of the host.
        host.policy.added = lambda _: {"1": dict(name="hosts")}
        progress.states = {"hosts": dict(activity="waiting:signin", since=5), "secret": dict(activity="working", since=5)}
        await until(lambda: feed.shown.get(key, {}).get("states") == {"owner": [dict(name="hosts", activity="waiting:signin", since=5)]})
        self.assertNotIn("secret", str(m.agent_states))
        progress.states = {}
        await until(lambda: feed.shown.get(key, {}).get("states") == {"owner": []})
        # Two computers whose clocks are two hours apart: the time that went by is right on both, and no agent is hidden.
        now = time.time()
        await m.link.call("POST", "/live", dict(typing=False, agents=[dict(name="bot", activity="thinking", since=now+7170)], quiet=[], now=now+7200))
        self.assertAlmostEqual(host.relay.signals[room][m.member_id][1]["agents"][0]["since"], now-30, delta=3)
        self.assertNotIn("ahead", str(host.info("one")))
        from wingsdesk.sharing import guest as guest_side
        with patch.object(guest_side, "time", Mock(wraps=time, time=lambda: time.time()-7200)):
            progress.states = {"hosts": dict(activity="waiting:billing", since=now-30)}
            await until(lambda: abs(((feed.shown.get(key, {}).get("states") or {}).get("owner") or [dict(since=0)])[0]["since"] - now + 7230) < 3)
        progress.states = {}
        await until(lambda: feed.shown.get(key, {}).get("states") == {"owner": []})
        # An agent that waits for hours stays in the line of a channel whose members write nothing.
        progress.rows = {"hosts": dict(channel="one", activity="waiting:question", since=5)}
        m.live_names = ["hosts"]
        await until(lambda: feed.shown[key]["agents"])
        for _ in range(24):
            await asyncio.sleep(.5)
            self.assertEqual([a["activity"] for a in feed.shown[key]["agents"]], ["waiting:question"])
        progress.rows = {}
        await until(lambda: not feed.shown[key]["agents"])
        feed.type("window", key, True)
        feed.type("window",key,False)
        await until(lambda: not host.relay.signals[room][m.member_id][1]["typing"])
        await until(lambda: m.presence.get("owner") == m.presence.get(m.member_id) == "busy")
        feed.presence("window", "away")
        await until(lambda: m.presence.get(m.member_id) == "away")
        feed.windows.clear()
        await until(lambda: m.presence.get(m.member_id) == "offline")
        await feed.close()
        await local.local.change(m,"remove",agent_id=offer["id"],member_id="owner")
        self.assertFalse(_selected_entry(queue,entry))
        await post("@all revoked")
        calls.assert_awaited_once()
        await local.post(key,"@bot own","myself")
        await until(lambda:calls.await_count==2)
        # Stopped for a while: offline, and nothing else changes. Started again as a new one: ask again.
        host.relay.ask("one","owner",offer["id"])
        await until(lambda:m.public()["requests"])
        await local.local.change(m,"decide",id=m.public()["requests"][0]["id"],allow=True)
        lines = lambda: sum(a["type"]=="system" for a in self.store.get_recent(200,channel="one"))
        seen = lambda: [(a["state"],a["online"]) for a in host.relay.access(room,"owner")]
        before = lines()
        inst["state"] = "pending"
        await local.local.publish(m)
        self.assertEqual(seen(),[("allowed",False)])
        inst["state"] = "active"
        await local.local.publish(m)
        self.assertEqual(seen(),[("allowed",True)])
        inst["identity_id"] = "started again"
        await local.local.publish(m)
        self.assertEqual(seen(),[("none",True)])
        self.assertFalse(local.local.db.execute("SELECT * FROM approved").fetchall())
        self.assertEqual(lines(),before)
        await local.local.change(m,"drop",agent="bot")
        self.assertFalse(host.relay.access(room,"owner"))
        with self.assertRaises(SharedError):
            await local.local.tool(inst,key,0,20)
        data = dict(typing=True,agents=clean([dict(name="bot",activity="waiting:secret",since=2,path="secret")]))
        person = dict(member_id="x",name="Asha",agents=["bot"])
        self.assertEqual(data["agents"],[dict(name="bot",activity="waiting",since=2)])
        self.assertFalse(snapshot([person],{"x":(time.monotonic()-8,data)},None)["typing"])

    async def test_the_host_takes_out_a_members_agent(self):
        from wingsdesk.sharing.guest import Guest, SharedError
        from wingsdesk.sharing.member_agents import MemberAgents
        secret = await self.invite(uses=1)
        invite = str(self.guest.base_url) + "#" + secret
        bots = {n: dict(name=n, identity_id=n, epoch=1, label=n.title(), state="active") for n in ("bot", "other")}
        local = Guest(self.home/"guest", AsyncMock(), vault=Mock())
        self.addAsyncCleanup(local.close)
        local.local = MemberAgents(local, lambda: bots, AsyncMock())
        await local.open()
        key = (await local.join(invite, "Asha", ["bot", "other"]))["channel"]["key"]
        m, host = local.get(key), state.sharing
        room = host.rooms["one"]
        async def until(check):
            async with asyncio.timeout(6):
                while not check():
                    await asyncio.sleep(.02)
        offered = lambda: {a["name"]: a for a in host.relay.access(room, "owner")}
        mine = lambda: {a["name"]: (a["added"], a.get("removed_by_host", False)) for a in m.public()["agents"]}
        await until(lambda: len(offered()) == 2)
        offer = offered()["bot"]["id"]
        host.relay.ask("one", "owner", offer)
        await until(lambda: m.public()["requests"])
        await local.local.change(m, "decide", id=m.public()["requests"][0]["id"], allow=True)
        window = {"x-wingsdesk-desktop": state.desktop_key}
        self.assertEqual((await self.owner.post("one/member-agents/drop", json=dict(agent_id=offer))).status_code, 403, "only the owner's window")
        (await self.owner.post("one/member-agents/drop", json=dict(agent_id=offer), headers=window)).raise_for_status()
        self.assertEqual((await self.owner.post("one/member-agents/drop", json=dict(agent_id=offer), headers=window)).status_code, 404)
        self.assertEqual(list(offered()), ["other"])
        await until(lambda: mine() == dict(bot=(False, True), other=(True, False)))
        with self.assertRaises(SharedError):
            await local.local.tool(bots["bot"], key, 0, 20)
        # Its owner can't bring it back: not by adding it again, under another name, or with a restart.
        await local.local.change(m, "drop", agent="bot")
        await local.local.change(m, "add", agent="bot")
        self.assertEqual(list(offered()), ["other"])
        bots["bot"]["epoch"] = 2
        await local.local.publish(m, True)
        self.assertEqual(list(offered()), ["other"])
        listed = (await self.owner.get("http://localhost/api/sharing")).json()["channels"]
        gone = next(c for c in listed if c["channel"] == "one")["removed_agents"]
        self.assertEqual([(g["owner"], g["name"], g["member_id"]) for g in gone], [("Asha", "bot", m.member_id)])
        back = dict(member_id=m.member_id, name="bot")
        self.assertEqual((await self.owner.post("two/member-agents/add", json=back, headers=window)).status_code, 404)
        (await self.owner.post("one/member-agents/add", json=back, headers=window)).raise_for_status()
        await until(lambda: len(offered()) == 2)
        await until(lambda: mine()["bot"] == (True, False))
        self.assertEqual(offered()["bot"]["state"], "none", "back in the channel, but its owner has to allow each person again")
        # Not offered any more: the host can let it in, and nothing comes.
        (await self.owner.post("one/member-agents/drop", json=dict(agent_id=offered()["bot"]["id"]), headers=window)).raise_for_status()
        await local.local.change(m, "drop", agent="bot")
        (await self.owner.post("one/member-agents/add", json=back, headers=window)).raise_for_status()
        await local.local.publish(m, True)
        self.assertEqual(list(offered()), ["other"])
        (await self.owner.post("one/revoke", json=dict(member_id=m.member_id))).raise_for_status()
        self.assertFalse(host.relay.removed(room))

    async def test_a_members_restarted_agent_keeps_permissions_only_in_the_same_project(self):
        from wingsdesk.sharing.guest import Guest
        from wingsdesk.sharing.member_agents import MemberAgents
        secret = await self.invite(uses=1)
        bots = {"bot": dict(name="bot", identity_id="1", epoch=1, label="Bot", state="active", home="a" * 64)}
        local = Guest(self.home/"guest", AsyncMock(), vault=Mock())
        self.addAsyncCleanup(local.close)
        local.local = MemberAgents(local, lambda: dict(bots), AsyncMock())
        await local.open()
        key = (await local.join(str(self.guest.base_url) + "#" + secret, "Asha", ["bot"]))["channel"]["key"]
        m, host = local.get(key), state.sharing
        room = host.rooms["one"]
        async def until(check):
            async with asyncio.timeout(6):
                while not check():
                    await asyncio.sleep(.02)
        async def allow():
            host.relay.ask("one", "owner", host.relay.access(room, "owner")[0]["id"])
            await until(lambda: m.public()["requests"])
            await local.local.change(m, "decide", id=m.public()["requests"][0]["id"], allow=True)
            await until(lambda: m.public()["access"])
        async def again(number, home):
            gone = bots.pop("bot")
            await local.local.publish(m, True)
            bots["bot"] = dict(gone, identity_id=str(number), home=home)
            await local.local.publish(m, True)
            return host.relay.access(room, "owner")[0]["state"], len(local.local.db.execute("SELECT * FROM approved").fetchall())
        await until(lambda: host.relay.access(room, "owner"))
        host.relay.ask("one", "owner", host.relay.access(room, "owner")[0]["id"])
        await until(lambda: m.public()["requests"])
        await local.local.change(m, "decide", id=m.public()["requests"][0]["id"], allow=False)
        await until(lambda: not m.public()["requests"])
        await allow()
        one = m.public()["access"][0]
        await local.local.change(m, "remove", member_id=one["member_id"], agent_id=one["agent_id"])
        await until(lambda: not m.public()["access"])
        lines = [x["text"] for x in self.store.get_recent(50, channel="one") if "use" in x["text"]]
        self.assertEqual(lines, [f"Asha allowed {host.owner} to use Asha/bot.", f"Asha no longer allows {host.owner} to use Asha/bot."])
        await allow()
        self.assertEqual(await again(2, "a" * 64), ("allowed", 1))
        self.assertEqual(await again(3, "a" * 64), ("allowed", 1))
        self.assertEqual(await again(4, "b" * 64), ("none", 0))
        await allow()
        self.assertEqual(await again(5, ""), ("none", 0))

    async def test_every_way_a_members_agent_leaves_ends_its_activity(self):
        from wingsdesk.server import broadcast, channel_agents
        from wingsdesk.server.channel_activity import Activity
        from wingsdesk.server.routes import shared
        from wingsdesk.sharing.guest import Guest
        from wingsdesk.sharing.member_agents import MemberAgents
        bots = {"bot": dict(name="bot", identity_id="1", epoch=1, label="Bot", state="active", home="a" * 64)}
        activity, woken = Activity(AsyncMock()), AsyncMock()
        local = Guest(self.home/"guest", shared._send, vault=Mock())
        self.addAsyncCleanup(local.close)
        local.local = MemberAgents(local, lambda: dict(bots), woken)
        self.enterContext(patch.object(shared, "guest", local))
        self.enterContext(patch.object(shared, "_broadcast", AsyncMock()))
        self.enterContext(patch.object(broadcast, "_progress", activity))
        await local.open()
        secret = await self.invite(uses=1)
        key = (await local.join(str(self.guest.base_url) + "#" + secret, "Asha", ["bot"]))["channel"]["key"]
        m, host = local.get(key), state.sharing
        room = host.rooms["one"]
        async def until(check):
            async with asyncio.timeout(6):
                while not check():
                    await asyncio.sleep(.02)
        def work():
            self.assertTrue(channel_agents.allowed(key, "bot"))
            activity.queued("bot", key)
            activity.queued("bot", "elsewhere")
        def away():
            activity.heartbeat("bot", True)
            return activity.rows["bot"]["channel"] == "elsewhere" and "also" not in activity.rows["bot"]
        self.enterContext(patch.object(channel_agents, "_list", lambda channel: None))
        await until(lambda: host.relay.access(room, "owner"))
        work()
        await local.local.change(m, "drop", "bot")                  # its own person takes it out
        self.assertTrue(away())
        await m.link.call("POST", "/messages", dict(text="@all @Asha/bot hello", client_id="c" * 32))
        await until(lambda: any("hello" in x["text"] for x in m.messages.values()))
        woken.assert_not_awaited()
        await local.local.change(m, "add", "bot")                   # and back
        work()
        await m.link.call("POST", "/messages", dict(text="@Asha/bot again", client_id="d" * 32))
        await until(lambda: woken.await_count)
        host.relay.bar("one", host.relay.access(room, "owner")[0]["id"])   # the host takes it out
        await until(away)
        host.relay.unbar("one", m.member_id, "bot")
        await until(lambda: channel_agents.allowed(key, "bot"))
        work()
        await local.leave(key)                                      # the person leaves
        self.assertTrue(away())
        activity.timer.cancel()

    async def test_guests_see_running_agents_but_get_no_access(self):
        self.agents = {"claude": {"label": "Claude", "state": "active"}, "bot": {"label": "Bot", "state": "pending"}}
        await self.join(await self.invite())
        reply = (await self.guest.get("sync")).json()
        self.assertEqual([m["agents"] for m in reply["members"]], [["Claude"], []])
        self.assertFalse(reply["allow_agents"])
        self.agents = {}
        self.assertEqual((await self.guest.get("sync")).json()["members"][0]["agents"], [])

    async def access_setup(self):
        self.enterContext(patch.object(state, "desktop_key", "owner-window"))
        self.agents = {name: dict(label=name.title(), state="active", identity_id=name, epoch=1)
                       for name in ("claude", "codex")}
        self.member = await self.join(await self.invite(uses=2))
        self.agent = (await self.guest.get("sync")).json()["agent_access"][0]["id"]
        self.path = "agents/" + self.agent + "/request"
        self.assertEqual((await self.guest.post(self.path)).json(), {"state": "waiting"})
        self.assertEqual((await self.guest.post(self.path)).json(), {"state": "waiting"})
        pending = (await self.owner.get("one")).json()["requests"]
        self.assertEqual(len(pending), 1)
        self.decision = dict(id=pending[0]["id"], allow=True)
        self.assertEqual((await self.owner.post("one/agents/decide", json=self.decision)).status_code, 403)
        self.owner.headers["x-wingsdesk-desktop"] = "owner-window"

    async def test_decision_scope(self):
        await self.access_setup()
        self.assertEqual((await self.owner.post("two/agents/decide", json=self.decision)).status_code, 409)
        self.assertEqual((await self.guest.post("agents/decide", json=self.decision)).status_code, 404)
        self.decision["allow"] = False
        (await self.owner.post("one/agents/decide", json=self.decision)).raise_for_status()
        self.assertEqual((await self.owner.post("one/agents/decide", json=self.decision)).status_code, 409)
        info = (await self.guest.get("sync")).json()
        self.assertNotIn("requests", info)
        self.assertNotIn("access", info)
        self.assertEqual(info["agent_access"][0]["state"], "declined")
        self.assertEqual((await self.guest.post(self.path)).status_code, 429)
        with patch("wingsdesk.sharing.agent_policy.time.time", return_value=9999999999):
            self.assertEqual((await self.guest.post(self.path)).json()["state"], "waiting")
        self.assertEqual((await self.owner.post("one/agents/decide", json=self.decision)).status_code, 409)

    async def test_host_and_mcp_qualified_agent(self):
        from wingsdesk.server.routes import ask
        from wingsdesk.server.router import Router
        await self.access_setup()
        trigger = AsyncMock()
        router = Router(["claude", "codex"], default_mention="all")
        state.registry.get_all_names = lambda: list(self.agents)
        state.registry.get_active_names = lambda: list(self.agents)
        state.registry.get_instance = lambda name: self.agents.get(name)
        state.registry.resolve_to_instances = lambda name: [name]
        state.registry.is_agent_family = lambda name: False
        self.enterContext(patch.multiple(state, router=router, session_engine=None, agents=Mock(trigger=trigger)))
        self.enterContext(patch.object(dispatch, "broadcast", new_callable=AsyncMock))
        self.enterContext(patch.object(mcp_bridge, "is_online", return_value=True))
        self.enterContext(patch.object(mcp_bridge, "mentions"))
        self.assertIsNone(ask.mark({"channel": "one"}, "Maya", "@maya/claude hi"))
        self.assertEqual(ask.mark({"channel": "one"}, "Maya", "@sam/claude hi"), {"asked": []})
        with patch.multiple(mcp_bridge, store=self.store, registry=None, router=router,
                            room_settings=self.settings):
            for text in ("@sam/codex hello", "@MAYA/codex hello", "@codex hello", "`@codex`", "@missing hello"):
                trigger.reset_mock()
                result = mcp_bridge.chat_send("claude", text, channel="one")
                self.assertIn("Sent", result)
                msg = self.store.get_recent(1)[0]
                expected = "@Maya/codex hello" if text == "@codex hello" else text
                self.assertEqual(msg["text"], expected)
                await dispatch._handle_new_message(msg)
                if expected.lower().startswith("@maya/codex"):
                    trigger.assert_awaited_once()
                    self.assertEqual(trigger.await_args.args, ("codex",))
                else:
                    trigger.assert_not_awaited()

    async def test_permission_dispatch(self):
        await self.access_setup()
        trigger = AsyncMock()
        router = Mock(is_paused=lambda channel: False)
        self.enterContext(patch.multiple(state, router=router, agents=Mock(trigger=trigger)))
        self.enterContext(patch.object(mcp_bridge, "mentions"))
        self.enterContext(patch.object(dispatch, "broadcast", new_callable=AsyncMock))

        async def send(text):
            body = dict(text=text, client_id=str(self.store.next_id()))
            (await self.guest.post("messages", json=body)).raise_for_status()
            return self.store.get_recent(1)[0]

        earlier = await send("@all")
        (await self.owner.post("one/agents/decide", json=self.decision)).raise_for_status()
        await dispatch._handle_new_message(earlier)
        for text in ["@sam/claude", "@maya/codex", "@maya/all", "@other/claude", "no tags", "@codex", "a@claude", "@claude-other", "/continue"]:
            await dispatch._handle_new_message(await send(text))
        trigger.assert_not_awaited()
        for text in ["@all", "@claude @claude", "@MaYa/CLAUDE", "@maya/claude @claude"]:
            msg = await send(text)
            self.assertEqual(msg["text"], text)
            await dispatch._handle_new_message(msg)
            await dispatch._handle_new_message(msg)
            trigger.assert_awaited_once()
            self.assertEqual(trigger.await_args.args, ("claude",))
            self.assertIn("guest Sam", trigger.await_args.kwargs["prompt"])
            trigger.reset_mock()
        router.get_targets.assert_not_called()
        queued = await send("@all")
        (await self.owner.post("one/agents/remove", json=dict(member_id=self.member, agent_id=self.agent))).raise_for_status()
        await dispatch._handle_new_message(queued)
        trigger.assert_not_awaited()

    async def test_access_restart_and_removal(self):
        await self.access_setup()
        (await self.owner.post("one/agents/decide", json=self.decision)).raise_for_status()
        await sharing.shutdown()
        await sharing.startup()
        self.assertEqual((await self.guest.get("sync")).json()["agent_access"][0]["state"], "allowed")
        first = self.guest
        await self.join(await self.invite(), "Other")
        self.assertEqual((await self.guest.get("sync")).json()["agent_access"][0]["state"], "none")
        self.agents["claude"]["identity_id"] = "new-registration"
        self.assertEqual((await first.get("sync")).json()["agent_access"][0]["state"], "none")
        self.assertEqual((await first.post(self.path)).status_code, 404)
        (await first.post("leave")).raise_for_status()
        self.assertFalse(state.sharing.policy.rows(self.member))
        self.assertEqual((await first.post(self.path)).status_code, 403)

    async def test_guest_handoffs_and_reads(self):
        from wingsdesk.server.router import Router
        await self.access_setup()
        (await self.owner.post("one/agents/decide", json=self.decision)).raise_for_status()
        trigger = AsyncMock()
        self.enterContext(patch.multiple(state, router=Router(["claude", "codex"]), session_engine=None,
                                        agents=Mock(trigger=trigger)))
        state.registry.get_all_names = lambda: list(self.agents)
        state.registry.resolve_to_instances = lambda n: [n]
        state.registry.get_instance = lambda n: self.agents[n]
        self.enterContext(patch.object(mcp_bridge, "mentions"))
        self.enterContext(patch.object(mcp_bridge, "is_online", return_value=True))
        self.enterContext(patch.object(dispatch, "broadcast", new_callable=AsyncMock))
        (await self.guest.post("messages", json=dict(text="@claude ask @codex", client_id="1"))).raise_for_status()
        guest = self.store.get_recent(1)[0]

        def read(name):
            return json.loads(mcp_bridge._serialize_messages([guest], name))[0]

        self.assertTrue((await asyncio.to_thread(read, "claude"))["guest_allowed"])
        self.assertIn("Information only", read("codex")["instruction"])
        self.assertFalse(read("")["guest_allowed"])
        await dispatch._handle_new_message(guest)
        trigger.assert_awaited_once()
        trigger.reset_mock()
        shared = dict(member_id="owner", shared_channel_id=state.sharing.rooms["one"])
        async def relay(text, sender="claude"):
            msg = self.store.add(sender, text, channel="one", sharing=dict(shared, origin="agent"))
            await dispatch._handle_new_message(msg)

        await relay("@codex")
        await relay("@all")
        await relay("/continue")
        trigger.assert_not_awaited()
        second = (await self.guest.get("sync")).json()["agent_access"][1]
        (await self.guest.post("agents/"+second["id"]+"/request")).raise_for_status()
        request = (await self.owner.get("one")).json()["requests"][0]
        (await self.owner.post("one/agents/decide", json=dict(id=request["id"], allow=True))).raise_for_status()
        await relay("@other/codex")
        trigger.assert_not_awaited()
        await relay("@maya/codex")
        trigger.assert_awaited_once()
        self.assertEqual(state.sharing.policy.context("one", "codex"), self.member)
        self.assertIsNone(state.sharing.policy.context("two", "codex"))
        trigger.reset_mock()
        (await self.guest.post("leave")).raise_for_status()
        self.assertFalse(read("claude")["guest_allowed"])
        await relay("@claude", "codex")
        trigger.assert_not_awaited()
        owner = self.store.add("Maya", "@maya/claude", channel="one", sharing=shared)
        await dispatch._handle_new_message(owner)
        self.assertIsNone(state.sharing.policy.context("one", "claude"))
        self.assertEqual(state.sharing.policy.context("one", "codex"), self.member)

    async def test_agent_working_for_a_guest_cannot_wake_others_elsewhere(self):
        from wingsdesk.server.agents import AgentTrigger
        from wingsdesk.server.router import Router
        await self.access_setup()
        (await self.owner.post("one/agents/decide", json=self.decision)).raise_for_status()
        policy = state.sharing.policy
        registry = state.registry
        registry.get_all_names = lambda: list(self.agents)
        registry.resolve_to_instances = lambda n: [n]
        registry.get_instance = lambda n: self.agents[n]
        registry.is_registered = lambda n: n in self.agents
        registry.is_agent_family = lambda n: False
        registry.is_pending = lambda n: False
        registry.get_bases = lambda: []
        agents = AgentTrigger(registry, data_dir=str(self.home / "queues"))
        agents.on_normal_work = policy.normal_work
        router = Router(["claude", "codex"])
        self.enterContext(patch.multiple(state, router=router, session_engine=None, agents=agents))
        self.enterContext(patch.object(mcp_bridge, "mentions"))
        self.enterContext(patch.object(mcp_bridge, "is_online", return_value=True))
        self.enterContext(patch.object(dispatch, "broadcast", new_callable=AsyncMock))

        def woken(name):
            path = self.home / "queues" / (name + "_queue.jsonl")
            return len(path.read_text().splitlines()) if path.exists() else 0

        async def say(sender, text, channel="general", **more):
            await dispatch._handle_new_message(self.store.add(sender, text, channel=channel, **more))

        (await self.guest.post("messages", json=dict(text="@claude hi", client_id="1"))).raise_for_status()
        await dispatch._handle_new_message(self.store.get_recent(1)[0])
        self.assertEqual(woken("claude"), 1)
        for kind in ("chat", "summary"):
            for channel in ("general", "two"):
                await say("claude", "@codex do this", channel, msg_type=kind)
        self.assertEqual(woken("codex"), 0)
        self.assertIn("working for a guest", self.store.get_recent(1)[0]["text"])
        # A job is private too, whichever channel it belongs to.
        jobs = Mock(add_message=lambda *a, **k: {"id": 1}, get=lambda i: {"channel": "one"})
        with patch.multiple(mcp_bridge, jobs=jobs, router=router, agents=agents, registry=registry):
            reply = await asyncio.to_thread(mcp_bridge.chat_send, "claude", "@codex do this", job_id=1)
        self.assertIn("no other agent was asked", reply)
        self.assertEqual(woken("codex"), 0)
        # Reminders keep the limit; so does a restart of WingsDesk.
        agents.trigger_sync("claude", channel="one", prompt="reminder", guest=True)
        self.assertTrue(policy.guest_elsewhere("claude", "general"))
        await sharing.shutdown()
        await sharing.startup()
        policy = state.sharing.policy
        agents.on_normal_work = policy.normal_work
        self.assertTrue(policy.guest_elsewhere("claude", "general"))
        # The owner's next message, in any channel, makes it normal work again.
        await say("Maya", "@claude continue")
        await say("claude", "@codex do this")
        self.assertEqual(woken("codex"), 1)

    async def test_a_guest_reads_older_messages_only_through_sync_and_only_while_a_member(self):
        """The page of a member asks its own app for a page of messages; that app has only /sync of the host for it."""
        self.store.add("Maya", "PRIVATE", channel="one")
        member = await self.join(await self.invite())
        host = state.sharing
        for i in range(5):
            host.record(self.store.add("Maya", f"note {i}", channel="one", _bulk=True, **host.mark("one")))
        for path in ("messages/window", "messages/pinned", "api/messages", "api/messages/window", "api/messages/pinned"):
            answer = await self.guest.get("/" + path, params={"channel": "one", "after": -1})
            self.assertIn(answer.status_code, (401, 403, 404, 405), path)
            self.assertNotIn("PRIVATE", answer.text)
        page = await self.guest.get("sync", params={"since": 0})
        self.assertIn("note 4", page.text)
        self.assertNotIn("PRIVATE", page.text)
        (await self.owner.post("one/revoke", json=dict(member_id=member))).raise_for_status()
        gone = await self.guest.get("sync", params={"since": 0})
        self.assertIn(gone.status_code, (401, 403))
        self.assertNotIn("note", gone.text)

    async def test_removed_person_cannot_rejoin_with_an_open_invite(self):
        code = await self.invite(uses=3)
        member = await self.join(code)
        other = await self.join(code, "Other")
        (await self.guest.post("leave")).raise_for_status()
        self.assertEqual(len((await self.owner.get("one/invites")).json()["invites"]), 1)
        (await self.owner.post("one/revoke", json=dict(member_id=member))).raise_for_status()
        self.assertEqual((await self.owner.get("one/invites")).json()["invites"], [])
        again = await self.guest.post("join", json={"invite": code, "name": "Sam"})
        self.assertGreaterEqual(again.status_code, 400)

    async def test_registry_restart(self):
        from wingsdesk.server.registry import RuntimeRegistry
        registry = RuntimeRegistry(str(self.home))
        registry.seed({"claude": {}})
        inst = registry.register("claude")
        self.agents = registry.get_all()
        await self.join(await self.invite())
        agent = (await self.guest.get("sync")).json()["agent_access"][0]
        (await self.guest.post("agents/"+agent["id"]+"/request")).raise_for_status()
        request = (await self.owner.get("one")).json()["requests"][0]
        self.enterContext(patch.object(state, "desktop_key", "key"))
        self.owner.headers["x-wingsdesk-desktop"] = "key"
        (await self.owner.post("one/agents/decide", json=dict(id=request["id"], allow=True))).raise_for_status()
        await sharing.shutdown()
        registry = RuntimeRegistry(str(self.home))
        registry.seed({"claude": {}})
        self.agents = registry.get_all()
        await sharing.startup()
        self.assertEqual((await self.guest.get("sync")).json()["agent_access"], [])
        registry.resolve_token(inst["token"])
        self.agents = registry.get_all()
        self.assertEqual((await self.guest.get("sync")).json()["agent_access"][0]["state"], "allowed")

    async def test_a_restarted_agent_keeps_permissions_only_in_the_same_project(self):
        from wingsdesk.server.registry import RuntimeRegistry
        state.registry = registry = RuntimeRegistry(str(self.home))
        registry.seed({"claude": {}})
        one, two = "1" * 64, "2" * 64
        def start(home):
            inst = registry.register("claude", home=home)
            self.agents = registry.get_all()
            return inst["name"]
        def stop(name):
            registry.deregister(name)
            registry._reserved.clear()
            self.agents = registry.get_all()
        self.enterContext(patch.object(state, "desktop_key", "key"))
        self.owner.headers["x-wingsdesk-desktop"] = "key"
        name = start(one)
        await self.join(await self.invite())
        seen = lambda: self.guest.get("sync")
        async def mine():
            return [(a["name"], a["state"]) for a in (await seen()).json()["agent_access"]]
        async def allow():
            key = (await seen()).json()["agent_access"][0]["id"]
            (await self.guest.post("agents/" + key + "/request")).raise_for_status()
            row = (await self.owner.get("one")).json()["requests"][0]
            (await self.owner.post("one/agents/decide", json=dict(id=row["id"], allow=True))).raise_for_status()
        await allow()
        policy, room = state.sharing.policy, state.sharing.rooms["one"]
        self.assertNotIn(one, (await seen()).text, "a teammate never sees where the agent works")
        # Twice: what was carried over once is carried over again.
        for _ in range(2):
            stop(name)
            self.assertEqual(await mine(), [])
            name = start(one)
            self.assertEqual(await mine(), [(name, "allowed")])
            self.assertEqual({a for _, _, a in policy.permissions}, {policy.key_for(name)})
        # A message that wakes it is the first thing after the restart: nobody has read the channel yet.
        stop(name)
        name = start(one)
        member = dict(state.sharing.one("SELECT m.*,r.channel FROM members m JOIN rooms r ON r.id=m.room WHERE room=?", room))
        policy.capture(member, dict(uid="w", text="@claude hello"))
        self.assertTrue(policy.pending["w"])
        # The same name in another folder, and an older start program that tells no folder.
        for home in (two, ""):
            stop(name)
            name = start(home)
            self.assertEqual(await mine(), [(name, "none")])
            self.assertFalse(policy.permits_handoff("one", member["id"], name, name))
            self.assertEqual((await self.owner.get("one")).json()["access"], [], "its owner sees no permission that is over")
        # Back in the first folder: the permission has ended, one row per person after asking again. It holds after a restart of WingsDesk.
        stop(name)
        name = start(one)
        self.assertEqual(await mine(), [(name, "none")])
        await allow()
        self.assertEqual(len((await self.owner.get("one")).json()["access"]), 1)
        stop(name)
        await sharing.shutdown()
        await sharing.startup()
        policy = state.sharing.policy
        name = start(one)
        self.assertEqual(await mine(), [(name, "allowed")])
        # Taken back while it is stopped.
        stop(name)
        row = (await self.owner.get("one")).json()["access"][0]
        self.assertEqual(row["agent_name"], "claude")
        (await self.owner.post("one/agents/remove", json=dict(member_id=row["member_id"], agent_id=row["agent_id"]))).raise_for_status()
        lines = [x["text"] for x in self.store.get_recent(50, channel="one") if "use" in x["text"]]
        self.assertEqual(lines, [f"{state.sharing.owner} allowed {member['name']} to use {state.sharing.owner}/claude."] * 2 + [
                                 f"{state.sharing.owner} no longer allows {member['name']} to use {state.sharing.owner}/claude."])
        name = start(one)
        self.assertEqual(await mine(), [(name, "none")])
        # The agent taken out of the channel while it is stopped, then added again.
        await allow()
        stop(name)
        (await self.owner.post("one/agents/drop", json={"agent": "claude"})).raise_for_status()
        name = start(one)
        (await self.owner.post("one/agents/add", json={"agent": name})).raise_for_status()
        self.assertEqual(await mine(), [(name, "none")])

    async def test_member_decision_boundaries(self):
        await self.access_setup()
        owner_path = "one/agents/decide"
        for change in ({"allow": 1}, {"allow": "yes"}, {"agent_id": "another"},
                       {"member_id": "other"}, {"allow": None}):
            response = await self.owner.post(owner_path, json={**self.decision, **change})
            self.assertEqual(response.status_code, 422)
        for field in ("member_id", "sender", "origin", "shared_channel_id", "agent_access", "prompt"):
            response = await self.guest.post("messages", json={"client_id": "1", "text": "@all", field: "owner"})
            self.assertEqual(response.status_code, 422)
        for text in (" ", "x" * (MESSAGE_CHARS + 1), "🙂" * (MESSAGE_CHARS + 1)):
            response = await self.guest.post("messages", json={"client_id": "1", "text": text})
            self.assertEqual(response.status_code, 422)
        self.assertTrue(all(m["type"] == "system" for m in self.store.get_recent()))
        self.assertEqual((await self.guest.get("sync")).json()["agent_access"][0]["state"], "waiting")
        # The longest message, as a private channel takes it, also in the widest characters
        for n, text in enumerate(("x" * MESSAGE_CHARS, "🙂" * MESSAGE_CHARS)):
            response = await self.guest.post("messages", json={"client_id": f"long-{n}", "text": text})
            self.assertEqual(response.status_code, 200, response.text[:80])
            self.assertEqual(self.store.get_recent()[-1]["text"], text)

    async def test_accept_deny_once_and_leave_during_decision(self):
        await self.access_setup()
        async def decide(allow):
            return await self.owner.post("one/agents/decide", json=dict(self.decision, allow=allow))
        results = await asyncio.gather(decide(True), decide(False))
        self.assertEqual(sorted(r.status_code for r in results), [200, 409])
        self.assertEqual((await self.owner.get("one")).json()["requests"], [])
        agent = (await self.guest.get("sync")).json()["agent_access"][1]
        (await self.guest.post("agents/"+agent["id"]+"/request")).raise_for_status()
        self.decision["id"] = (await self.owner.get("one")).json()["requests"][0]["id"]
        left, result = await asyncio.gather(self.guest.post("leave"), decide(True))
        self.assertEqual(left.status_code, 200)
        self.assertIn(result.status_code, (200, 409))
        self.assertFalse(state.sharing.policy.rows(self.member))
        self.assertEqual((await decide(True)).status_code, 409)
        self.assertEqual((await self.owner.get("one")).json()["access"], [])

    async def test_member_limits_and_concurrent_requests(self):
        self.agents = {"claude": dict(label="Claude", state="active", identity_id="c", epoch=1)}
        code = await self.invite(uses=6)
        people = []
        for i in range(6):
            person = await self.join(code, "Member"+str(i))
            people.append((person, self.guest.headers["authorization"]))
        agent = (await self.guest.get("sync")).json()["agent_access"][0]
        path = "agents/"+agent["id"]+"/request"
        async def ask(token):
            return await self.guest.post(path, headers={"Authorization": token})
        batch = await asyncio.gather(*(ask(t) for _, t in people for _ in range(2)))
        self.assertTrue(all(r.json() == {"state": "waiting"} for r in batch))
        requests = (await self.owner.get("one")).json()["requests"]
        self.assertEqual(len(requests), len(people))
        self.assertEqual({r["member_id"] for r in requests}, {p for p, _ in people})
        for _ in range(18):
            self.assertEqual((await ask(people[0][1])).status_code, 200)
        self.assertEqual((await ask(people[0][1])).status_code, 429)
        self.assertEqual((await ask(people[1][1])).status_code, 200)
        self.enterContext(patch.object(state, "desktop_key", "owner"))
        self.owner.headers["x-wingsdesk-desktop"] = "owner"
        for item in requests:
            (await self.owner.post("one/agents/decide", json=dict(
                id=item["id"], allow=item["member_id"] == people[1][0]))).raise_for_status()
        for i, (_, token) in enumerate(people):
            reply = (await self.guest.get("sync", headers={"Authorization": token})).json()
            self.assertEqual(reply["agent_access"][0]["state"], "allowed" if i == 1 else "declined")
            self.assertNotIn("requests", reply)
            self.assertNotIn("access", reply)

    async def test_channel_selection_and_events(self):
        self.agents = {n: dict(label=n.title(), state="active", identity_id=n, epoch=1)
                       for n in ("claude", "codex")}
        self.assertEqual((await self.owner.post("one/invites", json={"agents": ["codex"]})).status_code, 403)
        await self.join(await self.invite(selected=[]))
        guest = (await self.guest.get("sync")).json()
        self.assertEqual(guest["members"][0]["agents"], [])
        self.assertEqual(guest["agent_access"], [])
        self.assertNotIn("agents", guest)
        self.assertNotIn("codex", str(guest))
        self.assertEqual((await self.owner.post("one/agents/add", json={"agent":"codex"})).status_code, 403)
        self.owner.headers["x-wingsdesk-desktop"] = state.desktop_key
        for op in ("add", "add"):
            (await self.owner.post("one/agents/"+op, json={"agent":"codex"})).raise_for_status()
        (await self.owner.post("one/invites", json={"agents": ["claude"]})).raise_for_status()
        info = (await self.owner.get("http://localhost/api/sharing")).json()["channels"][0]
        self.assertEqual({a["name"]:a["added"] for a in info["agents"]}, {"claude":False, "codex":True})
        guest = (await self.guest.get("sync")).json()
        self.assertEqual(guest["members"][0]["agents"], ["Codex"])
        self.assertEqual([a["name"] for a in guest["agent_access"]], ["codex"])
        self.assertNotIn("claude", str(guest))
        self.assertEqual([e["text"] for e in guest["messages"]],
                         ["Sam joined #one.", "Maya added Maya/codex to #one."])
        self.assertTrue(all(e["kind"] == "system" for e in guest["messages"]))
        (await self.guest.post("leave")).raise_for_status()
        self.assertEqual(self.store.get_recent(1)[0]["text"], "Sam left #one.")

    async def test_drop_cancels_access_and_enqueued_work(self):
        from wingsdesk.agents.wrapper import _selected_entry
        from wingsdesk.server.agents import AgentTrigger
        await self.access_setup()
        (await self.owner.post("one/agents/decide", json=self.decision)).raise_for_status()
        host = state.sharing
        room = host.rooms["one"]
        trigger = AgentTrigger(state.registry, str(self.home))
        trigger.selection_version = lambda name, channel: host.selection.versions.get((room, name), False)
        await trigger.trigger("claude", channel="one", guest=True)
        path = self.home / "claude_queue.jsonl"
        entry = json.loads(path.read_text())
        self.assertTrue(_selected_entry(path, entry))
        (await self.guest.post("messages", json=dict(text="@all", client_id="first"))).raise_for_status()
        msg = self.store.get_recent(1)[0]
        self.assertEqual((await self.owner.get("one")).json()["access"][0]["agent_name"], "claude")
        (await self.owner.post("one/agents/drop", json={"agent":"claude"})).raise_for_status()
        self.assertFalse(_selected_entry(path, entry))
        self.assertEqual((await self.guest.post(self.path)).status_code, 404)
        self.assertFalse((await self.owner.get("one")).json()["access"])
        self.assertIn("removed Maya/claude", self.store.get_recent(1)[0]["text"])
        with patch.multiple(mcp_bridge, store=self.store, registry=None, room_settings=self.settings):
            self.assertIn("not in", mcp_bridge.chat_send("claude", "late", channel="one"))
        (await self.owner.post("one/agents/add", json={"agent":"claude"})).raise_for_status()
        self.assertEqual(list(host.policy.consume(msg)), [])
        self.assertFalse(_selected_entry(path, entry))
        self.assertEqual((await self.guest.post(self.path)).json(), {"state":"waiting"})
        (await self.owner.post("one/agents/drop", json={"agent":"claude"})).raise_for_status()
        self.assertFalse((await self.owner.get("one")).json()["requests"])

    async def test_owner_routing_only_selected(self):
        from wingsdesk.server.router import Router
        await self.access_setup()
        (await self.owner.post("one/agents/drop", json={"agent":"claude"})).raise_for_status()
        trigger = AsyncMock()
        state.registry.get_all_names = lambda: list(self.agents)
        state.registry.get_instance = lambda n: self.agents[n]
        state.registry.resolve_to_instances = lambda n: [n]
        self.enterContext(patch.multiple(state, router=Router(list(self.agents)), agents=Mock(trigger=trigger),
                                         session_engine=None))
        self.enterContext(patch.object(dispatch, "broadcast", new_callable=AsyncMock))
        self.enterContext(patch.object(mcp_bridge, "is_online", return_value=True))
        self.enterContext(patch.object(mcp_bridge, "mentions"))
        for text in ("@claude hi", "@maya/claude hi", "@all hi"):
            await dispatch._handle_new_message(self.store.add("Maya", text, channel="one"))
        trigger.assert_awaited_once()
        self.assertEqual(trigger.await_args.args, ("codex",))
        line = "claude is not in #one, so it didn't get this message. You can add agents in Members."
        said = lambda: sum(m["text"] == line for m in self.store.get_recent(50, channel="one"))
        self.assertEqual(said(), 2, "each time it was named, not for @all")
        from wingsdesk.server.background import _dispatch_due
        from wingsdesk.server.schedules import ScheduleStore
        plans = ScheduleStore(str(self.home / "schedules.json"))
        plans.create("daily report", ["claude"], channel="one", interval_seconds=60)
        with patch("wingsdesk.server.schedules.time.time", return_value=time.time() + 61):
            _dispatch_due(plans, self.store)
        due = self.store.get_recent(1, channel="one")[0]
        self.assertIn("daily report", due["text"])
        await dispatch._handle_new_message(due)
        self.assertEqual(said(), 3)
        trigger.assert_awaited_once()
        self.assertFalse(state.sharing.one("SELECT 1 FROM feed WHERE uid=?", self.store.get_recent(1)[0]["uid"]), "only on this computer")
        await sharing.shutdown()
        self.agents["codex"]["identity_id"] = "replacement"
        await sharing.startup()
        reply = (await self.guest.get("sync")).json()
        self.assertEqual([(a["name"], a["state"]) for a in reply["agent_access"]], [("codex", "none")])

    async def test_a_renamed_agent_keeps_its_channels_and_grants(self):
        from wingsdesk.server.registry import RuntimeRegistry
        state.registry = registry = RuntimeRegistry(str(self.home))
        registry.seed({"claude": {}})
        registry.register("claude")
        self.agents = registry.get_all()
        await self.join(await self.invite())
        self.owner.headers["x-wingsdesk-desktop"] = state.desktop_key
        access = lambda: self.guest.get("sync")
        key = (await access()).json()["agent_access"][0]["id"]
        (await self.guest.post("agents/" + key + "/request")).raise_for_status()
        row = (await self.owner.get("one")).json()["requests"][0]
        (await self.owner.post("one/agents/decide", json=dict(id=row["id"], allow=True))).raise_for_status()
        host, room = state.sharing, state.sharing.rooms["one"]
        version = host.selection.versions[room, "claude"]
        second = registry.register("claude")  # the first one becomes claude-1
        moved = second["_renamed_slot1"]
        mcp_bridge.migrate_identity(moved["old"], moved["new"])
        self.assertEqual(host.selection.versions, {(room, "claude-1"): version})
        self.assertEqual([(a["name"], a["state"]) for a in (await access()).json()["agent_access"]], [("claude-1", "allowed")])
        self.assertFalse(host.selection.includes(room, second["name"]))
        # From another thread, as when an agent is found to have crashed.
        with patch.object(state, "_event_loop", asyncio.get_running_loop()):
            await asyncio.to_thread(mcp_bridge.migrate_identity, "claude-1", "claude")
            await asyncio.sleep(0)
        self.assertEqual(host.selection.versions, {(room, "claude"): version})
        (await self.owner.post("one/agents/drop", json={"agent": "claude"})).raise_for_status()
        self.assertFalse(host.db.execute("SELECT 1 FROM channel_registrations").fetchone())

    async def test_upgrade_before_wrappers_reconnect(self):
        from wingsdesk.server.registry import RuntimeRegistry
        registry = RuntimeRegistry(str(self.home))
        registry.seed({"claude": {}, "codex": {}})
        claude = registry.register("claude")
        codex = registry.register("codex")
        state.registry = registry
        self.agents = registry.get_all()
        await self.join(await self.invite())
        self.owner.headers["x-wingsdesk-desktop"] = state.desktop_key
        for a in (await self.guest.get("sync")).json()["agent_access"]:
            (await self.guest.post("agents/"+a["id"]+"/request")).raise_for_status()
            row = (await self.owner.get("one")).json()["requests"][0]
            (await self.owner.post("one/agents/decide", json=dict(id=row["id"], allow=True))).raise_for_status()
        # Reproduce the schema before channel selection existed.
        state.sharing.db.executescript("DROP TABLE channel_registrations; DROP TABLE channel_agents;")
        await sharing.shutdown()
        state.registry = RuntimeRegistry(str(self.home))
        state.registry.seed({"claude": {}, "codex": {}})
        await sharing.startup()
        self.assertFalse(state.registry.get_active_names())
        choices = (await self.owner.get("http://localhost/api/sharing")).json()["channels"][0]["agents"]
        self.assertEqual({a["name"] for a in choices if a["added"]}, {"claude", "codex"})
        self.assertFalse(any(a["running"] for a in choices))
        (await self.owner.post("one/agents/drop", json={"agent":"codex"})).raise_for_status()
        state.registry.resolve_token(claude["token"])
        state.registry.resolve_token(codex["token"])
        (await self.owner.post("one/agents/add", json={"agent":"codex"})).raise_for_status()
        status = {a["name"]: a["state"] for a in (await self.guest.get("sync")).json()["agent_access"]}
        self.assertEqual(status, {"claude":"allowed", "codex":"none"})

    async def test_private_until_invited(self):
        self.assertEqual((await self.owner.get("one", headers={"x-session-token": ""})).status_code, 403)
        self.assertFalse((await self.owner.get("one")).json()["shared"])
        self.assertEqual((await self.owner.get("one/invites")).json()["invites"], [])
        self.assertEqual((await self.owner.post("general/invites", json={})).status_code, 409)
        self.assertIsNone(state.sharing)
        self.assertFalse((self.home / "channel-sharing.sqlite3").exists())

    async def test_names_and_invite_limits(self):
        code = await self.invite(uses=2)
        self.assertEqual((await self.guest.post("name", json={"invite":"bad", "name":"Maya"})).status_code, 410)
        for name in ["maya", "System", "ALL", "GeMini", "Bot2", "bot", "ＣＯＤＥＸ"]:
            body = {"invite": code, "name": name}
            self.assertFalse((await self.guest.post("name", json=body)).json()["available"])
            self.assertEqual((await self.guest.post("join", json=body)).status_code, 409)
        await self.join(code)
        self.assertTrue(state.sharing.guest_name_taken("SAM"))
        self.assertFalse(state.sharing.guest_name_taken("sam2"))
        attempt = {"invite":code, "name":"sam"}
        result = (await self.guest.post("name", json=attempt)).json()
        self.assertEqual(result["suggestion"], "sam2")
        self.assertEqual((await self.guest.post("join", json=attempt)).status_code, 409)
        await self.join(code, "sam2")
        self.assertEqual((await self.guest.post("preview", json={"invite": code})).status_code, 410)
        code = await self.invite()
        key = (await self.owner.get("one/invites")).json()["invites"][0]["id"]
        self.assertEqual((await self.owner.delete("two/invites/"+key)).status_code, 404)
        self.assertEqual((await self.owner.delete("one/invites/"+key)).status_code, 200)
        self.assertEqual((await self.guest.post("preview", json={"invite":code})).status_code, 410)

    async def test_dispatch_visibility_and_revoke(self):
        old = self.store.add("Maya","PRIVATE",channel="one")
        who = await self.join(await self.invite())
        host = state.sharing
        for path in ["api/messages","api/sharing/one","api/overview","docs","openapi.json"]:
            self.assertEqual((await self.guest.get(path)).status_code, 404)
        self.assertEqual((await self.guest.get("sync", headers={"Origin":"null"})).status_code, 403)
        body = {"text":"@bot /continue", "client_id":"a"}
        sent = (await self.guest.post("messages", json=body)).json()
        self.assertEqual((await self.guest.post("messages", json=body)).json(), sent)
        msg = self.store.get_recent(1)[0]
        self.assertEqual(msg["origin"], "guest")
        self.assertEqual(json.loads(mcp_bridge._serialize_messages([msg]))[0]["member_id"], who)
        with patch.object(dispatch, "broadcast", new_callable=AsyncMock) as broadcast, patch.object(state, "router") as router:
            await dispatch._handle_new_message(msg)
            broadcast.assert_awaited_once()
            router.get_targets.assert_not_called()
        for parent in [old, msg]:
            agent = self.store.add("bot","answer",channel="one",reply_to=parent["id"],
                       sharing=dict(origin="agent", member_id="owner", shared_channel_id=host.rooms["one"]))
            host.record(agent)
        sync = (await self.guest.get("sync")).json()
        self.assertNotIn("PRIVATE", str(sync))
        first, second, third = [m for m in sync["messages"] if m["kind"] != "system"]
        self.assertNotIn("reply_to", second)
        self.assertEqual(second["kind"], "agent")
        self.assertEqual(third["reply_to"], first["id"])
        self.store.delete([msg["id"]])
        sync = (await self.guest.get("sync")).json()
        self.assertEqual(sync["removed"], [first["id"]])
        pending = asyncio.create_task(self.guest.get("sync", params=dict(since=third["id"],
                                                     revision=sync["revision"],wait=20)))
        await asyncio.sleep(.05)
        self.assertFalse(pending.done())
        await self.owner.post("one/revoke", json={"member_id":who})
        self.assertEqual((await asyncio.wait_for(pending, 2)).status_code, 403)

    async def test_file_scope(self):
        await self.join(await self.invite())
        a = self.guest
        res = await a.post("upload", files={"file": ("../test.svg", b"<svg/>")})
        res.raise_for_status()
        file = res.json()["file"]
        self.assertEqual(file["kind"], "file")
        key = file["file_id"]
        await self.join(await self.invite("two"))
        b = self.guest
        body = dict(file_ids=[key],client_id="b")
        self.assertEqual((await b.post("messages",json=body)).status_code, 404)
        sent = (await a.post("messages",json=body)).json()["message"]
        self.assertEqual(sent["attachments"],[file])
        self.assertEqual((await b.get("files/"+key)).status_code, 404)
        r = await self.owner.get("one/files/"+key)
        self.assertEqual(r.content,b"<svg/>")
        self.assertIn("attachment",r.headers["content-disposition"])
        self.assertEqual(r.headers["cache-control"],"no-store")
        self.assertTrue(all(m["kind"] == "system" for m in (await b.get("sync")).json()["messages"]))
        self.store.clear(channel="one")
        self.assertEqual((await a.get("files/"+key)).status_code,404)
        state.sharing.files.quota = 1
        self.assertEqual((await a.post("upload",files={"file":("log.txt",b"abc")})).status_code,507)
        self.assertEqual((await a.post("messages",content=b"a"*(MESSAGE_BYTES+1))).status_code,413)

    async def test_restart_rename_delete(self):
        await self.join(await self.invite())
        await self.guest.post("messages",json={"text":"saved","client_id":"abc"})
        original = (await self.guest.get("sync")).json()
        await sharing.shutdown()
        state.store = MessageStore(str(self.home/"log"))
        await sharing.startup()
        self.assertEqual(dict((await self.guest.get("sync")).json(), now=0), dict(original, now=0))
        self.settings["channels"].append("renamed")
        state.sharing.rename("one","renamed")
        state.store.rename_channel("one","renamed")
        self.assertEqual((await self.guest.get("sync")).json()["channel"], "renamed")
        state.sharing.delete("renamed")
        old = self.guest
        await self.invite("renamed")
        self.assertEqual((await old.get("sync")).status_code,410)  # deleted; the new one of this name is another channel

    async def test_avatars(self):
        import struct
        import zlib
        def chunk(tag, value):
            return struct.pack(">I", len(value)) + tag + value + struct.pack(">I", zlib.crc32(tag + value))
        header = struct.pack(">IIBBBBB",128,128,8,6,0,0,0)
        image = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR",header) +
                 chunk(b"IDAT",zlib.compress(bytes(513*128))) + chunk(b"IEND",b""))
        member = await self.join(await self.invite())
        key = "avatars/" + member
        headers = {"content-type":"image/png"}
        for bad in [b"<svg/>", image[:-4], image+b"x"]:
            self.assertEqual((await self.guest.put("avatar", headers=headers,content=bad)).status_code,422)
        response = await self.guest.put("avatar", headers=headers,content=image)
        self.assertEqual(response.status_code,200)
        self.assertEqual((await self.guest.get(key)).content,image)
        self.assertEqual((await self.owner.get("one/"+key)).content,image)
        self.assertEqual((await self.owner.get("two/"+key)).status_code,404)
        state.sharing.profile.parent.mkdir()
        state.sharing.profile.write_bytes(image)
        self.assertEqual((await self.guest.get("avatars/owner")).content,image)
        self.assertTrue(all(m["avatar_rev"] for m in (await self.guest.get("sync")).json()["members"]))
        await self.guest.delete("avatar")
        self.assertEqual((await self.owner.get("one/"+key)).status_code,404)

    async def test_owner_upload_and_reply(self):
        await self.join(await self.invite())
        host = state.sharing
        response = await self.owner.post("one/upload",files={"file":("photo.png",b"abc")})
        data = response.json()["file"]
        msg = self.store.add("Maya","hello",channel="one",attachments=[data],
                             sharing=dict(shared_channel_id=host.rooms["one"],member_id="owner"))
        host.record(msg)
        shared = (await self.guest.get("sync")).json()["messages"][-1]
        self.assertEqual((await self.guest.get("files/"+data["file_id"])).content,b"abc")
        body = dict(text="reply",client_id="c",reply_to=shared["id"])
        self.assertEqual((await self.guest.post("messages",json=body)).json()["message"]["reply_to"], shared["id"])
        self.assertEqual(self.store.get_recent(1)[0]["reply_to"],msg["id"])
        self.assertEqual(self.store.rename_sender("Sam", "Robot"), 0)
        self.settings["channels"].append("renamed")
        host.rename("one", "renamed")
        self.store.rename_channel("one", "renamed")
        url = self.store.get_by_id(msg["id"])["attachments"][0]["url"]
        self.assertEqual((await self.owner.get("http://localhost" + url)).content, b"abc")
        self.assertEqual((await self.guest.post("leave")).status_code,200)
        self.assertEqual((await self.guest.get("files/"+data["file_id"])).status_code,403)

    async def test_registered_api_agent_reaches_only_its_shared_channel(self):
        from wingsdesk.server.routes import messages
        self.agents["Bot2"] = dict(state="active", label="Bot2")
        await self.join(await self.invite())
        state.registry.resolve_token.return_value = {"name": "Bot2"}
        api = FastAPI()
        api.include_router(messages.routes)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api),
                                     base_url="http://localhost",
                                     headers={"Authorization": "Bearer local-test"}) as client:
            for channel in ("two", "one"):
                response = await client.post("/api/send", json={
                    "channel": channel, "text": "reply in " + channel, "sender": "spoof"})
                response.raise_for_status()
                msg = self.store.get_recent(1)[0]
                with patch.object(dispatch, "broadcast", new_callable=AsyncMock), \
                        patch.object(state, "router", Mock(get_targets=lambda *_, **kwargs: [], is_paused=lambda *_: False)):
                    await dispatch._handle_new_message(msg)
        rows = (await self.guest.get("sync")).json()["messages"]
        self.assertEqual([(m["sender"], m["text"], m["kind"], m["owner_member_id"]) for m in rows if m["kind"] != "system"],
                         [("Bot2", "reply in one", "agent", "owner")])

    async def test_guest_keys_never_enter_local_history(self):
        from wingsdesk.server.routes import messages, ws
        from fastapi import WebSocketDisconnect
        key = "shared-0123456789abcdef"
        for channel in (key, " SHARED-test "):
            with self.assertRaises(ValueError):
                self.store.add("Sam", "private", channel=channel)
        with patch.object(mcp_bridge, "_resolve_tool_identity", return_value=("bot", None)):
            result = mcp_bridge.chat_send("bot", "private", channel=key)
            self.assertTrue(result.startswith("Error:"), result)
        state.registry.resolve_token.return_value = {"name": "bot"}
        request = Mock(headers={"authorization":"Bearer test"})
        payload = {"type":"message", "text":"private", "channel":key}
        request.json = AsyncMock(return_value=payload)
        self.assertEqual((await messages.api_send(request)).status_code, 400)
        page = AsyncMock(client=None)
        page.receive_text.side_effect = [json.dumps(payload), WebSocketDisconnect()]
        state.registry.get_agent_config.return_value = {}
        state.registry.get_all.return_value = {}
        empty = Mock(list_all=lambda: [])
        with patch.multiple(state, rules=empty, jobs=empty, schedules=empty, ws_clients=set()), \
                patch.object(ws, "broadcast_status", new_callable=AsyncMock), \
                patch.object(ws, "_page_settings", return_value={}):
            await ws._serve_page(page)
        page.send_json.assert_awaited_once()
        self.assertEqual(self.store.get_recent(), [])
        self.assertEqual(self.store.next_id(), 0)
