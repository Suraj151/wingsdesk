"""Two local clients, one isolated host database and a real loopback listener."""
import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from fastapi import FastAPI
import httpx

from wingsdesk.server import dispatch, mcp_bridge, state
from wingsdesk.server.routes import sharing
from wingsdesk.server.store import MessageStore


class Sharing(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(directory)
        self.store = MessageStore(str(self.home / "log"))
        self.agents = {}
        self.settings = dict(username="Maya", channels=["general", "one", "two"])
        self.enterContext(patch.multiple(state, sharing=None, store=self.store,
            room_settings=self.settings, registry=Mock(get_all_names=lambda: ["Bot2"], get_all=lambda: self.agents),
            session_token="private", config={"server": {"data_dir": directory}, "agents": {"bot": {}}}))
        app = FastAPI()
        app.include_router(sharing.routes)
        self.owner = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost/api/sharing/",
            headers={"x-session-token": "private"}))
        self.addAsyncCleanup(sharing.shutdown)

    async def invite(self, channel="one", uses=1):
        res = await self.owner.post(channel+"/invites", json={"uses": uses})
        res.raise_for_status()
        url, secret = res.json()["invite"].split("#")
        self.guest = await self.enterAsyncContext(httpx.AsyncClient(base_url=url, trust_env=False))
        return secret

    async def join(self, code, name="Sam"):
        res = await self.guest.post("join", json={"invite": code, "name": name})
        res.raise_for_status()
        self.guest.headers["Authorization"] = "Bearer " + res.json()["token"]
        return res.json()["member_id"]

    async def test_guests_see_running_agents_but_get_no_access(self):
        self.agents = {"claude": {"label": "Claude", "state": "active"}, "bot": {"label": "Bot", "state": "pending"}}
        await self.join(await self.invite())
        reply = (await self.guest.get("sync")).json()
        self.assertEqual([m["agents"] for m in reply["members"]], [["Claude"], []])
        self.assertFalse(reply["allow_agents"])
        self.agents = {}
        self.assertEqual((await self.guest.get("sync")).json()["members"][0]["agents"], [])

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
        first, second, third = sync["messages"]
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
        self.assertFalse((await b.get("sync")).json()["messages"])
        self.store.clear(channel="one")
        self.assertEqual((await a.get("files/"+key)).status_code,404)
        state.sharing.files.quota = 1
        self.assertEqual((await a.post("upload",files={"file":("log.txt",b"abc")})).status_code,507)
        self.assertEqual((await a.post("messages",content=b"a"*140000)).status_code,413)

    async def test_restart_rename_delete(self):
        await self.join(await self.invite())
        await self.guest.post("messages",json={"text":"saved","client_id":"abc"})
        original = (await self.guest.get("sync")).json()
        await sharing.shutdown()
        state.store = MessageStore(str(self.home/"log"))
        await sharing.startup()
        self.assertEqual((await self.guest.get("sync")).json(), original)
        self.settings["channels"].append("renamed")
        state.sharing.rename("one","renamed")
        state.store.rename_channel("one","renamed")
        self.assertEqual((await self.guest.get("sync")).json()["channel"], "renamed")
        state.sharing.delete("renamed")
        old = self.guest
        await self.invite("renamed")
        self.assertEqual((await old.get("sync")).status_code,403)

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
        shared = (await self.guest.get("sync")).json()["messages"][0]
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
                        patch.object(state, "router", Mock(get_targets=lambda *_: [], is_paused=lambda *_: False)):
                    await dispatch._handle_new_message(msg)
        rows = (await self.guest.get("sync")).json()["messages"]
        self.assertEqual([(m["sender"], m["text"], m["kind"], m["owner_member_id"]) for m in rows],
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
