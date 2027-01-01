"""What a co-owner does on this computer besides orders and answers (server/co_owner.py): all of it like the owner, in this
channel only, nothing about himself or another co-owner, and nothing of it outlives the access."""
import asyncio
import json
from pathlib import Path
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch
import uuid

from fastapi import HTTPException

from tests.test_co_owner_cards import Cards
from tests.test_system_attack_grant import CLOSED, USE
from wingsdesk.server import background, co_owner, state, system_access
from wingsdesk.server.routes import sharing, workspace_use
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.session_engine import SessionEngine
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.workspace_gate import version as file_version
from wingsdesk.sharing.guest import Guest, Refused
from wingsdesk.sharing.host import InviteOptions

SEE = dict(read=True, create=False, modify=False, delete=False, review="before", exceptions=[])
CHANGE = SEE | dict(modify=True)
ROOT = Path(__file__).resolve().parents[1]


class Base(Cards):
    """The fixture of the cards, without their tests."""


for name in [n for n in dir(Base) if n.startswith("test_")]:
    setattr(Base, name, None)


class Actions(Base):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.sessions = SessionStore(str(self.root / "runs.json"), templates_dir=str(ROOT / "session_templates"))
        self.engine = SessionEngine(self.sessions, state.store, self.agents, state.registry)
        self.engine._is_agent = lambda name: name in self.fx.instances
        self.enterContext(patch.multiple(state, session_store=self.sessions, session_engine=self.engine, _event_loop=asyncio.get_running_loop(),
                                         schedules=ScheduleStore(str(self.root / "schedules.json"))))
        async def invite(channel, options):  # without the encrypted listener, which this test may not open
            return self.host.invite(channel, options)
        self.enterContext(patch.object(self.host.lan, "invite", invite))
        self.enterContext(patch("wingsdesk.server.broadcast.broadcast_status", AsyncMock()))
        self.template = next(t["id"] for t in self.sessions.get_templates())

    async def own(self, action, who=None, /, **data):
        """-> (status, the result or the words of the refusal)"""
        try:
            got = await (who or self.fx.m).link.call("POST", "/own", dict(action=action, data=data))
        except Refused as error:
            return error.status, None
        return (200, got["result"]) if "result" in got else (409, got["problem"])

    async def good(self, action, /, **data):
        status, got = await self.own(action, **data)
        self.assertEqual(status, 200, got)
        return got

    async def no(self, words, action, /, **data):
        status, got = await self.own(action, **data)
        self.assertEqual(status, 409, got)
        self.assertIn(words, got)

    def log(self):
        return [r[0] for r in self.sql("SELECT detail FROM system_log WHERE what IN ('did','gave') ORDER BY rowid")]

    async def settle(self):
        for _ in range(4):
            await asyncio.sleep(0)

    async def test_nobody_without_the_access(self):
        await self.ordinary()
        for action in co_owner.ACTIONS:
            self.assertEqual((await self.own(action))[0], 403, action)
        await self.given()
        carol = await self.join("Carol")
        for action in co_owner.ACTIONS:
            self.assertEqual((await self.own(action, carol))[0], 403, action)
        await self.end()
        for action in co_owner.ACTIONS:
            self.assertEqual((await self.own(action))[0], 403, action)
        self.assertEqual(self.log(), [])

    async def test_odd_requests(self):
        await self.given()
        for action in ("", "system-give", "__class__", None, 5, ["look"], {}):
            self.assertEqual((await self.own(action))[0], 404, action)
        for data in ([], "x", 5):
            with self.assertRaises(Refused) as caught:
                await self.fx.m.link.call("POST", "/own", dict(action="look", data=data))
            self.assertEqual(caught.exception.status, 422)
        for action in set(co_owner.ACTIONS) - {"look", "clear", "continue", "invite"}:
            for odd in ({}, dict(id=None), dict(id={}), dict(id=-1), dict(id="1e9"), dict(member_id=[]), dict(agent=5), dict(channel="beta")):
                status, got = await self.own(action, **odd)
                self.assertEqual(status, 409, (action, odd, got))
        self.assertEqual(self.log(), [])

    async def test_only_the_persons_own_window(self):
        await self.given()
        path = f"/api/shared/{self.fx.key}/own"
        body = dict(action="look", data={})
        for headers in (CLOSED, CLOSED | {"authorization": "Bearer token-of-codex"}, CLOSED | {"authorization": "Bearer token-of-codex", "x-session-token": ""}):
            self.assertEqual((await self.client.post(path, json=body, headers=headers)).status_code, 403)
            self.assertEqual((await self.client.get(USE + "system-log?channel=alpha", headers=headers)).status_code, 403)
        self.assertEqual((await self.client.post(path, json=body)).status_code, 200)
        refused = await self.client.post(path, json=dict(action="revoke", data=dict(member_id="owner")))
        self.assertEqual((refused.status_code, refused.json()["error"]), (409, "Only Alice can do this: this person has Full system access."))
        await self.end()
        ended = await self.client.post(path, json=body)
        self.assertEqual(ended.status_code, 403)
        self.assertIn("Only Alice can do this", ended.json()["error"])

    async def test_agents_and_people(self):
        await self.given()
        carol = await self.join("Carol")
        await self.good("agents/drop", agent="codex")
        self.assertFalse(self.host.selection.includes(self.host.rooms["alpha"], "codex"))
        await self.good("agents/add", agent="codex")
        self.assertTrue(self.host.selection.includes(self.host.rooms["alpha"], "codex"))
        key = self.host.policy.key_for("codex")
        row = lambda m: dict(self.host.one("SELECT * FROM members WHERE id=?", m.member_id)) | {"channel": "alpha"}
        self.host.policy.request(row(carol), key)
        [request] = (await self.good("look"))["requests"]
        await self.good("agents/decide", id=request["id"], allow=True)
        self.assertTrue(self.host.policy.may("alpha", carol.member_id, "codex"))
        await self.good("agents/remove", member_id=carol.member_id, agent_id=key)
        self.assertFalse(self.host.policy.may("alpha", carol.member_id, "codex"))
        made = await self.good("invite", uses=1, expires_in=600)
        self.assertEqual([i["id"] for i in (await self.good("look"))["invites"]][-1:], [made["id"]])
        await self.good("invite-cancel", id=made["id"])
        await self.good("revoke", member_id=carol.member_id)
        self.assertIsNone(self.host.one("SELECT 1 FROM members WHERE id=?", carol.member_id))
        self.assertIn("Asha removed Carol from #alpha.", [m["text"] for m in state.store.get_recent(10)])
        self.assertEqual(self.log(), ["Asha took the agent codex out", "Asha added the agent codex", "Asha allowed Carol to use the agent codex",
                                      "Asha ended the use of an agent by Carol", "Asha made an invite", "Asha cancelled an invite",
                                      "Asha removed Carol"])
        log = (await self.client.get(USE + "system-log?channel=alpha")).json()["entries"]
        self.assertEqual((log[0]["detail"], log[0]["name"]), ("Asha removed Carol", "Asha"))

    async def test_nothing_about_himself_or_another_co_owner(self):
        """A right he gave himself would stay after the end."""
        await self.given()
        carol = await self.join("Carol")
        key = self.host.policy.key_for("codex")
        self.host.policy.request(dict(self.host.one("SELECT * FROM members WHERE id=?", self.member)) | {"channel": "alpha"}, key)
        for request in (await self.good("look"))["requests"]:
            await self.no("Only Alice can decide about your own access", "agents/decide", id=request["id"], allow=True)
        rights = dict(read=True, create=True, modify=True, delete=True, review="full")
        link = self.files_only()["workspace"]
        for member, words in ((self.member, "your own access"), ("owner", "Only Alice")):
            await self.no(words, "asks/answer", workspace=link, member=member, rights=rights, ack_full=True)
            await self.no(words, "revoke", member_id=member)
            await self.no(words, "agents/remove", member_id=member, agent_id=key)
            await self.no(words, "member-agents/add", member_id=member, name="codex")
        for more in (dict(system={"minutes": 0}), dict(ack_system=True)):
            await self.no("Only Alice can give Full system access", "asks/answer", workspace=link, member=carol.member_id, rights=rights, **more)
        real = self.host.policy.system
        with patch.object(self.host.policy, "system", lambda channel, member: real(channel, self.member) if member == carol.member_id else real(channel, member)):
            await self.no("this person has Full system access", "revoke", member_id=carol.member_id)
            await self.no("this person has Full system access", "asks/answer", workspace=link, member=carol.member_id, rights=None)
        await self.good("asks/answer", workspace=link, member=carol.member_id, rights=rights, ack_full=True)
        self.assertEqual(await self.own("asks/answer", carol, workspace=link, member=carol.member_id, rights=rights), (403, None))

    async def test_messages(self):
        await self.given()
        mine = state.store.add("Alice", "of the owner", channel="alpha", sharing=dict(shared_channel_id=self.host.rooms["alpha"], member_id="owner"))
        self.host.record(mine)
        number = self.host.shared_number("alpha", mine["id"])
        await self.good("message-delete", id=number)
        self.assertIsNone(state.store.get_by_id(mine["id"]))
        await self.no("deleted already", "message-delete", id=number)
        other = state.store.add("Alice", "private", channel="beta")
        for n in (other["id"], other["id"] + 1):
            await self.no("deleted already", "message-delete", id=n + 1000)
        state.router._get_ch("alpha")["paused"] = True
        await self.good("continue")
        self.assertFalse(state.router.is_paused("alpha"))
        before = state.store.add("Alice", "written before the channel was shared", channel="alpha")
        self.assertIsNone(self.host.shared_number("alpha", before["id"]), "nobody else can read it")
        shared = state.store.add("Alice", "for all", channel="alpha", sharing=dict(shared_channel_id=self.host.rooms["alpha"], member_id="owner"))
        self.host.record(shared)
        await self.good("clear")
        self.assertEqual([m["text"] for m in state.store.get_recent(50, channel="alpha") if m["text"] != "written before the channel was shared"], ["Asha deleted all messages."])
        self.assertTrue(state.store.get_by_id(before["id"]), "a co-owner never deletes what he can't see")
        self.assertTrue(state.store.get_by_id(other["id"]), "other channels keep theirs")

    async def test_a_job_message_of_somebody_else(self):
        jid = (await self.raw("POST", "jobs", dict(title="Job", status="open")))[1]["id"]
        work = self.host.work(self.host.rooms["alpha"])
        work.jobs.add_message(jid, "Alice", "hers", [], "chat", member_id="owner")
        self.assertEqual((await self.raw("DELETE", f"jobs/{jid}/messages/0", {}))[0], 403)
        await self.given()
        offer = self.host.one("SELECT id FROM offers WHERE member=?", self.member)
        if offer:
            self.assertEqual((await self.raw("DELETE", f"jobs/{jid}/messages/0", {}, agent=offer[0]))[0], 403, "his agent never")
        self.assertEqual((await self.raw("DELETE", f"jobs/{jid}/messages/0", {}))[0], 200)

    def cast(self):
        return {role: "codex" for role in self.sessions.get_template(self.template)["roles"]}

    async def test_a_session_runs_under_the_access(self):
        grant = await self.given()
        self.entries()
        await self.no("read or use another channel", "session-start", template_id=self.template, goal="g", cast=self.cast(), setup=dict(channels=["beta"]))
        await self.no("read or use another channel", "session-start", template_id=self.template, goal="g", cast=self.cast(), setup=dict(own_channel=True))
        started = await self.good("session-start", template_id=self.template, goal="Find faults", cast=self.cast())
        self.assertNotIn("plan", started)
        [entry] = [e for e in self.entries() if e.get("prompt", "").startswith("SESSION")]
        self.assertEqual((entry["system_grant"], entry["system_from"]), (grant["id"], self.member))
        self.assertEqual(await self.counts(entry), {"name": "Asha"})
        self.assertEqual((await self.good("look"))["session"]["id"], started["id"])
        await self.no("running in #alpha already", "session-start", template_id=self.template, goal="two", cast=self.cast())
        self.assertEqual((await self.good("session-control", id=started["id"], do="pause"))["state"], "paused")
        await self.no("Unknown step", "session-control", id=started["id"], do="delete")
        await self.good("session-control", id=started["id"], do="continue")
        await self.end()
        self.assertIsNone(self.engine.get_active("alpha"), "it ends with the access")
        self.assertEqual(await self.counts(entry), {})
        self.assertIn("access of Asha ended", self.sessions.get(started["id"])["interrupt_reason"])

    async def test_the_next_turn_looks_again(self):
        """Also in the second before anything was cleaned up."""
        await self.given()
        started = await self.good("session-start", template_id=self.template, goal="g", cast=self.cast())
        self.entries()
        with patch.object(self.host.policy, "system", lambda *a: None):
            self.engine._trigger_current(self.sessions.get(started["id"]))
        self.assertEqual(self.entries(), [])
        self.assertIsNone(self.engine.get_active("alpha"))

    async def test_sessions_of_the_owner_and_of_other_channels(self):
        await self.given()
        mine = self.engine.start_session(self.template, "alpha", self.cast(), "Alice", "private goal", {"channels": ["beta"], "origin": "beta"})
        seen = (await self.good("look"))["session"]
        self.assertNotIn("beta", str(seen))
        self.entries()
        await self.end()
        self.assertTrue(self.engine.get_active("alpha"), "the owner's session goes on")
        self.engine.end_session(mine["id"])
        other = self.engine.start_session(self.template, "beta", self.cast(), "Alice", "g")
        await self.given()
        for action, more in (("session-end", {}), ("session-control", dict(do="pause"))):
            await self.no("ended already", action, id=other["id"], **more)
        self.assertIsNone((await self.good("look"))["session"])

    def fire(self):
        """The time of every scheduled message has come."""
        for s in state.schedules._schedules:
            s["next_run"] = time.time() - 1
        background._dispatch_due(state.schedules, state.store)

    # --- What he gave to others ends with his access ---

    async def join(self, name, url=None):
        """Another person with an app of his own, with this invite or one of the owner."""
        other = Guest(self.root / uuid.uuid4().hex, AsyncMock(), vault=Mock())
        self.addAsyncCleanup(other.close)
        await other.open()
        m = other.get((await other.join(url or self.host.invite("alpha", InviteOptions(agents=["codex"]))["invite"], name, []))["channel"]["key"])
        await asyncio.wait_for(m.ready.wait(), 5)
        return m

    def restart(self):
        workspace_use._access = None
        system_access._ends.clear()
        system_access.over.clear()

    def last(self):
        """What the channel says of the last end."""
        return next((m["text"] for m in reversed(state.store.get_recent(50, channel="alpha")) if m["text"].startswith("The Full system access")), "")

    def may(self, member):
        """(the files of the workspace, the agent)"""
        return (any(self.access().gate.allowed(self.link, member.member_id)[k] for k in ("read", "modify")),
                bool(self.host.policy.may("alpha", member.member_id, "codex")))

    async def agent_for(self, member, by=None):
        """`member` asks for the host's codex; Asha says yes, or with `by` Alice."""
        row = dict(self.host.one("SELECT * FROM members WHERE id=?", member.member_id)) | {"channel": "alpha"}
        self.host.policy.request(row, self.host.policy.key_for("codex"))
        [request] = self.host.policy.owner("alpha")["requests"]
        if not by:
            return await self.good("agents/decide", id=request["id"], allow=True)
        self.host.policy.decide("alpha", sharing.Decision(id=request["id"], allow=True))

    async def files_for(self, member, rights=CHANGE, by=None):
        if not by:
            return await self.good("asks/answer", workspace=self.id, member=member.member_id, rights=rights)
        answer = await self.client.post(USE + "answer", json=dict(channel="alpha", workspace=self.id, member=member.member_id, rights=rights))
        self.assertEqual(answer.status_code, 200, answer.text)

    async def test_a_second_self(self):
        await self.given()
        made = await self.good("invite", uses=2, expires_in=600)
        carol = await self.join("Carol", made["invite"])
        await self.files_for(carol)
        await self.agent_for(carol)
        self.assertEqual(self.may(carol), (True, True))
        self.assertIn((carol.member_id, "codex"), [(a["member_id"], a["agent_name"]) for a in self.host.policy.owner("alpha")["access"]])
        await self.end()
        self.assertEqual(self.may(carol), (False, False))
        self.assertEqual(self.host.policy.owner("alpha")["access"], [])
        said = self.last()
        for words in ("Carol’s access to the workspace shop", "Carol’s use of Alice/codex", "1 open invite", "Asha invited Carol.", "Alice can give them again."):
            self.assertIn(words, said)
        self.assertTrue(self.host.one("SELECT 1 FROM members WHERE id=?", carol.member_id), "the membership stays")
        with self.assertRaises(Exception):
            await self.join("Dora", made["invite"])
        self.assertEqual(self.sql("SELECT count(*) FROM gate_records WHERE kind IN ('grant','under')"), [(0,)])
        await self.given()
        self.assertEqual(self.may(carol), (False, False), "a new access brings nothing back")

    async def test_at_use_before_anything_was_cleaned_up(self):
        """The period runs out while the app is closed: nothing counts from the first moment on, and the start does the rest."""
        await self.given()
        made = await self.good("invite", uses=2, expires_in=600)
        carol = await self.join("Carol", made["invite"])
        await self.files_for(carol)
        await self.agent_for(carol)
        self.sql("UPDATE system_grants SET until=?", time.time() - 5)
        self.restart()
        self.assertEqual(self.may(carol), (False, False))
        self.assertEqual(self.host.policy.guest(dict(self.host.one("SELECT * FROM members WHERE id=?", carol.member_id)) | {"channel": "alpha"})[0]["state"], "none")
        self.assertEqual(self.host.invites("alpha")["invites"], [])
        with self.assertRaises(Exception):
            self.host.preview(made["invite"])
        self.assertEqual(self.sql("SELECT count(*) FROM gate_records WHERE kind='grant'"), [(1,)], "control: nobody cleaned up yet")
        watch = asyncio.create_task(self.access().system_watch())
        for _ in range(60):
            await asyncio.sleep(.05)
            if self.sql("SELECT count(*) FROM gate_records WHERE kind='grant'") == [(0,)] and "Carol’s use" in str(state.store.get_recent(5)):
                break
        watch.cancel()
        self.assertIn("Carol’s access to the workspace shop", self.last())

    async def test_what_the_owner_gave_stays(self):
        await self.given()
        carol, dora = await self.join("Carol"), await self.join("Dora")
        await self.files_for(carol, SEE, by="Alice")
        await self.agent_for(carol, by="Alice")
        await self.files_for(carol, CHANGE)
        self.assertTrue(self.access().gate.allowed(self.link, carol.member_id)["modify"])
        await self.files_for(dora, CHANGE, by="Alice")
        await self.files_for(dora, SEE)
        self.assertTrue(self.access().gate.allowed(self.link, dora.member_id)["modify"], "less than the owner's changes nothing")
        await self.end()
        for member, modify in (carol, False), (dora, True):
            rights = self.access().gate.allowed(self.link, member.member_id)
            self.assertEqual((rights["read"], rights["modify"]), (True, modify))
        self.assertTrue(self.host.policy.may("alpha", carol.member_id, "codex"))

    async def test_he_cannot_take_what_the_owner_gave(self):
        await self.given()
        carol = await self.join("Carol")
        await self.files_for(carol, SEE, by="Alice")
        await self.files_for(carol, CHANGE)
        await self.files_for(carol, None)
        rights = self.access().gate.allowed(self.link, carol.member_id)
        self.assertEqual((rights["read"], rights["modify"]), (True, False))

    async def test_the_owners_later_word_counts(self):
        await self.given()
        carol = await self.join("Carol")
        await self.files_for(carol)
        await self.files_for(carol, CHANGE, by="Alice")
        await self.end()
        self.assertTrue(self.access().gate.allowed(self.link, carol.member_id)["modify"])
        self.assertNotIn("Carol", self.last())

    async def test_a_longer_access_keeps_what_he_gave(self):
        """The owner gives him more time: the old grant is replaced, and what he gave goes on until the new one ends."""
        await self.given()
        carol = await self.join("Carol")
        await self.files_for(carol)
        await self.agent_for(carol)
        await self.given(30)
        await asyncio.sleep(.1)
        self.assertEqual(self.may(carol), (True, True))
        await self.end()
        self.assertEqual(self.may(carol), (False, False))
        self.assertIn("Carol’s access to the workspace shop", self.last())

    async def test_an_end_without_gifts_says_only_that(self):
        await self.given()
        await self.good("continue")
        count = len(state.store.get_recent(500))
        await self.end()
        self.assertNotIn("give them again", str([m["text"] for m in state.store.get_recent(500)[count:]]))

    # --- What members suggest for the files ---

    async def suggested(self, member, text="two\n", path="a.txt"):
        """-> the id of a suggestion that waits. The member may change files, and each change is asked first."""
        if not self.access().gate.allowed(self.link, member.member_id)["modify"]:
            await self.files_for(member, CHANGE, by="Alice")
        target = self.shop / path
        old = target.read_text() if target.exists() else None
        done = self.access().gate.submit(self.link, member.member_id, [dict(path=path, op="create" if old is None else "modify", text=text, version=file_version(old))])
        self.assertEqual(done["status"], "pending")
        return done["id"]

    async def test_a_suggested_change(self):
        await self.given()
        carol = await self.join("Carol")
        before = co_owner.version(self.host, "alpha", self.host.rooms["alpha"])
        wanted = await self.suggested(carol)
        self.assertNotEqual(co_owner.version(self.host, "alpha", self.host.rooms["alpha"]), before)
        [change] = (await self.good("look"))["changes"]
        self.assertEqual((change["id"], change["name"], change["workspace"], [f["path"] for f in change["files"]]), (wanted, "Carol", self.id, ["a.txt"]))
        about = dict(workspace=self.id, request=wanted)
        self.assertIn("+two", (await self.good("changes/look", **about))["files"][0]["diff"])
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
        await self.good("changes/decide", **about, paths=["a.txt"])
        self.assertEqual((self.shop / "a.txt").read_text(), "two\n")
        self.assertEqual(self.log(), ["Asha accepted the change of Carol in the workspace shop"])
        self.assertEqual((await self.good("look"))["changes"], [])
        await self.no("answered already", "changes/decide", **about, paths=["a.txt"])
        about["request"] = await self.suggested(carol, "three\n")
        await self.good("changes/decide", **about, paths=[], reason="not now")
        self.assertEqual((self.shop / "a.txt").read_text(), "two\n")
        self.assertEqual(self.log()[-1], "Asha did not accept the change of Carol in the workspace shop")

    async def test_which_suggestions_he_may_not_answer(self):
        await self.ordinary()
        carol = await self.join("Carol")
        await self.files_for(self.fx.m, CHANGE, by="Alice")
        own, hers = await self.suggested(self.fx.m), await self.suggested(carol)
        for action in "changes/look", "changes/decide":  # no access yet
            self.assertEqual((await self.own(action, workspace=self.id, request=hers, paths=["a.txt"]))[0], 403)
        await self.given()
        self.assertEqual([c["id"] for c in (await self.good("look"))["changes"]], [hers])
        for action in "changes/look", "changes/decide":
            await self.no("Only Alice can answer your own suggestion", action, workspace=self.id, request=own, paths=["a.txt"])
            self.assertEqual((await self.own(action, carol, workspace=self.id, request=hers, paths=["a.txt"]))[0], 403)
            for odd in (None, "x", 5, [], {}):
                self.assertEqual((await self.own(action, workspace=self.id, request=odd, paths=["a.txt"]))[0], 409, odd)
                self.assertEqual((await self.own(action, workspace=odd, request=hers, paths=["a.txt"]))[0], 409, odd)
        for paths in (None, "a.txt", ["b.txt"], ["../a.txt"], [5], {}):
            self.assertEqual((await self.own("changes/decide", workspace=self.id, request=hers, paths=paths))[0], 409, paths)
        self.assertEqual((await self.own("changes/decide", workspace=self.id, request=hers, paths=["a.txt"], always=True))[0], 409)
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
        self.assertEqual(self.log(), [])

    async def test_the_file_changed_since_the_suggestion(self):
        await self.given()
        wanted = await self.suggested(await self.join("Carol"))
        (self.shop / "a.txt").write_text("of Alice\n")
        await self.no("File changed", "changes/decide", workspace=self.id, request=wanted, paths=["a.txt"])
        self.assertEqual((self.shop / "a.txt").read_text(), "of Alice\n")

    async def test_two_answers_at_once(self):
        await self.given()
        wanted = await self.suggested(await self.join("Carol"))
        said = await asyncio.gather(*(self.own("changes/decide", workspace=self.id, request=wanted, paths=p) for p in (["a.txt"], [], ["a.txt"])))
        self.assertEqual(sorted(s for s, _ in said), [200, 409, 409])
        self.assertEqual(len(self.log()), 1)

    async def test_the_access_ends_while_he_answers(self):
        """Between the first look at his access and the file: the second look is in the same step that writes."""
        await self.given()
        wanted = await self.suggested(await self.join("Carol"))
        real = self.access().gate.decide
        def late(*args):
            self.sql("UPDATE system_grants SET until=?", time.time() - 5)
            system_access._ends.clear()
            return real(*args)
        with patch.object(self.access().gate, "decide", late):
            await self.no("ended meanwhile", "changes/decide", workspace=self.id, request=wanted, paths=["a.txt"])
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
        self.assertEqual(self.log(), [])

    # --- The scheduled messages of the owner ---

    def hers(self, **more):
        return state.schedules.create("of the owner", ["codex"], channel="alpha", created_by="Alice", **dict(interval_seconds=3600) | more)["id"]

    def kept(self, number):
        return state.schedules.get(number)

    async def test_the_owners_message_comes_back(self):
        for toggle, active in (False, True), (True, False):
            with self.subTest(paused_before=toggle):
                await self.given()
                hers = self.hers()
                if toggle:
                    state.schedules.toggle(hers)
                await self.good("schedule-edit", id=hers, prompt="his words")
                await self.good("schedule-edit", id=hers, prompt="his second words", send_at=time.time() + 900)
                await self.good("schedule-toggle", id=hers)
                self.assertEqual(self.kept(hers)["prompt"], "his second words")
                await self.end()
                now = self.kept(hers)
                self.assertEqual((now["prompt"], now["created_by"], now["active"], now["one_shot"], now.get("co_owner"), now.get("before")),
                                 ("of the owner", "Alice", active, False, None, None))
                self.assertGreater(now["next_run"], time.time())
                self.assertIn("As before Asha changed them: 1 scheduled message.", self.last())

    async def test_paused_or_started_by_a_co_owner(self):
        await self.given()
        paused, started = self.hers(), self.hers()
        state.schedules.toggle(started)
        for number in paused, started:
            await self.good("schedule-toggle", id=number)
        self.assertEqual(self.log()[-2:], [f"Asha paused the scheduled message {paused}", f"Asha started the scheduled message {started}"])
        await self.end()
        self.assertEqual((self.kept(paused)["active"], self.kept(started)["active"]), (False, False))
        self.assertIn("Alice can start them: 2 scheduled messages.", self.last())

    async def test_a_deleted_message_of_the_owner_stays_deleted(self):
        await self.given()
        hers = self.hers()
        await self.good("schedule-edit", id=hers, prompt="his words")
        await self.good("schedule-delete", id=hers)
        await self.end()
        self.assertIsNone(self.kept(hers))
        self.assertIn("Asha deleted a scheduled message of Alice", self.log())

    async def test_a_changed_message_when_its_time_comes_after_the_end(self):
        """Nobody cleaned up yet: his words are not sent, and the owner's are back."""
        await self.given()
        hers = self.hers()
        await self.good("schedule-edit", id=hers, prompt="his words")
        self.sql("UPDATE system_grants SET until=?", time.time() - 5)
        system_access._ends.clear()
        count = len(state.store.get_recent(500))
        self.fire()
        await self.settle()
        self.assertEqual(len(state.store.get_recent(500)), count)
        self.assertEqual(self.kept(hers)["prompt"], "of the owner")
        self.fire()
        await self.settle()
        self.assertIn("of the owner", state.store.get_recent(1)[0]["text"])

    async def test_sent_once_in_his_words(self):
        """He made the repeating message of the owner a single one: after that one the owner's goes on."""
        await self.given()
        hers = self.hers()
        await self.good("schedule-edit", id=hers, prompt="his words", send_at=time.time() + 900)
        self.fire()
        await self.settle()
        self.assertIn("his words", state.store.get_recent(1)[0]["text"])
        self.assertEqual((self.kept(hers)["prompt"], self.kept(hers)["one_shot"]), ("of the owner", False))

    # --- The list ---

    async def test_odd_values_in_the_list(self):
        words = co_owner.Words(a="x\n\x00y" + "z" * 500, b=["p", {"q": "\x1b[2J"}] * 500, c={"k": "v\r\n" * 500}, d=None)
        for key in "abcde":
            text = "{%s}".replace("%s", key).format_map(words)
            self.assertLessEqual(len(text), 60)
            self.assertTrue(text.isprintable(), text)
        await self.given()
        await self.good("schedule-add", prompt="x", targets=["a\nb" + "c" * 90, "d\x1b[2J"], spec="every 1h")
        [line] = self.log()
        self.assertTrue(line.isprintable() and len(line) < 120, line)

    async def test_the_list_cannot_be_flooded(self):
        await self.given()
        for _ in range(3):
            await self.good("invite", uses=1, expires_in=600)
        with patch.object(self.host, "rate"):
            hers = self.hers()
            for _ in range(600):
                await self.good("schedule-toggle", id=hers)
            for n in range(260):
                await self.good("schedule-add", prompt="x", targets=[f"codex{n}"], spec="every 1h") if n < 20 else self.access().system_note(
                    self.sql("SELECT id FROM system_grants")[0][0], "did", f"Asha did {n}")
        entries = self.access().system_log("alpha")
        self.assertLessEqual(len(entries), 210)
        self.assertEqual([e["what"] for e in entries][-1], "given")
        self.assertIn("Asha made an invite (3 times)", [e["detail"] for e in entries])

    async def test_wrong_values(self):
        await self.given()
        for prompt in (None, [], 5, True):
            self.assertEqual((await self.own("schedule-add", prompt=prompt, targets=["codex"], spec="every 1h"))[0], 409, prompt)
        self.assertEqual((await self.own("schedule-add", prompt="x", targets=["codex"], spec=5))[0], 409)
        with self.assertRaises(HTTPException) as caught:
            await co_owner.run(self.host, dict(self.host.one("SELECT * FROM members WHERE id=?", self.member)) | {"channel": "alpha"},
                               dict(action="schedule-add", data=dict(prompt="\ud83d", targets=["codex"], spec="every 1h")))
        self.assertEqual(caught.exception.status_code, 422)

    async def test_an_answer_when_the_access_ends_on_its_way(self):
        await self.given()
        access, left, link = workspace_use.access(), [], self.files_only()["workspace"]
        linked, carol = access.linked, await self.join("Carol")

        async def slow(*args):
            left.append(await linked(*args))
            self.sql("UPDATE system_grants SET until=?", time.time() - 5)
            system_access._ends.clear()
            return left[0]
        with patch.object(access, "linked", slow):
            status, got = await self.own("asks/answer", workspace=link, member=carol.member_id, rights=dict(read=True, review="before"))
        self.assertEqual((status, got), (409, "The access to decide this ended meanwhile."))
        self.assertTrue(left)
        self.assertEqual(self.sql("SELECT count(*) FROM gate_records WHERE kind='grant'"), [(0,)])

    async def test_a_full_disk(self):
        await self.given()
        with patch.object(state.schedules, "create", side_effect=OSError(28, "full")):
            await self.no("could not save this. Try again.", "schedule-add", prompt="p", targets=["codex"], spec="every 1h")
        self.assertEqual(self.log(), [], "what did not happen is not in the list")
        await self.good("schedule-add", prompt="p", targets=["codex"], spec="every 1h")

    async def test_the_page_hears_of_every_step(self):
        """own_version comes with each sync; the page asks for look() again when it changed."""
        await self.given()
        seen = []

        def step(what):
            now = co_owner.version(self.host, "alpha", self.host.rooms["alpha"])
            self.assertNotIn(now, seen[-1:], what)
            self.assertEqual(now, co_owner.version(self.host, "alpha", self.host.rooms["alpha"]), "the same while nothing happens")
            seen.append(now)
        step("first")
        started = await self.good("session-start", template_id=self.template, goal="g", cast=self.cast())
        step("started")
        self.sessions.advance_turn(started["id"], 1)
        step("a turn")
        await self.good("session-end", id=started["id"])
        step("ended")
        made = await self.good("schedule-add", prompt="p", targets=["codex"], spec="every 1h")
        step("scheduled")
        self.fire()
        await self.settle()
        step("sent")
        await self.good("schedule-delete", id=made["id"])
        step("deleted")
        await self.good("agents/drop", agent="codex")
        step("agent out")

    async def test_scheduled_messages(self):
        grant = await self.given()
        made = await self.good("schedule-add", prompt="build it", targets=["codex"], spec="every 1h", channel="beta", created_by="Alice",
                               co_owner=None)
        self.assertEqual((made["channel"], made["created_by"], made["co_owner"]), ("alpha", "Asha", dict(member=self.member, name="Asha")))
        self.entries()
        self.fire()
        await self.settle()
        sent = state.store.get_recent(1)[0]
        self.assertEqual((sent["sender"], sent["origin"], sent["member_id"], sent["text"]), ("Asha", "guest", self.member, "@Alice/codex build it"))
        [entry] = await self.wakes()
        self.assertEqual(entry["system_grant"], grant["id"])
        self.assertEqual((await self.good("schedule-edit", id=made["id"], prompt="test it"))["prompt"], "test it")
        self.assertFalse((await self.good("schedule-toggle", id=made["id"]))["active"])
        await self.good("schedule-toggle", id=made["id"])
        count = len(state.store.get_recent(500))
        with patch.object(self.host.policy, "system", lambda *a: None):  # it ended, and nothing was cleaned up yet
            self.fire()
            await self.settle()
        self.assertEqual(len(state.store.get_recent(500)), count)
        owners = state.schedules.create("of the owner", ["codex"], channel="alpha", interval_seconds=3600, created_by="Alice")
        other = state.schedules.create("elsewhere", ["codex"], channel="beta", interval_seconds=3600, created_by="Alice")
        self.assertNotIn("elsewhere", str(await self.good("look")))
        for action in ("schedule-delete", "schedule-toggle", "schedule-edit"):
            await self.no("gone", action, id=other["id"], prompt="x")
        await self.end()
        self.assertEqual([s["id"] for s in state.schedules.list_all()], [owners["id"], other["id"]])
        self.assertIn("with it 1 scheduled message", str([m["text"] for m in state.store.get_recent(5, channel="alpha")]))

    async def test_all_means_the_hosts_agents_here(self):
        """The member has a codex too: "@codex" in his own message would be that one."""
        await self.given()
        await self.good("schedule-add", prompt="build it", targets=["all"], spec="every 1h")
        self.fire()
        await self.settle()
        room = self.host.rooms["alpha"]
        names = sorted(a["name"] for a in self.host.policy.added(room).values())
        self.assertEqual(state.store.get_recent(1)[0]["text"], " ".join(f"@Alice/{n}" for n in names) + " build it")

    async def test_an_edit_says_whose_message_it_is(self):
        await self.given()
        owners = state.schedules.create("of the owner", ["codex"], channel="alpha", interval_seconds=3600, created_by="Alice")
        self.assertEqual((await self.good("schedule-edit", id=owners["id"], prompt="his words"))["co_owner"]["name"], "Asha")
        from wingsdesk.server.routes import schedules
        back = json.loads(schedules.edit(owners["id"], dict(prompt="hers again")).body)
        self.assertNotIn("co_owner", back)
        self.assertEqual(back["created_by"], state.room_settings.get("username", "user"))

    async def test_a_new_access_keeps_them(self):
        await self.given()
        await self.good("schedule-add", prompt="build it", targets=["codex"], spec="every 1h")
        await self.given()
        await asyncio.sleep(.1)
        self.assertEqual(len(state.schedules.list_all()), 1)

    async def test_the_page_hears_of_changes(self):
        version = lambda: self.fx.m.link.call("GET", "/sync", params={"since": 0, "wait": 0})
        self.assertNotIn("own", await version())
        await self.given()
        first = (await version())["own"]
        self.assertEqual(first, (await version())["own"])
        await self.good("invite", uses=1, expires_in=600)
        second = (await version())["own"]
        self.assertNotEqual(first, second)
        state.schedules.create("x", ["codex"], channel="alpha", interval_seconds=3600)
        self.assertNotEqual(second, (await version())["own"])
        await self.end()
        self.assertNotIn("own", await version())


if __name__ == "__main__":
    unittest.main()
