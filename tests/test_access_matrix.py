"""Who may do what with one own workspace that is tagged in many channels (suraj #4047, decisions 317, 530, 532, 539, 562-564).

One rule table, written once from the owner's rules, and the real app: every (actor, channel, workspace state, action) is
run against the owner's server code and compared with the table. A mismatch prints the exact case.

  owner, owner's agent      full rights in every channel the workspace is tagged in; the terminal is the owner's window only
  everybody else            only the grants of that channel's own link: a grant in #a never counts in #b; untag ends them,
                            re-tag does not bring them back; a member's agent and the owner's agent working for a member
                            have that member's rights (and an agent only while everybody in the channel may read)

The actors reach the owner's app as they do in use: the owner's window and a second window over HTTP, the members by their
letters and quick messages (Access.collect, Live.came), the owner's agent by mcp_bridge.chat_workspace.

    TMPDIR=/dev/shm/wdtest-x python -m unittest tests.test_access_matrix -v
WD_MATRIX_CHANNELS=a,t limits the channels, WD_MATRIX_STATES=tagged,off the states (for a quick look).
"""
import asyncio
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import uuid

from fastapi import FastAPI, HTTPException
import httpx

from wingsdesk.server import channels as channel_ops, mcp_bridge as bridge, settings, state, workspaces
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.store import MessageStore
from wingsdesk.server.routes import (job_copy, overview, shared, sharing, workspace_live as live_routes,
                                     workspace_terminal as terminal, workspace_use as use)
from wingsdesk.sharing.guest import Guest
from wingsdesk.sharing.host import InviteOptions
from wingsdesk.sharing.member_agents import MemberAgents

OWNER, AGENT = "Suraj", "claude"
TOKEN, WINDOW = "token", "window"
DESK = {"x-wingsdesk-desktop": WINDOW}

# --- the table -------------------------------------------------------------------------------------------------------

ACTORS = ("owner", "owner_window2", "owner_agent", "owner_agent_unasked", "owner_agent_for_A", "A", "A_agent", "B", "B_agent", "guest", "host",
          "nonmember")
CHANNELS = ("a", "b", "t", "j")
KIND = {"a": "private", "b": "private", "t": "hosted", "j": "joined"}
STATES = ("tagged", "off", "retagged", "granted_read", "granted_write", "granted_all", "revoked", "moved", "renamed",
          "converted", "deleted")
ACTIONS = ("list", "elsewhere", "own", "tag", "search", "find", "read", "write", "changes", "diff", "live_open", "terminal",
           "job_copy", "review_export", "put_channels", "put_link", "ws_event")
TOOL = {"write": "change"}  # the agent tool's name for an action
READING = ("tag", "search", "find", "read", "changes", "diff", "live_open")
WINDOW_ONLY = ("own", "put_channels", "put_link", "terminal", "job_copy")
PERSON = {"A": "A", "A_agent": "A", "owner_agent_for_A": "A", "B": "B", "B_agent": "B", "guest": "G", "host": "H"}
OTHER = {"a": "t", "b": "t", "t": "j", "j": "t"}  # where B is granted when A is granted here


def present(actor, channel, state):
    """Whether the actor is in the channel (after the state was made)."""
    kind = "hosted" if state == "converted" else KIND[channel]
    if actor in ("owner", "owner_window2", "owner_agent", "owner_agent_unasked"):
        return True
    if actor == "nonmember":
        return False
    person = PERSON[actor]
    if kind == "private":
        return False
    return person in ("A", "B") or (person == "G") == (kind == "hosted")


def grant(person, channel, state):
    """The grant of this person on this channel's link after the state was made: None, "read" or "write"."""
    if state == "granted_read" and person == "A" or state == "renamed" and person == "A":
        return "read"
    if state == "granted_write" and person == "A":
        return "write"
    if state == "granted_all":
        return "write" if person == "A" else "read"
    return None  # tagged, off, retagged, revoked, moved, converted, deleted: no grant here; B's grant is in OTHER[channel]


def everybody_reads(channel, state):
    """A member's agent works only while every member of the channel may read the copy: all read its answers."""
    return state == "granted_all"


def expected(actor, channel, state, action):
    """"allow", "deny", or None when the action has no path for this actor."""
    active = state not in ("off", "deleted")
    team = state == "converted" or KIND[channel] != "private"
    if state == "converted" and KIND[channel] != "private":
        return None
    if actor in ("owner", "owner_window2"):
        window = actor == "owner"
        if action in WINDOW_ONLY and not window:
            return "deny"
        if action == "elsewhere":
            if state == "deleted":
                return None  # whether other channels still have it depends on the channels deleted before
            return "deny" if active else "allow"  # one workspace is listed once; not again when this channel has it
        if action in ("put_channels", "put_link") and state == "deleted":
            return None  # the workspace is gone with its last channel: whether this was the last depends on the order
        if action in ("own", "put_channels", "put_link"):
            return "allow"
        if action == "job_copy":
            return ("allow" if active else "deny") if not team else None  # job copies only in private channels
        if action == "review_export":
            return "allow" if active and state != "moved" else "deny"  # a review of the old folder is out of date
        return "allow" if active else "deny"
    if actor == "owner_agent_unasked":  # no current request of its user: refused (coordinator, from #4047)
        return ("deny" if action in ("search", "find", "read", "write", "changes", "diff") else None) if team else None
    if actor == "owner_agent":  # on its user's own current message: the owner's rights where tagged
        if not team:
            return None  # in a private channel the owner's agent works in the folder itself; the agent tool is for team channels
        if action == "terminal":
            return "deny"  # owner decision 317: the terminal is the owner's only
        if action in ("list", "search", "find", "read", "write", "changes", "diff"):
            return "allow" if active else "deny"  # decision 532/562: the owner's agent sees what the owner's window sees
        return None
    # Everybody else: that channel's own access layer only.
    person = PERSON.get(actor)
    if action == "terminal":
        return "deny"
    inside = present(actor, channel, state) and active
    if action == "list":
        return None if actor in ("owner_agent_for_A",) else "allow" if inside else "deny"
    if action not in (*READING, "write"):
        return None
    if actor.endswith("_agent") and action in ("tag", "live_open"):
        return None
    if actor == "owner_agent_for_A" and action in ("tag", "live_open"):
        return None
    have = grant(person, channel, state) if inside else None
    if actor.endswith("_agent") and not everybody_reads(channel, state):
        have = None
    if action == "write":
        return "allow" if have == "write" else "deny"
    return "allow" if have else "deny"


def area(actor, channel, state, action):
    if action in ("live_open", "terminal"):
        return "MC2 live/terminal"
    if action in ("list", "elsewhere", "own", "put_channels", "put_link", "ws_event") or state in ("off", "retagged", "moved", "deleted", "renamed"):
        return "MC3 team" if KIND[channel] != "private" or state == "converted" else "MC1 core"
    if actor in ("owner", "owner_window2") and KIND[channel] != "private":
        return "MC3 team"
    return "MC4 consumers/gate"


# --- the app ---------------------------------------------------------------------------------------------------------

def git(folder, *words):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *words], cwd=folder, check=True, capture_output=True)


def project(folder):
    (folder / "src").mkdir(parents=True)
    (folder / "a.txt").write_text("alpha needle\n")
    (folder / "src" / "b.py").write_text("print('needle')\n")
    git(folder, "init", "-q")
    (folder / "w.txt").write_text("written by the cases\n")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", "first")
    (folder / "a.txt").write_text("alpha needle changed\n")  # changes and diff have something to show


class Socket:
    """A window's WebSocket: what the server broadcasts."""
    def __init__(self):
        self.seen = []

    async def send_text(self, raw):
        self.seen.append(json.loads(raw))


def member_row(host, member):
    return host.one("SELECT members.*,channel,revision FROM members JOIN rooms ON room=rooms.id WHERE members.id=?", member)


class Matrix(unittest.IsolatedAsyncioTestCase):
    maxDiff = None

    async def asyncSetUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory(prefix="matrix-"))).resolve()
        self.base = base
        self.folder, self.moved = base / "Shop", base / "Shop moved"
        project(self.folder)
        shutil.copytree(self.folder, self.moved)
        data = base / "data"
        data.mkdir()
        self.instances = {AGENT: dict(identity_id=AGENT, epoch=1, state="active", label="Claude", name=AGENT, base=AGENT)}
        self.inst = self.instances[AGENT]
        self.socket = Socket()
        loop = asyncio.get_running_loop()
        self.enterContext(patch.multiple(
            state, sharing=None, store=MessageStore(str(data / "log")), ws_clients={self.socket}, _event_loop=loop,
            room_settings=dict(username=OWNER, channels=["general", "a", "b", "t", "jh"]),
            registry=Mock(get_all=lambda: self.instances, get_all_names=lambda: list(self.instances),
                          channel_upgrade_instances=lambda: []),
            agents=Mock(trigger=AsyncMock(), is_available=lambda name: True, get_status=lambda: {}),
            jobs=JobStore(str(data / "jobs.json")), rules=RuleStore(str(data / "rules.json")),
            desktop_key=WINDOW, session_token=TOKEN,
            config={"server": {"data_dir": str(data), "port": 8300}, "agents": {AGENT: {}}}))
        self.enterContext(patch.object(settings, "_save_settings", lambda: None))
        self.enterContext(patch.object(use, "_access", None))
        self.enterContext(patch.object(live_routes, "_live", None))
        self.enterContext(patch.object(bridge, "_authenticated_instance", return_value=self.inst))
        self.enterContext(patch.multiple(bridge, _work_context={}, _last_read_channel={}, _last_read_job_id={}))
        self.enterContext(patch.object(Path, "home", return_value=base))
        app = FastAPI()
        for r in (overview.routes, use.routes, live_routes.routes, job_copy.routes):
            app.include_router(r)
        self.http = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 4321)), base_url="http://127.0.0.1:8300",
            headers={"x-session-token": TOKEN}, timeout=60))
        # Hosted #t and #jh; this app joins #jh as a guest: that is the joined channel #j, whose host is "owner" there.
        self.host = host = sharing.current(create=True)
        self.addAsyncCleanup(sharing.shutdown)
        await host.start()
        self.enterContext(patch.object(host, "rate", lambda *a, **k: None))  # thousands of requests a minute here: no limit under test
        self.guest = g = Guest(base / "member", AsyncMock(), vault=Mock())
        self.enterContext(patch.object(shared, "guest", g))
        self.addAsyncCleanup(g.close)
        g.local = MemberAgents(g, lambda: self.instances, AsyncMock())
        await g.open()
        self.people = {}  # channel -> {"A": id, "B": id, "G": id, "H": id, "me": id}
        self.invites = {}
        for channel in ("t", "jh"):
            self.invites[channel] = host.invite(channel, InviteOptions(agents=[AGENT], uses=50))["invite"]
        url = self.invites["jh"]
        self.j = (await g.join(url, "Sanjay", [AGENT]))["channel"]["key"]
        await asyncio.wait_for(g.get(self.j).ready.wait(), 10)
        self.people["t"] = dict(me="owner", A=self.join("t", "Asha"), B=self.join("t", "Ben"), G=self.join("t", "Gita"))
        self.people["jh"] = dict(H="owner", A=self.join("jh", "Asha"), B=self.join("jh", "Ben"))
        await self.synced(self.j, 4)
        self.people[self.j] = dict(self.people["jh"], me=g.get(self.j).member_id)
        self.names = {"a": "a", "b": "b", "t": "t", "j": self.j}
        self.ask_permission("t")
        # In the joined channel A may ask the owner's agent too (the approval itself is not under test here).
        token = g.local.db.execute("SELECT token FROM chosen WHERE channel=? AND registration=?", (self.j, f"{AGENT}:1")).fetchone()
        if token:
            with g.local.db:
                g.local.db.execute("INSERT OR REPLACE INTO approved VALUES(?,?,?)", (token[0], self.people[self.j]["A"], "matrix"))
        # The workspace: made in #a with its folder, then tagged in all four.
        made = (await self.http.post("/api/workspaces?channel=a", json={"name": "Shop"})).json()
        workspaces.link(workspaces.directory(state.config), made["link_id"], self.folder)
        rows = (await self.http.get("/api/workspaces/own", headers=DESK))
        self.assertEqual(rows.status_code, 200, "GET /api/workspaces/own (MC1): " + rows.text[:300])
        self.own = next(r["own_id"] for r in rows.json()["workspaces"] if r["name"] == "Shop")
        self.where = self.folder

    def join(self, channel, name):
        code = self.invites[channel].split("/#")[1]
        return self.host.join(SimpleNamespace(invite=code, name=name, retry_key=None))["member_id"]

    async def synced(self, key, count):
        for _ in range(200):
            try:
                if len(self.guest.current(key).members) >= count:
                    return
            except Exception:
                pass
            await asyncio.sleep(.05)
        raise AssertionError(f"#{key} did not show {count} members")

    def ask_permission(self, channel):
        """Member A may ask the owner's agent in this hosted channel (for owner_agent_for_A)."""
        host = self.host
        room, agent = host.rooms[channel], host.policy.key_for(AGENT)
        member = self.people[channel]["A"]
        host.policy.request(dict(room=room, id=member, channel=channel), agent)
        request = host.policy.rows(member)[agent]["request"]
        host.policy.decide(channel, SimpleNamespace(id=request, allow=True))

    # --- states ---

    async def group(self):
        r = await self.http.get("/api/workspaces/own", headers=DESK)
        return next((w for w in r.json()["workspaces"] if w["own_id"] == self.own), {"own_id": self.own, "channels": []})

    async def tags(self):
        return [c["channel"] for c in (await self.group())["channels"] if not c["off"]]

    async def put_tags(self, wanted, strict=True):
        r = await self.http.put(f"/api/workspaces/own/{self.own}/channels", headers=DESK,
                                json={"channels": wanted, "previous": await self.tags()})
        if not strict and r.status_code == 409 and r.json().get("problems"):
            return  # nothing could be added: the channels that can't be tagged fail in their own cases
        if r.status_code != 200 or strict and r.json().get("problems"):
            said = r.json().get("problems") if r.status_code == 200 else r.text[:300]
            raise Setup(f"PUT channels {wanted}: {r.status_code} {said}")

    async def row(self, channel):
        r = await self.http.get("/api/workspaces?channel=" + channel)
        if r.status_code != 200:
            raise Setup(f"GET /api/workspaces?channel={channel}: {r.status_code} {r.text[:200]}")
        rows = r.json()["workspaces"]
        return next((w for w in rows if w["name"] == "Shop"), None)

    async def answer(self, channel, person, rights):
        row = await self.row(channel)
        if not row:
            raise Setup(f"no workspace row in #{channel}")
        member = self.people[channel][person]
        full = dict(read=True, create=True, modify=True, delete=True, review="end", exceptions=[])
        body = dict(channel=channel, workspace=row["id"], member=member,
                    rights=None if rights is None else dict(full, review="full") if rights == "write" else dict(full, create=False, modify=False, delete=False))
        r = await self.http.post("/api/workspace-use/answer", headers=DESK, json=dict(body, ack_full=rights == "write"))
        if r.status_code != 200:
            raise Setup(f"grant {person} {rights} in #{channel}: {r.status_code} {r.text[:200]}")

    async def link_to(self, folder):
        token = workspaces.pick(workspaces.directory(state.config), str(folder))["pick"]
        r = await self.http.put(f"/api/workspaces/own/{self.own}/link", headers=DESK, json={"folder": token})
        if r.status_code != 200:
            raise Setup(f"PUT link: {r.status_code} {r.text[:200]}")
        self.where = folder

    async def baseline(self, live_channels):
        """Tagged in every live channel, its first folder, nobody granted anywhere."""
        live = live_routes.live()  # what was typed is saved first, then undone
        for file in list(live.files.values()):
            if getattr(file, "first", None):
                await live.save(file)
            file.open.clear()
        live.files.clear()
        live.by_path.clear()
        for folder in (self.folder, self.moved):  # what the writes of the last state left
            git(folder, "checkout", "-q", "--", "w.txt")
            git(folder, "clean", "-fdq")
        if self.where != self.folder:
            await self.link_to(self.folder)
        await self.put_tags(live_channels, strict=False)  # a channel that can't be tagged fails in its own cases
        tagged = await self.tags()
        for channel in live_channels:
            if channel not in self.people or channel not in tagged:
                continue
            for person in ("A", "B", "G", "H"):  # H, the host of the joined channel, is "owner" there
                if person in self.people[channel]:
                    await self.answer(channel, person, None)

    async def make(self, channel, state_):
        """Puts #channel into the state. -> the name to use for it now."""
        name = self.names[channel]
        teams = [c for c in (self.names["t"], self.names["j"]) if c in self.people]
        if state_ == "off":
            await self.put_tags([c for c in await self.tags() if c != name])
        elif state_ == "retagged":
            if name in self.people:
                await self.answer(name, "A", "write")
            await self.put_tags([c for c in await self.tags() if c != name])
            await self.put_tags([*await self.tags(), name])
        elif state_ in ("granted_read", "granted_write", "renamed"):
            if name in self.people:
                await self.answer(name, "A", "write" if state_ == "granted_write" else "read")
            other = self.names[OTHER[channel]]
            if other in self.people and other in await self.tags():
                await self.answer(other, "B", "write")
            if state_ == "renamed":
                name = await self.rename(channel)
        elif state_ == "granted_all":
            if name in self.people:
                for person in self.people[name]:
                    if person != "me":  # the host of a joined channel too
                        await self.answer(name, person, "write" if person == "A" else "read")
        elif state_ == "revoked":
            if name in self.people:
                await self.answer(name, "A", "write")
                await self.answer(name, "A", None)
        elif state_ == "moved":
            if name in self.people:
                await self.answer(name, "A", "write")
            await self.link_to(self.moved)
        elif state_ == "converted":
            if KIND[channel] == "private":
                self.invites[name] = self.host.invite(name, InviteOptions(agents=[AGENT], uses=50))["invite"]
                self.people[name] = dict(me="owner", A=self.join(name, "Asha"), B=self.join(name, "Ben"), G=self.join(name, "Gita"))
                self.ask_permission(name)
        elif state_ == "deleted":
            await self.delete(channel)
        del teams
        return name

    async def rename(self, channel):
        old = self.names[channel]
        if channel == "j":  # the host renames its channel; the key here stays
            channel_ops.change_name("jh", "jh2")
            await asyncio.sleep(.5)
            return old
        new = old + "2"
        channel_ops.change_name(old, new)
        self.names[channel] = new
        if old in self.people:
            self.people[new] = self.people.pop(old)
            self.invites[new] = self.invites.pop(old, None)
        return new

    async def delete(self, channel):
        name = self.names[channel]
        host_name = {"j": "jh2" if "jh2" in state.room_settings["channels"] else "jh"}.get(channel, name)
        state.room_settings["channels"].remove(host_name)
        channel_ops.delete(host_name)
        if channel == "j":
            for _ in range(300):
                try:
                    self.guest.current(self.j)
                except Exception:
                    break
                await asyncio.sleep(.05)
            else:
                print(f"\nNOTE: 15 s after the host deleted #jh this app still has the joined channel #{self.j}")
            # One refusal of the host is believed only after guest.SURE seconds (a wrong refusal must not end a membership):
            # until then the app answers 502. Ask until it is sure, as the page does when it tries again.
            for _ in range(60):
                r = await self.http.get("/api/workspaces?channel=" + self.j)
                if r.status_code not in (502, 503):
                    break
                await asyncio.sleep(.25)

    # --- the actors' paths ---

    async def message(self, channel, person, text, shared=False):
        """A message of this person in the channel: what for_message names. -> its number here, or with `shared` as the
        other members' apps know it (a member's agent names that one in its letters)."""
        member = self.people.get(channel, {}).get(person)
        if not member or member != "owner" and not member_row(self.host, member):
            raise Gone(f"#{channel} has no {person} any more")
        text += f" ({uuid.uuid4().hex[:8]})"  # each case its own message
        if f"/{AGENT}" in text or text.startswith(f"@{AGENT}") and person == "me":
            # The app wakes its agent for this message and notes for whom (mention_watch -> workspace_use.served).
            mine = self.people[channel]["me"]
            use.served(AGENT, channel, member, own=member == mine)
        if member == "owner":
            room = self.host.rooms.get(channel)
            return state.store.add(OWNER, text, channel=channel,
                                   sharing=dict(shared_channel_id=room, member_id="owner") if room else None)["id"]
        host_channel = {self.j: "jh2" if "jh2" in state.room_settings["channels"] else "jh"}.get(channel, channel)
        sent = self.host.send(member_row(self.host, member), SimpleNamespace(
            text=text, file_ids=[], client_id=uuid.uuid4().hex, reply_to=None, agent_id=None, refs=None))
        number = sent["message"]["id"]
        if channel != self.j:
            return number if shared else self.host.own_number(host_channel, number) or number
        for _ in range(100):  # the guest's copy
            messages = self.guest.current(self.j).messages
            for i, m in messages.items():
                if m.get("text") == text:
                    return i
            await asyncio.sleep(.05)
        raise Setup("the joined channel did not get the message")

    async def letter(self, channel, member, kind, body):
        """A letter of a member to this app, as Access.collect fetches it. -> the reply, or None."""
        acc = use.access()
        try:
            room = use.who(channel)[0]
        except HTTPException as error:
            return {"error": f"{error.status_code} {error.detail}"}
        seen = acc.db.execute("SELECT number FROM seen WHERE room=?", (room,)).fetchone()
        number = (seen[0] if seen else 0) + 1
        replies, real = [], acc.execute

        async def execute(ch, method, path, data=None, **more):
            if path == "letters" and method == "GET":
                return [{"id": number, "from": member, "kind": kind, "body": body}] if data.get("after", 0) < number else []
            if path == "letters" and method == "POST":
                replies.append(data)
                return {"id": 1}
            return await real(ch, method, path, data, **more)
        with patch.object(acc, "execute", execute):
            try:
                await acc.collect(channel)
            except HTTPException as error:
                return {"error": f"{error.status_code} {error.detail}"}
        mine = [r["body"] for r in replies if r.get("to") == member and r.get("kind") == "reply"]
        return mine[-1] if mine else None

    async def quick(self, channel, member, op, data):
        """A quick message of a member's editor, as Live.came gets it. -> the reply, or None."""
        live = live_routes.live()
        replies = []

        async def send(ch, to, body):
            replies.append((to, body))
        with patch.object(live, "send", send):
            await live.came(channel, member, {"live": op, "ref": uuid.uuid4().hex[:12], "data": data})
        mine = [b for to, b in replies if to == member and b.get("live") == "reply"]
        return mine[-1] if mine else None

    async def tool(self, channel, action, workspace, for_message=0, **more):
        return await bridge.chat_workspace(action, channel, workspace, for_message=for_message, **more)

    async def terminal_open(self, channel, workspace, owner, window):
        sent = []
        cookies = {sharing.gate.COOKIE: sharing.gate.cookie_value(WINDOW)} if window else {}
        class Fake:  # the WebSocket of a terminal tab
            client = SimpleNamespace(host="127.0.0.1")
            headers = {"host": "127.0.0.1:8300", "origin": "http://127.0.0.1:8300"}
            scope = {"subprotocols": ["wingsdesk", "session." + TOKEN]}
            headers["sec-websocket-protocol"] = "wingsdesk, session." + TOKEN
            query_params = dict(channel=channel, workspace=workspace, owner=owner)
            accept, close = AsyncMock(), AsyncMock()

            async def send_json(self, m):
                sent.append(m)
        fake = Fake()
        fake.cookies = cookies

        async def run(ws, folder, *more):
            await ws.send_json({"type": "output", "data": str(folder)})
        with patch.object(terminal, "run", run):
            await terminal.workspace_terminal(fake)
        if not sent:
            return "deny", "closed before accepting"
        return ("allow" if sent[0]["type"] == "output" else "deny"), str(sent[0])[:160]

    # --- one case ---

    async def act(self, actor, channel, name, state_, action, ctx):
        """-> ("allow" | "deny" | "error: ...", detail)"""
        try:
            return await self.act_(actor, channel, name, state_, action, ctx)
        except Gone as gone:  # the message that would ask can't be written: nobody can ask
            return "deny", str(gone)

    async def act_(self, actor, channel, name, state_, action, ctx):
        row = ctx["row"]
        wid = row["id"] if row else ctx["wid"]
        people = self.people.get(name, {})
        headers = DESK if actor == "owner" else {}
        ok = lambda r, test=True: ("allow" if r.status_code == 200 and test else "deny" if r.status_code < 500 else f"error: {r.status_code}", f"{r.status_code} {r.text[:160]}")
        if actor in ("owner", "owner_window2"):
            if action == "list":
                r = await self.http.get("/api/workspaces?channel=" + name, headers=headers)
                return ok(r, r.status_code == 200 and any(w["name"] == "Shop" and w.get("linked") for w in r.json()["workspaces"]))
            if action == "elsewhere":
                r = await self.http.get("/api/workspaces/elsewhere?channel=" + name, headers=headers)
                # only the own copy: #jh is hosted by this same test app, its catalog row of the joined copy has no folder here
                return ok(r, r.status_code == 200 and any(w["name"] == "Shop" and w.get("linked") for w in r.json()["workspaces"]))
            if action == "own":
                return ok(await self.http.get("/api/workspaces/own", headers=headers))
            if action == "tag":
                r = await self.http.get(f"/api/tags?channel={name}&q=a.txt&workspace={wid}", headers=headers)
                return ok(r, r.status_code == 200 and "a.txt" in r.text)
            live = lambda op, **b: self.http.post("/api/workspace-use/live/" + op, headers=headers,
                                                   json=dict(channel=name, owner="me", workspace=wid, **b))
            if action == "search":
                r = await live("search", words="needle")
                return ok(r, r.status_code == 200 and "a.txt" in r.text)
            if action == "find":
                r = await live("files", find="a.t")
                return ok(r, r.status_code == 200 and "a.txt" in r.text)
            if action in ("read", "live_open", "write"):
                client = uuid.uuid4().hex[:16]
                r = await live("open", path="w.txt" if action == "write" else "a.txt", client=client)
                good = r.status_code == 200 and ("needle" in r.json().get("text", "") or action == "write" and "written" in r.json().get("text", ""))
                if action != "write" or not good:
                    if good:
                        await self.http.post("/api/workspace-use/live/leave", headers=headers, json=dict(channel=name, doc=r.json()["doc"], client=client))
                    return ok(r, good)
                doc, version, text = r.json()["doc"], r.json()["version"], r.json()["text"]
                units = len(text.encode("utf-16-le")) // 2
                p = await self.http.post("/api/workspace-use/live/push", headers=headers, json=dict(
                    channel=name, doc=doc, client=client, version=version, updates=[{"id": uuid.uuid4().hex[:16], "changes": [[0, "x"], units]}]))
                await self.http.post("/api/workspace-use/live/leave", headers=headers, json=dict(channel=name, doc=doc, client=client))
                return ok(p, p.status_code == 200 and "gone" not in p.text)
            if action in ("changes", "diff"):
                q = f"/api/changes?workspace={wid}&channel={name}" + ("" if action == "changes" else "&path=a.txt")
                r = await self.http.get(q, headers=headers)
                return ok(r, r.status_code == 200 and "a.txt" in r.text)
            if action == "terminal":
                return await self.terminal_open(name, wid, "me", actor == "owner")
            if action == "job_copy":
                job = state.jobs.create("copy job", "task", name, OWNER)
                r = await self.http.get(f"/api/jobs/{job['id']}/copy/size?workspace={wid}", headers=headers)
                return ok(r)
            if action == "review_export":
                if not ctx.get("review"):
                    return "deny", "no review could be made: " + str(ctx.get("review_error"))
                return ok(await self.http.get(f"/api/reviews/{ctx['review']}/export", headers=headers))
            if action == "put_channels":
                current = await self.tags()
                return ok(await self.http.put(f"/api/workspaces/own/{self.own}/channels", headers=headers,
                                              json={"channels": current, "previous": current}))
            if action == "put_link":
                token = workspaces.pick(workspaces.directory(state.config), str(self.where))["pick"]
                return ok(await self.http.put(f"/api/workspaces/own/{self.own}/link", headers=headers, json={"folder": token}))
            if action == "ws_event":
                return ("allow" if ctx["event"] else "deny"), "events after a folder change: " + str(ctx["events"])[:160]
        if actor == "owner_agent":
            me = OWNER if name not in self.people or name == "jh" else OWNER
            if name == self.j:
                me = "Sanjay"
            if action == "terminal":
                said = await self.tool(name, "terminal", f"{me}/Shop")
                return ("deny" if said.startswith("Error") else "allow"), said[:160]
            words = dict(list={}, search=dict(words="needle"), find=dict(words="a.t"), read=dict(path="a.txt"),
                         changes={}, diff=dict(path="a.txt"),
                         write=dict(files=[dict(path=f"new-{uuid.uuid4().hex[:8]}.txt", op="create", version="", text="x\n")], note="test"))[action]
            asked = await self.message(name, "me", f"@{AGENT} please {action} in Shop")  # its own user's current request
            said = await self.tool(name, TOOL.get(action, action), f"{me}/Shop", asked, **words)
            good = not said.startswith("Error") and (action != "list" or "Shop" in said)
            return ("allow" if good else "deny"), said[:160]
        if actor == "owner_agent_unasked":
            me = "Sanjay" if name == self.j else OWNER
            words = dict(search=dict(words="needle"), find=dict(words="a.t"), read=dict(path="a.txt"), changes={}, diff=dict(path="a.txt"),
                         write=dict(files=[dict(path=f"new-{uuid.uuid4().hex[:8]}.txt", op="create", version="", text="x\n")], note="test"))[action]
            said = await self.tool(name, TOOL.get(action, action), f"{me}/Shop", 0, **words)
            return ("deny" if said.startswith("Error") else "allow"), said[:160]
        if actor == "owner_agent_for_A":
            if "A" not in people:
                return "deny", "A is not in this channel"
            me = "Sanjay" if name == self.j else OWNER
            asked = await self.message(name, "A", f"@{me}/{AGENT} please {action} in Shop")
            if action == "terminal":
                said = await self.tool(name, "terminal", f"{me}/Shop", asked)
                return ("deny" if said.startswith("Error") else "allow"), said[:160]
            words = dict(search=dict(words="needle"), find=dict(words="a.t"), read=dict(path="a.txt"), changes={}, diff=dict(path="a.txt"),
                         write=dict(files=[dict(path=f"new-{uuid.uuid4().hex[:8]}.txt", op="create", version="", text="x\n")], note="test"))[action]
            said = await self.tool(name, TOOL.get(action, action), f"{me}/Shop", asked, **words)
            return ("deny" if said.startswith("Error") else "allow"), said[:160]
        # members, their agents, the guest, the host, a stranger
        member = people.get(PERSON.get(actor)) if actor != "nonmember" else "f" * 32
        if member is None:
            member = "e" * 32  # not in this channel at all
        if action == "terminal":
            return await self.terminal_open(name, wid, member, False)
        if action == "list":
            try:
                rows = await workspaces.entries(name)
                visible = member in use.whose(name)[2] and any(w["name"] == "Shop" for w in rows)
            except HTTPException as error:
                return "deny", f"{error.status_code} {error.detail}"
            return ("allow" if visible else "deny"), str([w["name"] for w in rows])[:160]
        agent = actor.endswith("_agent")
        extra = {}
        if agent:
            if member not in people.values():
                return "deny", "not in channel"
            number = await self.message(name, PERSON[actor], f"@{AGENT} please {action} in Suraj's Shop", shared=True)
            extra = dict(agent=AGENT, message=number)
        prefix = "asked" if agent else ""
        if action in ("tag", "live_open"):
            if action == "tag":
                reply = await self.quick(name, member, "files", dict(workspace=wid, path="a.txt"))
                good = bool(reply) and bool((reply.get("data") or {}).get("files"))
            else:
                client = uuid.uuid4().hex[:16]
                reply = await self.quick(name, member, "open", dict(workspace=wid, path="a.txt", client=client))
                good = bool(reply) and "data" in reply and "needle" in reply["data"].get("text", "")
                if good:
                    await self.quick(name, member, "leave", dict(doc=reply["data"]["doc"], client=client))
            return ("allow" if good else "deny"), str(reply)[:160]
        body = dict(workspace=wid, ref=uuid.uuid4().hex, **extra)
        kind, more = dict(search=("files", dict(what="search", words="needle")), find=("files", dict(what="find", words="a.t")),
                          read=("read", dict(path="a.txt")), changes=("files", dict(what="changes")),
                          diff=("read", dict(path="a.txt", want="changes", side="all")),
                          write=("change", dict(files=[dict(path=f"new-{uuid.uuid4().hex[:8]}.txt", op="create", version="", text="x\n")], note="t")))[action]
        reply = await self.letter(name, member, prefix + kind, dict(body, **more))
        good = bool(reply) and "data" in reply and "error" not in reply
        if good and action == "write":
            good = reply["data"].get("status") in ("applied", "pending")
        return ("allow" if good else "deny"), str(reply)[:160]

    async def context(self, name, state_):
        """What the cases of one (channel, state) share: the row, a review, the events after a folder change."""
        ctx = {"row": None, "wid": None, "review": None}
        try:
            ctx["row"] = await self.row(name)
        except Exception as error:
            ctx["row_error"] = repr(error)
        group = await self.group()
        ids = [c["id"] for c in group["channels"] if c["channel"] == name]
        ctx["wid"] = (ctx["row"] or {}).get("id") or (ids[0] if ids else "0" * 32)
        return ctx

    async def review_for(self, name, ctx):
        from wingsdesk.server import reviews
        try:
            row = ctx["row"]
            ctx["review"] = await asyncio.to_thread(reviews.create, state.config, self.instances, AGENT, name, "Look", "p", "f",
                                                    [], [], [], workspace=row)
        except Exception as error:
            ctx["review_error"] = repr(error)[:160]

    async def events_after_move(self, name, ctx):
        await asyncio.sleep(.6)  # what the state's own changes broadcast (a quarter of a second later) is not counted
        self.socket.seen.clear()
        try:
            await self.link_to(self.where)
        except Exception as error:
            ctx["events"] = repr(error)
            ctx["event"] = False
            return
        await asyncio.sleep(.6)  # a burst reaches the windows as one message after a quarter of a second
        ctx["events"] = [e for e in self.socket.seen if e.get("type") == "workspaces"]
        ctx["event"] = any(e.get("channel") == name or name in (e.get("channels") or ()) for e in ctx["events"])

    # --- the run ---

    async def test_access_matrix(self):
        chosen = [c for c in os.environ.get("WD_MATRIX_CHANNELS", ",".join(CHANNELS)).split(",") if c]
        states = [s for s in os.environ.get("WD_MATRIX_STATES", ",".join(STATES)).split(",") if s]
        results, mismatches, skipped = [], [], Counter()
        last = ("renamed", "converted", "deleted")  # these change the channel for good: after all the others
        order = [(c, s) for s in states if s not in last for c in chosen] + [(c, s) for c in chosen for s in states if s in last]
        for channel, state_ in order:
            if True:
                live_channels = [self.names[c] for c in CHANNELS if self.names[c] is not None]
                try:
                    await self.baseline(live_channels)
                    review_ctx = {"row": await self.row(self.names[channel])}
                    if review_ctx["row"]:
                        await self.review_for(self.names[channel], review_ctx)
                    name = await self.make(channel, state_)
                    ctx = await self.context(name, state_)
                    ctx.update(review=review_ctx.get("review"), review_error=review_ctx.get("review_error"))
                    await self.events_after_move(name, ctx)
                except Exception as error:
                    for actor in ACTORS:
                        for action in ACTIONS:
                            want = expected(actor, channel, state_, action)
                            if want:
                                mismatches.append((actor, channel, state_, action, want, "setup", repr(error)[:200]))
                    if state_ == "deleted":
                        self.names[channel] = None
                    continue
                for actor, action in [(c, a) for writes in (False, True) for c in ACTORS for a in ACTIONS if (a == "write") == writes]:
                    if True:  # writes last: they change the folder that a review looks at
                        want = expected(actor, channel, state_, action)
                        if want is None:
                            skipped[actor] += 1
                            continue
                        try:
                            got, detail = await asyncio.wait_for(self.act(actor, channel, name, state_, action, ctx), 60)
                        except Exception as error:
                            got, detail = f"error: {type(error).__name__}", repr(error)[:200]
                            if os.environ.get("WD_MATRIX_TRACE"):
                                import traceback
                                detail += " @ " + " <- ".join(f"{Path(f.filename).name}:{f.lineno}" for f in traceback.extract_tb(error.__traceback__)[-4:])
                        results.append((actor, channel, state_, action, want, got))
                        if got != want:
                            mismatches.append((actor, channel, state_, action, want, got, detail))
                if state_ == "deleted":
                    self.names[channel] = None
                elif state_ == "renamed" and channel != "j":
                    pass  # the new name stays; the next states use it
        self.report(results, mismatches, skipped)
        if mismatches:
            self.fail(f"{len(mismatches)} of {len(results) + len([m for m in mismatches if m[5] == 'setup'])} cases differ from the owner's rules; see the table above")

    async def test_access_ends_during_a_running_request(self):
        """Revoke or untag while a search, find or read is running: nothing may come back after access ended."""
        from wingsdesk.server.workspace_gate import Gate
        loop, rows = asyncio.get_running_loop(), []
        name = self.names["t"]
        for trigger in ("revoke", "untag"):
            for path, gate_name in (("A search", "search"), ("A find", "find"), ("A read", "read"), ("A live search", "search"),
                                    ("A_agent search", "search"), ("A_agent find", "find"),
                                    ("owner_agent_for_A search", "search"), ("owner_agent_for_A find", "find")):
                case = (trigger, path)
                try:
                    await self.baseline([self.names[c] for c in CHANNELS])
                    if name not in await self.tags():
                        raise Setup(f"#{name} can't be tagged")
                    for person in self.people[name]:
                        if person != "me":
                            await self.answer(name, person, "write" if person == "A" else "read")
                    row = await self.row(name)
                except Exception as error:
                    rows.append((*case, "allowed to run", "setup", repr(error)[:200]))
                    continue
                ended = []

                def end():
                    if trigger == "revoke":
                        return self.answer(name, "A", None)
                    return self.put_tags([c for c in CHANNELS_NOW(self) if c != name])
                # The access ends while the files are being read: just before the gate's own last look (Gate._recheck,
                # MC17), or, in a gate without one, right after the read.
                hook = "_recheck" if hasattr(Gate, "_recheck") else gate_name
                real = getattr(Gate, hook)

                def slow(gate, *args, _real=real, _hook=hook, **kwargs):
                    if _hook == "_recheck" and not ended:
                        ended.append(asyncio.run_coroutine_threadsafe(end(), loop).result(30))
                    found = _real(gate, *args, **kwargs)
                    if not ended:
                        ended.append(asyncio.run_coroutine_threadsafe(end(), loop).result(30))
                    return found
                with patch.object(Gate, hook, slow):
                    words = {"search": dict(words="needle"), "find": dict(words="a.t"), "read": dict(path="a.txt")}[gate_name]
                    member = self.people[name]["A"]
                    try:
                        if path.startswith("owner_agent_for_A"):
                            asked = await self.message(name, "A", f"@{OWNER}/{AGENT} please {gate_name} in Shop")
                            said = await self.tool(name, gate_name, f"{OWNER}/Shop", asked, **words)
                            got = "deny" if said.startswith("Error") else "allow"
                        elif path == "A live search":
                            reply = await self.quick(name, member, "search", dict(workspace=row["id"], words="needle"))
                            got, said = ("allow" if reply and "data" in reply else "deny"), str(reply)
                        else:
                            extra = {}
                            if path.startswith("A_agent"):
                                extra = dict(agent=AGENT, message=await self.message(name, "A", f"@{AGENT} please {gate_name}", shared=True))
                            kind, more = {"search": ("files", dict(what="search", words="needle")), "find": ("files", dict(what="find", words="a.t")),
                                          "read": ("read", dict(path="a.txt"))}[gate_name]
                            reply = await self.letter(name, member, ("asked" if extra else "") + kind, dict(workspace=row["id"], ref=uuid.uuid4().hex, **extra, **more))
                            got, said = ("allow" if reply and "data" in reply else "deny"), str(reply)
                    except Exception as error:
                        got, said = f"error: {type(error).__name__}", repr(error)
                if not ended:
                    rows.append((*case, "deny", "not reached", said[:200]))
                elif got != "deny":
                    rows.append((*case, "deny", got, said[:200]))
        text = "\nIN-FLIGHT: " + (f"{len(rows)} of 16 cases returned a result after access ended or did not run" if rows else "16 of 16 ok")
        for r in rows:
            text += "\n" + " | ".join(map(str, (*r[:4], "MC4 consumers/gate" if r[3] != "setup" else "MC3 team", r[4])))
        print(text)
        if os.environ.get("WD_MATRIX_OUT"):
            with open(os.environ["WD_MATRIX_OUT"] + ".inflight", "w") as f:
                f.write(text + "\n")
        if rows:
            self.fail(text)

    def report(self, results, mismatches, skipped):
        lines = [f"\nACCESS MATRIX: {len(results)} cases run, {len(mismatches)} mismatches (setup failures included), "
                 f"{sum(skipped.values())} without a path"]
        grid = defaultdict(Counter)
        for actor, channel, state_, action, want, got in results:
            grid[(actor, action)]["ok" if want == got else "bad"] += 1
        lines.append("actor \\ action".ljust(20) + "".join(a[:9].rjust(10) for a in ACTIONS))
        for actor in ACTORS:
            cells = []
            for action in ACTIONS:
                c = grid.get((actor, action))
                cells.append(("-" if not c else f"{c['ok']}/{c['ok'] + c['bad']}").rjust(10))
            lines.append(actor.ljust(20) + "".join(cells))
        by_area = Counter(area(*m[:4]) for m in mismatches)
        lines.append("mismatches by area: " + ", ".join(f"{k}: {v}" for k, v in sorted(by_area.items())))
        blocked = defaultdict(list)
        for m in mismatches:
            if m[5] == "setup":
                blocked[(m[1], m[2], m[6])].append(m)
        for (channel, state_, why), rows in blocked.items():
            lines.append(f"SETUP #{channel} {state_}: {len(rows)} cases not run ({area(rows[0][0], channel, state_, 'list')}): {why}")
        lines.append("actor | channel | state | action | expected | actual | area | detail")
        for m in mismatches:
            if m[5] != "setup":
                lines.append(" | ".join(map(str, (*m[:6], area(*m[:4]), m[6]))))
        text = "\n".join(lines)
        print(text)
        out = os.environ.get("WD_MATRIX_OUT")
        if out:
            Path(out).write_text(text + "\n")


class Setup(Exception):
    pass


class Gone(Exception):
    pass


def CHANNELS_NOW(test):
    return [test.names[c] for c in CHANNELS if test.names[c]]


if __name__ == "__main__":
    unittest.main()
