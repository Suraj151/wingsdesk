"""Channel memberships and text-only guest transport. Runs on the desktop event loop."""
import asyncio
import base64
import hmac
import itertools
import json
from contextlib import closing, contextmanager
from hashlib import sha256
import logging
import math
from pathlib import Path
import re
import secrets
from collections import deque
import socket
import sqlite3
import time
from types import MappingProxyType
from typing import Annotated

from fastapi import FastAPI, UploadFile, Form, HTTPException, Path as PathNumber, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from typing import Annotated
from pydantic import Field, PrivateAttr
import uvicorn

from wingsdesk.server.calm_server import Calm

from wingsdesk.message_limits import MESSAGE_BYTES, MESSAGE_CHARS
from wingsdesk.usernames import NAME, WORDS, agent_names, normalized, numbered_agent
from wingsdesk.server import once, refs
from wingsdesk.card_answer import card_answer
from wingsdesk.team.service import Body, Join
from wingsdesk.sharing.files import Files
from wingsdesk.sharing.lan import TELL, Lan
from wingsdesk.sharing import letters, network, quick, safe_db, teamwork
from wingsdesk.sharing.work import GUEST_JOB, Actor, HostedChannel
from wingsdesk.sharing.agent_policy import AgentPolicy
from wingsdesk.sharing.channel_agents import ChannelAgents
from wingsdesk.sharing.avatars import clean_png, picture, revision


from wingsdesk.sharing.live import Signal, agent_states, clean, clock, member_states
from wingsdesk.sharing.relay import Relay, Publish, Answer, Undelivered, targeted
from wingsdesk.sharing.safe_db import make_tables, sound

log = logging.getLogger(__name__)


CARDS, CHOICES, CARD_BYTES = 40, 50, 256 * 1024  # the newest questions that a co-owner gets with their buttons, and as many answered
# ones; more choices or text in all than that would be too large for the reply, and are read as text
TOLD = ("chat", "decision", "system", "session_start", "session_end")  # the kinds of messages the members get; the last three as a grey line

class Message(Body):
    agent_id: str | None = Field(default=None, max_length=128)
    client_id: str = Field(min_length=1, max_length=128)
    text: str = Field(default="", max_length=MESSAGE_CHARS)
    reply_to: int | None = Field(default=None, ge=1, le=2**63-1)
    file_ids: list[Annotated[str, Field(min_length=1, max_length=128)]] = Field(default_factory=list, max_length=20)
    refs: list[dict] = Field(default_factory=list, max_length=refs.MOST)


class Reaction(Body):
    id: int = Field(ge=1, le=2**53)
    emoji: str = Field(default="", max_length=16)


class InviteOptions(Body):
    agents: list[str] | None = Field(default=None, max_length=128)
    uses: int = Field(default=1, ge=1, le=50, strict=True)
    expires_in: int = Field(default=900, ge=60, le=86400, strict=True)
    client_id: str | None = Field(default=None, min_length=32, max_length=once.LONGEST)
    _by: str | None = PrivateAttr(default=None)  # the Full system access of the co-owner who makes it: it ends with that one


class ChannelJoin(Join):
    retry_key: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Preview(Body):
    invite: str = Field(min_length=1, max_length=128)


def digest(value):
    return sha256(value.encode()).digest()


LINGERING = set()  # listeners whose port is closed and whose requests are answered, still ending in the background


class Listener(Calm):
    # The outer desktop server owns process signals.
    def install_signal_handlers(self):
        pass

    @contextmanager
    def capture_signals(self):
        yield

    def run_on(self, sockets):
        task = asyncio.create_task(self.serve(sockets=sockets))
        task.add_done_callback(lambda done: done.cancelled() or done.exception())  # it may end unwatched (`stop`)
        return task

    async def stop(self, task):
        """Until the port is closed and every request is answered. uvicorn also waits, up to its graceful timeout, for
        connections whose TLS handshake never finished (a port scan, a computer that went away): they carry no request,
        so they end in the background, or at closing (`end_lingering`). Such a connection that finishes its handshake
        later reaches an app whose routes and names no longer match it, or the new listener's app on the same port."""
        self.should_exit = True
        while not task.done():
            live, servers = self.server_state, getattr(self, "servers", None)
            if servers and not any(s.is_serving() for s in servers) and not live.connections and not live.tasks:
                LINGERING.add(task)
                task.add_done_callback(LINGERING.discard)
                return
            await asyncio.sleep(.02)
        # Stopped before it had started (uvicorn then skips its shutdown): its ports are closed here, or the event loop
        # would keep watching their sockets, and a later listener on the same file number would never hear anything.
        for server in getattr(self, "servers", ()):
            server.close()


async def end_lingering():
    """At closing. What still ends in the background only waits for connections without a request: it is ended now."""
    loop = asyncio.get_running_loop()
    LINGERING.difference_update([task for task in LINGERING if task.get_loop().is_closed()])   # tests: one loop after another
    tasks = [task for task in LINGERING if task.get_loop() is loop]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


class Host:
    def __init__(self, directory, store, settings, agents, config=None, running=lambda: [],
                 instances=dict, changed=lambda channel: None, previous=None):
        self.profile = Path(directory) / "profile" / "avatar.png"
        self.store, self.settings, self.agents = store, settings, agents
        self.running = running  # names to show for the owner's running agents; showing one gives nobody access to it
        self.server = self.task = None
        self.ready = asyncio.Lock()
        self.became_shared = lambda channel, room: None  # what the private channel had goes along
        self.reaction_came = lambda channel, number, reactions: None  # a member reacted: the owner's pages show it
        self.events = {}
        self.presence_versions = {}
        self.messages = {}
        path = Path(directory) / "channel-sharing.sqlite3"
        self.db_path = path
        self.db = sqlite3.connect(sound(path, "team channels"))
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        # Write-ahead log, as workspaces.sqlite3 (workspaces.wal): an action in a team channel commits here two to four
        # times, and with the rollback journal each commit synced the journal and the file. synchronous stays FULL: a
        # commit is on the disk when it returns. The side files -wal and -shm belong to it (safe_db.sound checks them).
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError as error:  # read-only, or locked by another program: it works as before
            log.warning("channel-sharing.sqlite3 stays without a write-ahead log: %s", error)
        make_tables(self.db, """
            CREATE TABLE IF NOT EXISTS rooms(
                id TEXT PRIMARY KEY, channel TEXT UNIQUE, shared_from INTEGER, revision INTEGER DEFAULT 1);
            CREATE TABLE IF NOT EXISTS invites(
                hash BLOB PRIMARY KEY, public_id TEXT UNIQUE, room TEXT REFERENCES rooms ON DELETE CASCADE,
                expires INTEGER, uses INTEGER);
            -- The key for invite_secret(), and the hashes it made: a late repeat must not open an invite that is over.
            -- They stay for good, 32 bytes for each invite the owner makes.
            CREATE TABLE IF NOT EXISTS invite_key(key BLOB NOT NULL);
            CREATE TABLE IF NOT EXISTS invite_made(hash BLOB PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS members(
                id TEXT PRIMARY KEY, room TEXT REFERENCES rooms ON DELETE CASCADE,
                name TEXT, hash BLOB UNIQUE);
            CREATE TABLE IF NOT EXISTS joined_with(
                member TEXT PRIMARY KEY REFERENCES members(id) ON DELETE CASCADE, invite TEXT);
            CREATE TABLE IF NOT EXISTS feed(
                id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT REFERENCES rooms ON DELETE CASCADE,
                uid TEXT UNIQUE, member TEXT, client TEXT, removed INTEGER,
                UNIQUE(room,member,client));
            CREATE INDEX IF NOT EXISTS feed_removed ON feed(room, removed) WHERE removed IS NOT NULL;
            CREATE TABLE IF NOT EXISTS reacted(
                feed INTEGER PRIMARY KEY REFERENCES feed(id) ON DELETE CASCADE, room TEXT, revision INTEGER);
            CREATE TABLE IF NOT EXISTS avatars(
                member TEXT PRIMARY KEY REFERENCES members(id) ON DELETE CASCADE,
                png BLOB NOT NULL, rev TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS listener(port INTEGER);
            CREATE TABLE IF NOT EXISTS ended(
                hash BLOB PRIMARY KEY, deleted INTEGER, lan INTEGER, at REAL, told INTEGER DEFAULT 0);
        """)
        with self.db:
            self.db.execute("DELETE FROM ended WHERE at<?", (time.time() - TELL,))
        from .discussions import Discussions
        self.discussions = Discussions(self)
        self.discussion_limits = lambda channel: (100, False)
        self.relay = Relay(self)
        self.letters = letters.Letters(self.db)
        self.team = teamwork.TeamWork(self.db)
        self.work_root=Path(directory)/"channel-work"
        self.workspaces={}
        self.work_changed=lambda channel,version:None
        self.letter_came=lambda channel:None
        self.quick_came=lambda channel,sender,body:None
        self._roster = {}  # room -> read-only {member ID: name} with the owner, see roster(); one per room
        self.quick=quick.Quick(self.roster,lambda room,sender,body:self.quick_came(next((c for c,r in self.rooms.items() if r==room),None),sender,body))
        self.team_changed=lambda channel:None
        self.acted=lambda member,grant,what,kind="did":None  # a co-owner did something here: the list of the access says it
        self.db.execute("CREATE TABLE IF NOT EXISTS work_versions(room TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE, version INTEGER)")
        self.lan = Lan(self, Path(directory) / "network")
        self.policy = AgentPolicy(self, instances, changed)
        self.files = Files(directory, self.db, config or {})
        self.rates = {}
        self.ids = {}
        self.asked = {}  # room -> {number there: message uid} of the agents' questions with buttons, oldest first
        self.unlisted = {}  # (member, client ID) -> its line is in the chat, but the list of shared messages could not be saved
        self.left = {}  # deleted channel -> its room, of which something could not be removed yet
        self.rooms = {r["channel"]: r["id"] for r in self.db.execute("SELECT * FROM rooms")}
        self.lists_changed = lambda: None  # the settings keep a copy of them, see server/channel_agents.py
        self.selection = ChannelAgents(self, previous or instances)
        for channel in list(self.rooms):
            if channel not in settings["channels"]:
                self.delete(channel)
        if self.rooms:
            # Restore existing feed IDs without issuing INSERT OR IGNORE for
            # each message. Even ignored inserts advance SQLite AUTOINCREMENT.
            known = {uid: (room, number) for uid, room, number in self.db.execute(
                "SELECT uid,room,id FROM feed WHERE removed IS NULL")}
            for msg in store.get_since(-1):
                room = self.rooms.get(msg.get("channel"))
                if not room or msg.get("shared_channel_id") != room or msg.get("type") not in TOLD:
                    continue
                uid = msg["uid"]
                existing = known.get(uid)
                if existing is None:
                    self.record(msg, recovering=True)  # A crash may have occurred before the feed insert.
                elif existing[0] == room:
                    self.ids[room, msg["id"]] = existing[1]
                    self.messages[uid] = msg
                    if msg["type"] == "decision":
                        self.asked.setdefault(room, {})[existing[1]] = uid
                    del known[uid]
            # A message that is gone from a damaged chat was not deleted: its files stay for the owner.
            damaged = "part of the chat" in safe_db.damaged
            for uid, (room, _) in known.items():
                self.remove(room, uid, files=not damaged)

    @property
    def owner(self):
        return self.settings.get("username") or "Host"

    def one(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def notify(self, room):
        event = self.events.pop(room, None)
        if event:
            event.set()

    def roster(self, room):
        """{member ID: name} of a room, the owner included, read-only. Every live message to a window asks who is in the
        channel (Quick.send, who(), the look of every open window): with W windows that was a members query of W rows per
        message, O(W x W) per edit (MC22). Kept in memory and dropped by every change of the members (roster_changed)."""
        names, owner = self._roster.get(room), self.owner
        if names is None or names["owner"] != owner:  # one mapping per room, replaced when the owner's name changes
            query = "SELECT id,name FROM members WHERE room=?", (room,)
            try:
                names = dict(self.db.execute(*query))
            except sqlite3.ProgrammingError:  # a rights check on a worker thread, right after somebody joined or left
                path = self.db_path.resolve().as_uri() + "?mode=ro"
                with closing(sqlite3.connect(path, uri=True)) as db:
                    return MappingProxyType(dict(db.execute(*query)) | {"owner": owner})
            names["owner"] = owner
            names = self._roster[room] = MappingProxyType(names)
        return names

    def roster_changed(self):
        """Somebody joined or left, or a channel went: read again on the next ask. Called right after the commit, before
        any notice or callback (policy.changed, team_changed) that may ask who is in the channel."""
        self._roster.clear()

    def bump(self, room):
        self.db.execute("UPDATE rooms SET revision=revision+1 WHERE id=?", (room,))
        self.notify(room)

    def rename(self, old, new):
        if old in self.rooms:
            room = self.rooms[old]
            with self.db:
                self.db.execute("UPDATE rooms SET channel=? WHERE id=?", (new, room))
                self.bump(room)
            self.rooms[new] = self.rooms.pop(old)

    def delete(self, channel):
        if room := self.rooms.pop(channel, None) or self.left.get(channel):
            self.left[channel] = room  # until all of it is gone: what fails below is tried again (channels.remove)
            self.workspaces.pop(room,None)
            self.asked.pop(room, None)
            self.policy.held.pop(room, None)
            self.quick.forget(room)
            for filename in ("jobs.json","jobs-moved.json","rules.json"):
                (self.work_root/room/filename).unlink(missing_ok=True)
            self.files.purge("room=?", (room,))
            with self.db:
                self.end("room=?", (room,), deleted=True)
                for row in self.db.execute("SELECT uid FROM feed WHERE room=?", (room,)):
                    self.messages.pop(row[0], None)
                self.db.execute("DELETE FROM rooms WHERE id=?", (room,))
            del self.left[channel]
            self.roster_changed()  # committed (its members went with the room), before the callbacks below
            self.selection.refresh()
            self.policy.refresh_permissions()
            self.notify(room)

    def end(self, where, values, deleted):
        """These memberships end. Their computers may be off for days, so each one is remembered until it has heard of it."""
        self.db.execute(f"""INSERT OR REPLACE INTO ended(hash,deleted,lan,at) SELECT hash,?,id IN (SELECT id FROM lan_members),?
                            FROM members WHERE {where}""", (deleted, time.time(), *values))

    def refuse(self, request, key):
        """The answer for a key that is no membership (any more): 410 if its channel was deleted. That an answer was sent
        does not mean that it arrived and was kept: only heard() ends the waiting for this member."""
        row = self.one("SELECT * FROM ended WHERE hash=?", key)
        if not row or row["lan"] != (request.url.scheme == "https"):
            raise HTTPException(403, "Membership unavailable")
        raise HTTPException(410 if row["deleted"] else 403, "Channel deleted" if row["deleted"] else "Membership unavailable")

    def heard(self, request):
        """The member's app has saved that the membership ended, or the person took the channel off the list."""
        key = digest(request.headers.get("authorization", "").partition(" ")[2])
        with self.db:
            if self.db.execute("UPDATE ended SET told=1 WHERE hash=? AND NOT told", (key,)).rowcount:
                self.lan.gone()  # the answer to this still has to go out
        return bool(self.one("SELECT 1 FROM ended WHERE hash=?", key))

    def work(self,room):
        if not room or room not in self.rooms.values():
            raise HTTPException(404,"Unknown team channel")
        if room not in self.workspaces:
            self.workspaces[room]=HostedChannel(self,room)
        return self.workspaces[room]

    async def work_trigger(self,channel,name,jid,writer,ordered=None):
        """`ordered`: the number of the message in the job, when its writer names the agent in their own words."""
        from wingsdesk.server import state
        if state.sharing is self and state.agents and state.agents.is_available(name):
            self.policy.remember(channel,name,None if writer=="owner" else writer)
            order=self.policy.job_order(channel,writer,jid,ordered,name) if writer!="owner" and ordered is not None else {}
            await state.agents.trigger(name,channel=channel,job_id=jid,guest=writer!="owner",**order,
                **({} if order or writer=="owner" or not self.policy.still(channel,writer,name) else {"asked_by":writer}),
                prompt=f"Use MCP chat_read(channel='{channel}', job_id={jid}) and reply in this job only with chat_send(channel='{channel}', job_id={jid})."
                       + ("" if writer=="owner" or order else " " + GUEST_JOB))

    def owner_image(self):
        try:
            with self.profile.open("rb") as f:
                return clean_png(f.read(65537))
        except (OSError, HTTPException):
            return None

    def avatar(self, room, member):
        if not room:
            raise HTTPException(404, "Unknown channel")
        if member == "owner":
            return picture(self.owner_image())
        row = self.one("SELECT png FROM avatars JOIN members ON member=id WHERE room=? AND id=?", room, member)
        return picture(row[0] if row else None)

    def change_avatar(self, member, image=None):
        self.rate(member, "avatar", 30)
        with self.db:
            if image is None:
                self.db.execute("DELETE FROM avatars WHERE member=?", (member["id"],))
            else:
                image = clean_png(image)
                self.db.execute("INSERT OR REPLACE INTO avatars VALUES(?,?,?)",
                                (member["id"], image, revision(image)))
            self.bump(member["room"])
        return {"ok": True, "avatar_rev": revision(image)}

    def info(self, channel):
        if channel not in self.settings["channels"]:
            raise HTTPException(404, "Unknown channel")
        room = self.rooms.get(channel)
        people = [dict(member_id="owner", name=self.owner, role="owner", agents=sorted(a["label"] for n, a in self.policy.instances().items()
                        if a["state"] == "active" and self.selection.includes(room, n)))]
        people.extend(dict(member_id=m["id"], name=m["name"], role="member", agents=[])
                      for m in self.db.execute("SELECT id,name FROM members WHERE room=?", (room,)))
        revisions = dict(self.db.execute("SELECT member,rev FROM avatars JOIN members ON member=id WHERE room=?", (room,)))
        revisions["owner"] = revision(self.owner_image())
        by_id = {p["member_id"]: p for p in people}
        for mid, label in self.db.execute("""SELECT o.member, o.name FROM offers o
                JOIN members m ON m.id=o.member WHERE m.room=?""", (room,)):
            by_id[mid]["agents"].append(label)
        for person in people:
            if value := revisions.get(person["member_id"]):
                person["avatar_rev"] = value
        row = self.one("SELECT shared_from FROM rooms WHERE id=?", room)
        return dict(channel=channel, channel_id=room, shared_from=row[0] if row else None, shared=bool(room), owner=self.owner,
                    members=people, live=True, allow_agents=False, agent_tags=True)

    def invite(self, channel, options, *, lan=False):
        self.info(channel)
        first = channel not in self.rooms
        room = self.rooms.get(channel) or secrets.token_hex(16)
        secret, before = self.invite_secret(room, options)
        if before:
            return dict(invite=secret if lan else f"http://127.0.0.1:{self.port}/#{secret}", id=before["public_id"], expires_at=before["expires"], channel_id=room)
        until, public = int(time.time()) + options.expires_in, secrets.token_hex(12)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO rooms(id,channel,shared_from) VALUES(?,?,?)", (room, channel, self.store.next_id()))
            if first:
                self.selection.initial(room, options.agents or [])
            self.db.execute("DELETE FROM invites WHERE expires<=?", (time.time(),))
            self.db.execute("INSERT INTO invites VALUES(?,?,?,?,?)", (digest(secret), public, room, until, options.uses))
            if options._by:
                self.db.execute("INSERT INTO lent_invites VALUES(?,?)", (public, options._by))
            if options.client_id:
                self.db.execute("INSERT INTO invite_made VALUES(?)", (digest(secret),))
            if lan:
                self.db.execute("INSERT INTO lan_invites VALUES(?)", (digest(secret),))
        self.rooms[channel] = room
        if first:
            self.became_shared(channel, room)
            self.selection.refresh()
            for name in dict.fromkeys(options.agents or []):
                self.notice(channel, f"{self.owner} added {self.owner}/{name} to #{channel}.")
        return dict(invite=secret if lan else f"http://127.0.0.1:{self.port}/#{secret}", id=public, expires_at=until, channel_id=room)

    def invite_secret(self, room, options, who="owner"):
        """-> (the secret of a new invite, None), or that of the open invite which the same request made, and its row.
        Only the hash of a secret is stored. So that a repeat can give the same one, also after a restart, it is a keyed hash
        (HMAC-SHA-256) of who asks and the request's id, with a key that never leaves this computer. Without that key nobody
        can make it, also not who knows the id. One that was cancelled, used up or is over never opens again."""
        if not options.client_id:
            return secrets.token_urlsafe(32), None
        with self.db:
            self.db.execute("INSERT INTO invite_key SELECT ? WHERE NOT EXISTS(SELECT 1 FROM invite_key)", (secrets.token_bytes(32),))
        key = self.one("SELECT key FROM invite_key")[0]
        for turn in itertools.count():
            about = once.digest(who, options.client_id, room, options.uses, options.expires_in, turn)
            secret = base64.urlsafe_b64encode(hmac.new(key, about.encode(), sha256).digest()).rstrip(b"=").decode()
            if not self.one("SELECT 1 FROM invite_made WHERE hash=?", digest(secret)):
                return secret, None
            row = self.one("SELECT public_id,expires FROM invites WHERE hash=? AND uses>0 AND expires>?", digest(secret), time.time())
            if row:
                return secret, row

    def preview(self, secret):
        row = self.one("""SELECT channel,room,public_id FROM invites JOIN rooms ON room=id
                          WHERE hash=? AND expires>? AND uses>0""", digest(secret), time.time())
        if not row or not self.invite_counts(row["public_id"]):
            raise HTTPException(410, "Invite unavailable")
        return dict(channel=row["channel"], channel_id=row["room"], owner=self.owner,
                    member_count=len(self.info(row["channel"])["members"]), retry_join=True)

    def joined(self, public_id):
        """The member who joined with this one-time code, as long as they are a member."""
        row = self.one("SELECT member FROM joined_with WHERE invite=?", public_id)
        return row[0] if row else None

    def member_names(self, channel):
        return dict(self.db.execute("SELECT id,name FROM members WHERE room=?", (self.rooms.get(channel),)).fetchall())

    def guest_name_taken(self, name):
        # Owner and agent names are global, so check every hosted channel.
        return self.one("SELECT 1 FROM members WHERE name=? COLLATE NOCASE LIMIT 1",
                        normalized(name)) is not None

    def check_name(self, data):
        room = self.preview(data.invite)["channel_id"]
        name = data.name
        key = normalized(name)
        agents = agent_names(self.agents())
        reserved = agents | WORDS
        taken = {normalized(r[0]) for r in self.db.execute("SELECT name FROM members WHERE room=?", (room,))}
        taken.add(normalized(self.owner))
        if numbered_agent(name, agents):
            return dict(available=False, reason="reserved")
        if key in reserved or key in taken:
            for index in range(2, len(taken) + len(reserved) + 4):
                suffix = str(index)
                suggestion = name[:32-len(suffix)] + suffix
                if normalized(suggestion) not in taken | reserved:
                    return dict(available=False, reason="reserved" if key in reserved else "taken",
                                suggestion=suggestion)
        if not NAME.fullmatch(name):
            return dict(available=False, reason="invalid")
        return dict(available=True)

    @staticmethod
    def join_token(data, member):
        # A new member ID also rotates the token after leaving and rejoining.
        # Only the existing membership token digest is stored on the host.
        if not getattr(data, "retry_key", None):
            return secrets.token_urlsafe(32)
        return hmac.new(bytes.fromhex(data.retry_key), digest(data.invite) + member.encode(),
                        sha256).hexdigest()

    def join(self, data, *, lan=False):
        try:
            return self._join(data, lan=lan)
        finally:
            self.roster_changed()

    def _join(self, data, *, lan=False):
        name = data.name
        member = secrets.token_hex(16)
        with self.db:
            if getattr(data, "retry_key", None):
                prior = self.one("""SELECT m.id, m.hash, m.room, r.channel FROM members m
                    JOIN rooms r ON r.id=m.room JOIN invites i ON i.room=m.room
                    WHERE i.hash=? AND i.expires>? AND m.name=?""", digest(data.invite), time.time(), name)
                if prior:
                    token = self.join_token(data, prior["id"])
                    if hmac.compare_digest(prior["hash"], digest(token)):
                        return dict(member_id=prior["id"], token=token, channel_id=prior["room"],
                                    channel=prior["channel"], owner=self.owner,
                                    member_count=len(self.info(prior["channel"])["members"]))
            token = self.join_token(data, member)
            result = self.preview(data.invite)
            room = result["channel_id"]
            check = self.check_name(data)
            if not check["available"]:
                if check["reason"] == "invalid":
                    raise HTTPException(422, "Invalid username")
                raise HTTPException(409, "That username is taken. Choose another.")
            self.db.execute("UPDATE invites SET uses=uses-1 WHERE hash=?", (digest(data.invite),))
            self.db.execute("INSERT INTO members VALUES(?,?,?,?)", (member, room, name, digest(token)))
            self.db.execute("INSERT INTO joined_with SELECT ?,public_id FROM invites WHERE hash=?", (member, digest(data.invite)))
            self.bump(room)
            if lan:
                self.db.execute("INSERT INTO lan_members VALUES(?)", (member,))
        self.roster_changed()  # committed: the notice and policy.changed below see the new member
        self.notice(result["channel"], f"{name} joined #{result['channel']}.")
        self.policy.changed(result["channel"])
        return dict(result, member_id=member, token=token)

    def auth(self, request):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(403, "Membership required")
        row = self.one("""SELECT members.*,channel,revision FROM members JOIN rooms ON room=rooms.id
                          WHERE hash=?""", digest(token))
        if not row or row["channel"] not in self.settings["channels"]:
            self.refuse(request, digest(token))
        if bool(self.one("SELECT 1 FROM lan_members WHERE id=?", row["id"])) != (request.url.scheme == "https"):
            raise HTTPException(403, "Membership unavailable")
        return row

    def revoke(self, channel, member, *, cancel_invites=False, by=None):
        room = self.rooms.get(channel)
        person = self.one("SELECT name FROM members WHERE room=? AND id=?", room, member)
        with self.db:
            if cancel_invites:  # otherwise the member left and knows it
                self.end("room=? AND id=?", (room, member), deleted=False)
            if not self.db.execute("DELETE FROM members WHERE room=? AND id=?", (room, member)).rowcount:
                raise HTTPException(404, "Unknown member")
            if cancel_invites:
                # Otherwise a removed person could rejoin with an invite that is still open.
                self.db.execute("DELETE FROM invites WHERE room=?", (room,))
            self.bump(room)
        self.roster_changed()
        self.lan.gone()
        self.relay.signals.get(room, {}).pop(member, None)
        self.quick.forget(room, member)
        self.files.purge("room=? AND author=? AND uid IS NULL", (room, member))
        for key in list(self.rates):
            if key[0] == member:
                del self.rates[key]
        self.policy.refresh_permissions()
        self.team_changed(channel)
        self.notice(channel, f"{by or self.owner} removed {person[0]} from #{channel}." if cancel_invites
                    else f"{person[0]} left #{channel}.")
        self.policy.changed(channel)
        return {"ok": True}

    def mark(self, channel, member="owner"):
        """What a message of this app needs, so that the members of a shared channel see it too. Nothing in a private one."""
        room = self.rooms.get(channel)
        return {"sharing": {"shared_channel_id": room, "member_id": member, **({"origin": "system"} if member == "system" else {})}} if room else {}

    def notice(self, channel, text, **more):
        """What it tells has happened already, so a full disk must not turn it into an error."""
        try:
            self.record(self.store.add("system", text, msg_type="system", channel=channel,
                        sharing=dict(more, origin="system", shared_channel_id=self.rooms[channel], member_id="system")))
        except (OSError, sqlite3.Error):
            log.exception("A line for a team channel could not be saved")

    def undelivered(self, member, data):
        """A member's computer kept a request for its agent, and the permission ended before it could be handed over."""
        offer = self.one("SELECT name FROM offers WHERE id=? AND member=?", data.agent_id, member["id"])
        writer = self.owner if data.writer == "owner" else (self.one(
            "SELECT name FROM members WHERE id=? AND room=?", data.writer, member["room"]) or ("",))[0]
        if not offer or not writer:
            raise HTTPException(404, "Unknown agent or member")
        self.notice(member["channel"], f"{member['name']}/{offer[0]} did not get a request of {writer}: the permission it was sent with no longer counts.")
        return {"ok": True}

    def record(self, msg, recovering=False):
        room = self.rooms.get(msg.get("channel"))
        if not room or msg.get("shared_channel_id") != room or msg.get("type") not in TOLD:
            return
        if msg.get("origin") == "agent":
            msg.update(kind="agent",owner_member_id=msg["member_id"],owner=msg.get("owner",self.owner))
        elif msg["type"] == "chat":
            tags = [a["tag"] for a in self.relay.access(room,msg["member_id"])
                    if a["online"] and a["state"] == "allowed" and targeted(msg["text"],a["owner"],a["name"])]
            if msg.get("origin") == "guest":
                tags.extend(msg["sender"]+"/"+r[0] for r in self.db.execute("SELECT name FROM offers WHERE member=?", (msg["member_id"],))
                            if targeted(msg["text"],msg["sender"],r[0],True))
            if tags:
                meta = msg.setdefault("metadata", {})
                meta["asked"] = list(dict.fromkeys([*meta.get("asked", []), *tags]))
        uid = msg["uid"]
        with self.db:
            added = self.db.execute("""INSERT OR IGNORE INTO feed(room,uid,member,client)
                    VALUES(?,?,?,?)""", (room, uid, msg["member_id"], msg.get("client_id")))
            if added.rowcount:
                for file in msg.get("attachments", []):
                    self.db.execute("""UPDATE files SET uid=? WHERE file_id=? AND room=?
                                    AND author=? AND uid IS NULL""",
                                    (uid, file.get("file_id"), room, msg["member_id"]))
                self.bump(room)
        row = self.one("SELECT id FROM feed WHERE uid=?", uid)
        if row is None:
            return  # Saved twice in the chat, after an error. Everybody has the first one.
        self.ids[(room, msg["id"])] = row[0]
        self.messages[uid] = msg
        if msg["type"] == "decision":
            self.asked.setdefault(room, {})[row[0]] = uid
        if added.rowcount and not recovering and msg["type"] == "chat":
            if msg.get("origin") == "agent":
                self.discussions.route(msg, *self.discussion_limits(msg["channel"]))
            else:
                self.discussions.start(msg)

    def shared_number(self, channel, number):
        """What the guests call this app's message: they count only what was shared. None for one they don't have."""
        return self.ids.get((self.rooms.get(channel), number))

    def own_number(self, channel, number):
        row = self.one("SELECT uid FROM feed WHERE id=? AND room=?", number, self.rooms.get(channel))
        msg = self.messages.get(row[0]) if row else None
        return msg and msg["id"]

    def remove(self, room, *uids, files=True):
        """All of them in one go: one write for each of thousands (a cleared channel) held up everybody for half a minute."""
        with self.db:
            self.bump(room)
            self.db.executemany("UPDATE feed SET removed=(SELECT revision FROM rooms WHERE id=?) WHERE uid=?",
                                [(room, uid) for uid in uids])
        for uid in uids:
            msg = self.messages.pop(uid, None)
            if msg:
                self.ids.pop((room, msg["id"]), None)
        for i in range(0, len(uids) if files else 0, 500):
            some = uids[i:i + 500]
            self.files.purge(f"uid IN ({','.join('?' * len(some))})", some)

    def reacted_changed(self, msg):
        """A message's reactions changed, here or by a member: the members fetch them with their next sync."""
        room = self.rooms.get(msg.get("channel"))
        row = room and self.one("SELECT id, uid FROM feed WHERE room=? AND uid=? AND removed IS NULL", room, msg.get("uid"))
        if not row:
            return
        known = self.messages.get(row["uid"])
        if known is not None and known is not msg:
            if msg.get("reactions"):
                known["reactions"] = dict(msg["reactions"])
            else:
                known.pop("reactions", None)
        with self.db:
            self.db.execute("UPDATE rooms SET revision=revision+1 WHERE id=?", (room,))
            self.db.execute("""INSERT INTO reacted(feed, room, revision) VALUES(?, ?, (SELECT revision FROM rooms WHERE id=?))
                               ON CONFLICT(feed) DO UPDATE SET revision=excluded.revision""", (row["id"], room, room))
        self.notify(room)

    def react(self, member, data):
        self.rate(member, "react", 120)
        row = self.one("SELECT uid FROM feed WHERE room=? AND id=? AND removed IS NULL", member["room"], data.id)
        msg = self.messages.get(row["uid"]) if row else None
        if not msg:
            raise HTTPException(404, "Message unavailable")
        reactions, why = self.store.react(msg["id"], member["name"], data.emoji)
        if reactions is None:
            raise HTTPException(422 if why == "not an emoji" else 404, why)
        msg = dict(msg, reactions=reactions)
        self.reacted_changed(msg)
        try:
            self.reaction_came(member["channel"], msg["id"], reactions)
        except Exception:
            log.exception("A reaction could not be shown")
        return {"reactions": reactions}

    def removed(self, ids):
        ids = set(ids)
        matches = {}
        for uid, msg in self.messages.items():
            if msg["id"] in ids:
                matches.setdefault(msg["shared_channel_id"], []).append(uid)
        for room, uids in matches.items():
            self.remove(room, *uids)

    def public(self, row, channel):
        msg = self.messages[row["uid"]]
        # Never serialize local paths, reply targets, approval metadata or attachment URLs.
        agent = msg.get("origin") == "agent"
        result = dict(id=row["id"], channel=channel, sender=msg["sender"], time=msg["time"],
                      timestamp=msg["timestamp"], member_id=row["member"], client_id=row["client"],
                      kind="system" if msg["type"] not in ("chat", "decision") else "agent" if agent else "person", owner_member_id=row["member"] if agent else None, owner=msg.get("owner",self.owner) if agent else None,
                      type="chat", text=msg["text"], attachments=[])
        if msg["type"] == "decision":  # the owner has the buttons, and who holds Full system access: cards()
            meta = msg.get("metadata") or {}
            people = [self.owner] + ([] if meta.get("resolved") else self.policy.holders(row["room"]))
            result["text"] += (f"\n\n{' and '.join(people)} {'is' if len(people) == 1 else 'are'} asked: "
                               + " / ".join(meta.get("choices", [])))
        if msg.get("attachments"):
            result["attachments"] = [self.files.describe(f) for f in self.db.execute(
                "SELECT * FROM files WHERE room=? AND uid=?", (row["room"], msg["uid"]))]
            if not result["attachments"] and not result["text"]:
                result["text"] = "[Message not available]"
        target = self.ids.get((row["room"], msg.get("reply_to")))
        if target is not None:
            result["reply_to"] = target
        if tags := [r for r in refs.of(msg) if r["type"] in refs.SHARED]:
            result["refs"] = tags
        if msg.get("origin") == "system" and msg.get("file"):
            result["file"] = msg["file"]
        if msg.get("reactions") and msg["type"] in ("chat", "decision"):
            result["reactions"] = dict(msg["reactions"])
        return result

    def decided(self, msg):
        """A question was answered: the co-owners hear it with their next sync."""
        room = self.rooms.get(msg.get("channel"))
        if room and msg.get("uid") in self.messages:
            self.messages[msg["uid"]] = msg
            with self.db:
                self.bump(room)

    def cards(self, member):
        """The questions of this computer's agents, for a member who holds Full system access here: a co-owner answers them
        like the owner. Everybody else reads them as text. Looked up with every sync, so the buttons go when the access ends."""
        asked = self.asked.get(member["room"])
        if not asked or not self.policy.system(member["channel"], member["id"]):
            return []
        found, left = {True: [], False: []}, CARD_BYTES
        for number, uid in reversed(list(asked.items())):
            msg = self.messages.get(uid)
            if msg is None:
                del asked[number]
                continue
            meta = msg.get("metadata") or {}
            group = found[bool(meta.get("resolved"))]
            if len(group) >= CARDS:
                if meta.get("resolved"):
                    del asked[number]  # answered long ago: only its text is read now
                continue
            card = dict(id=number, choices=meta.get("choices", []), **(dict(
                resolved=True, chosen=meta.get("chosen", ""), custom=bool(meta.get("custom")), by=meta.get("by") or self.owner,
                by_id=meta.get("by_member") or "owner") if meta.get("resolved") else {}))
            size = len(json.dumps(card))
            if len(card["choices"]) <= CHOICES and size <= left:
                left -= size
                group.append(card)
        return found[False] + found[True]

    def decide(self, member, number, body):
        """The answer of a co-owner. The grant is looked up now: what the member's page still shows gives nothing."""
        self.rate(member, "decide", 60)
        grant = self.policy.system(member["channel"], member["id"])
        if not grant:
            raise HTTPException(403, "Only the owner can answer this")
        row = self.one("SELECT uid FROM feed WHERE room=? AND id=? AND removed IS NULL", member["room"], number)
        msg = self.messages.get(row["uid"]) if row else None
        if not msg or msg["type"] != "decision":
            raise HTTPException(404, "Question unavailable")
        answer = card_answer(body)
        if not answer:
            raise HTTPException(422, "Invalid answer")

        def saved(reply):
            try:
                self.record(reply)
                self.policy.capture(member, reply, asking=msg["sender"])
            except (OSError, sqlite3.Error):  # the answer is saved, and the next start lists it for the members
                log.exception("An answer could not be passed on")
        try:
            updated, error = self.store.resolve_decision(
                msg["id"], member["name"], answer[0], custom=answer[1], saved=saved,
                member=dict(member_id=member["id"], tag=f"{self.owner}/{msg['sender']}"))
        except OSError:
            raise HTTPException(507, "Could not save") from None
        if error and error != "already resolved":
            raise HTTPException(404 if error == "message not found" else 422, error)
        meta = updated["metadata"]
        if not error:
            self.decided(updated)
            self.acted(member, grant, f"answered message {msg['id']} of {msg['sender']}"
                       + (" in their own words" if meta.get("custom") else f": {meta['chosen']}"))
            if msg["sender"] not in (a["name"] for a in self.policy.running().values()):
                self.notice(member["channel"], f"{self.owner}/{msg['sender']} is not running now. The answer is saved.")
        return updated, dict(chosen=meta["chosen"], custom=bool(meta.get("custom")), by=meta.get("by") or self.owner,
                             by_id=meta.get("by_member") or "owner", already=bool(error))

    def rate(self, member, action, limit, window=60):
        bucket = self.rates.setdefault((member["id"], action), deque())
        now = time.monotonic()
        while bucket and bucket[0] < now - window:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(429, "Please slow down", {"Retry-After": str(max(1, math.ceil(bucket[0] + window - now)))})
        bucket.append(now)

    def say(self, key, *args, **kwargs):
        """Into the chat and the list of shared messages. Where only the second failed, the guest's app sends it again."""
        msg = self.unlisted.get(key) or self.store.add(*args, **kwargs)
        self.unlisted[key] = msg
        self.record(msg)
        del self.unlisted[key]
        return msg

    def send(self, member, data):
        if not data.text.strip() and not data.file_ids:
            raise HTTPException(422, "Empty message")
        key = member["room"], member["id"], data.client_id
        sql = "SELECT * FROM feed WHERE room=? AND member=? AND client=?"
        row = self.one(sql, *key)
        if row is None:
            self.rate(member, "send", 120)
            files = self.files.drafts(member["room"], member["id"], data.file_ids, member["channel"])
            reply = None
            if data.reply_to:
                target = self.one("SELECT uid FROM feed WHERE room=? AND id=? AND removed IS NULL",
                                  member["room"], data.reply_to)
                if target:
                    reply = self.messages[target[0]]["id"]
            if data.agent_id:
                offer = self.one("SELECT * FROM offers WHERE member=? AND id=?", member["id"], data.agent_id)
                if not offer or any(f["kind"] != "image" and not f["name"].lower().endswith(".zip") for f in files):
                    raise HTTPException(409, "Agent unavailable")
                from wingsdesk.sharing.mentions import agent_text
                text = agent_text(self, member["room"], member["id"], data.text)
                self.say(key, offer["name"], text, attachments=files, channel=member["channel"], reply_to=reply,
                    sharing=dict(origin="agent",kind="agent",owner=member["name"],owner_member_id=member["id"],
                                 member_id=member["id"],shared_channel_id=member["room"],client_id=data.client_id))
                return {"message":self.public(self.one(sql,*key),member["channel"])}
            tags = refs.check(data.refs, data.text, member["channel"], lambda: refs.workspaces(member["channel"]), refs.SHARED)
            msg = self.say(key, member["name"], data.text, channel=member["channel"], attachments=files, reply_to=reply,
                                 metadata={"refs": tags} if tags else None,
                                 sharing=dict(origin="guest", member_id=member["id"],
                                              shared_channel_id=member["room"], client_id=data.client_id))
            self.policy.capture(member, msg)
            row = self.one(sql, *key)
        if row["removed"]:
            raise HTTPException(409, "Message removed")
        return {"message": self.public(row, member["channel"])}

    async def sync(self, request, since, revision, wait, work_since=None):
        member = self.auth(request)
        self.rate(member, "sync", 600)
        room = member["room"]
        # A change can occur in the gap between long polls. Only new clients
        # send the cursor. Older clients keep the original waiting behaviour.
        version = self.presence_versions.get(room, 0)
        current = request.query_params.get("presence_since", str(version)) == str(version)
        if wait and current and revision == member["revision"] and not self.one(
                "SELECT 1 FROM feed WHERE room=? AND id>? AND removed IS NULL LIMIT 1", room, since):
            event = self.events.setdefault(room, asyncio.Event())
            try:
                await asyncio.wait_for(event.wait(), wait)
            except asyncio.TimeoutError:
                pass
            member = self.auth(request)
        rows = self.db.execute("""SELECT * FROM feed WHERE room=? AND id>? AND removed IS NULL
                                  ORDER BY id LIMIT 101""", (room, since)).fetchall()
        removed = [r[0] for r in self.db.execute("SELECT id FROM feed WHERE room=? AND removed>?",
                                                 (room, revision or 0))]
        reactions = {str(r["id"]): dict(self.messages.get(r["uid"], {}).get("reactions") or {}) for r in self.db.execute(
            """SELECT feed.id, feed.uid FROM reacted JOIN feed ON feed.id=reacted.feed
               WHERE reacted.room=? AND reacted.revision>? AND feed.removed IS NULL""", (room, revision or 0))}
        info = self.info(member["channel"])
        self.relay.seen[member["id"]] = time.monotonic()
        info["agent_access"] = [dict(a,owner_id="owner",owner=self.owner,tag=self.owner+"/"+a["name"],online=True)
                                for a in self.policy.guest(member)] + self.relay.access(room,member["id"])
        # Activity uses registration names. The members panel may use display labels.
        info["live_names"] = [a["name"] for a in self.policy.added(room).values()]
        signals=self.relay.signals.get(room,{})
        info["presence_version"] = self.presence_versions.get(room, 0)
        info["presence"] = member_states(self.relay, room)
        info["agent_states"], info["now"] = agent_states(self.relay, room), time.time()
        info["signals"] = {mid:{k:v for k,v in data.items() if k != "ahead"} for mid,(when,data) in signals.items()
                           if mid!=member["id"] and time.monotonic()-when<6}
        if request.url.scheme == "https" and self.lan.route:
            info["routes"] = [r.wire() for r in self.lan.routes]
        info.update(self.work(room).sync(member["id"],work_since))
        info["agent_zip"] = info["agent_images"] = info["own_delete"] = True
        info["inbox"] = self.relay.inbox(member["id"])
        info["handoffs"] = [
            dict(wake, number=row["id"]) for row in rows[:100]
            for wake in self.discussions.for_message(self.messages[row["uid"]], member["id"])
        ]
        # Which of these messages were said to have reached an agent of this member: their computer may have been away.
        offers = {(member["name"] + "/" + r["name"]).casefold(): r["id"] for r in
                  self.db.execute("SELECT id,name FROM offers WHERE member=?", (member["id"],))} if rows else {}
        info["asked"] = [dict(number=row["id"], offer=offers[tag.casefold()]) for row in rows[:100] if offers
                         for tag in (self.messages[row["uid"]].get("metadata") or {}).get("asked") or ()
                         if isinstance(tag, str) and tag.casefold() in offers]
        info["barred"] = self.relay.barred(member["id"])
        info["cards"] = self.cards(member)
        if self.policy.system(member["channel"], member["id"]):
            from wingsdesk.server import co_owner
            info["own"] = co_owner.version(self, member["channel"], room)
        info["letters"] = self.letters.newest(room, member["id"])
        info["team"] = self.team.version(room)
        info["quick"] = info["once"] = True  # once: the same request sent again makes nothing twice (server/once.py)
        info["allow_agents"] = any(a["state"] == "allowed" for a in info["agent_access"])
        return dict(info, revision=member["revision"], removed=removed, reactions=reactions,
                    messages=[self.public(r, member["channel"]) for r in rows[:100]], more=len(rows)>100)

    def invite_counts(self, public):
        """False for the invite of a co-owner whose Full system access ended."""
        by = self.one("SELECT grant_id FROM lent_invites WHERE invite=?", public)
        return not by or self.policy.counts(by[0])

    def invites(self, channel):
        self.info(channel)
        rows = self.db.execute("""SELECT public_id AS id, uses AS uses_left, expires AS expires_at
               FROM invites WHERE room=? AND uses>0 AND expires>?""", (self.rooms.get(channel), time.time()))
        return {"invites": [dict(r) for r in rows.fetchall() if self.invite_counts(r["id"])]}

    def cancel(self, channel, code):
        with self.db:
            if not self.db.execute("DELETE FROM invites WHERE room=? AND public_id=?",
                                   (self.rooms.get(channel), code)).rowcount:
                raise HTTPException(404, "Invite unavailable")
        return {"ok": True}

    async def start(self):
        async with self.ready:
            if self.task and not self.task.done():
                return
            previous = self.one("SELECT port FROM listener")
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP)
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", previous[0] if previous else 0))
            except OSError as error:
                sock.close()
                raise HTTPException(503, "Channel sharing port unavailable") from error
            self.port = sock.getsockname()[1]
            if not previous:
                with self.db:
                    self.db.execute("INSERT INTO listener VALUES(?)", (self.port,))
            self.server = Listener(uvicorn.Config(guest_app(self), log_config=None, access_log=False,
                                   proxy_headers=False, lifespan="off", ws="none", timeout_graceful_shutdown=1))
            self.task = asyncio.create_task(self.server.serve(sockets=[sock]))
            while not self.server.started:
                if self.task.done():
                    raise HTTPException(503, "Could not start channel sharing")
                await asyncio.sleep(.01)

    async def close(self):
        self.quick.close()
        await self.lan.close()
        if self.task:
            self.server.should_exit = True
            for event in self.events.values():
                event.set()
            await self.task
        self.db.close()


def passes_on(body, levels=20):
    """Whether this can be sent on to the others as JSON. One broken value would stop all that its reader asks for."""
    try:
        json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
    except (ValueError, RecursionError):  # not a number, half a character, or far too deep
        return False
    level = [body]
    for _ in range(levels):
        level = [v for x in level for v in (x.values() if isinstance(x, dict) else x) if isinstance(v, (dict, list))]
    return not level


def guest_app(host, route=None):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def private(request, next_handler):
        if route:
            if not host.lan.routes:  # closing: a 403 would tell the member that they were removed
                return JSONResponse({"detail": "Closing"}, status_code=503)
            if request.headers.get("host") not in {f"{r.ip}:{r.port}" for r in host.lan.routes}:
                # A connection to the address this computer had before. Again no 403: they are still a member.
                return JSONResponse({"detail": "Another address"}, status_code=503)
            source = request.client.host if request.client else ""
            if not network.private(source) or request.url.scheme != "https" or "origin" in request.headers:
                return JSONResponse({"detail": "Private network required"}, status_code=403)
            if request.url.path in ("/name", "/preview", "/join") and not host.lan.limit(source, 240):
                return JSONResponse({"detail": "Too many attempts"}, status_code=429)
        elif "origin" in request.headers or request.headers.get("host") != f"127.0.0.1:{host.port}":
            return JSONResponse({"detail": "Local bridge required"}, status_code=403)
        if request.method in ("POST", "PUT"):
            is_upload = request.url.path == "/upload"
            limit = (max(host.files.max_bytes.values()) + 65536 if is_upload
                     else MESSAGE_BYTES if request.url.path == "/messages" else 128 * 1024)
            if request.method == "PUT":
                limit = 65536
            length = request.headers.get("content-length", "")
            if request.url.path in ("/work", "/quick") and length.isdecimal() and len(length) < 11 and int(length) > limit:
                # A change to another member's workspace is larger than other requests. Known members only.
                try:
                    host.rate(host.auth(request), "letters", 60)
                except HTTPException as error:
                    return JSONResponse({"detail": error.detail}, status_code=error.status_code, headers=error.headers)
                limit = letters.SIZE + 65536
            if (not length.isdecimal() or len(length) > 10 or int(length) > limit
                    or "transfer-encoding" in request.headers):
                return JSONResponse({"detail": "Request too large or missing length"}, status_code=413)
            if is_upload:
                try:
                    host.rate(host.auth(request), "upload", 40)
                except HTTPException as error:
                    return JSONResponse({"detail": error.detail}, status_code=error.status_code, headers=error.headers)
        response = await next_handler(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    @app.post("/preview")
    async def preview(data: Preview):
        host.lan.check(data.invite, route is not None)
        return host.preview(data.invite)

    @app.post("/name")
    async def check_name(data: Join):
        host.lan.check(data.invite, route is not None)
        return host.check_name(data)

    @app.post("/messages/{number}/remove")
    async def remove_message(request: Request, number: int):
        from wingsdesk.server.broadcast import _broadcast
        member = host.auth(request)
        host.rate(member, "remove", 120)
        if not 0 < number < 2**53:
            raise HTTPException(422, "Invalid message number")
        row = host.one("SELECT uid FROM feed WHERE room=? AND member=? AND id=? AND removed IS NULL",
                       member["room"], member["id"], number)
        msg = host.messages.get(row["uid"]) if row else None
        if not msg or msg.get("origin") != "guest" or msg["type"] != "chat" or msg.get("member_id") != member["id"]:
            raise HTTPException(404, "Your message is unavailable")
        deleted = host.store.delete([msg["id"]])
        if not deleted:
            raise HTTPException(404, "Your message is unavailable")
        await _broadcast(json.dumps({"type": "delete", "ids": deleted}))
        return {"removed": number}

    @app.post("/messages/{number}/decide")
    async def decide(request: Request, number: Annotated[int, PathNumber(ge=1, lt=2**53)], body: dict):
        from wingsdesk.server.broadcast import _broadcast
        updated, result = host.decide(host.auth(request), number, body)
        if not result["already"]:
            await _broadcast(json.dumps({"type": "message_update", "message": updated}))
        return result

    @app.post("/own")
    async def own(request: Request, body: dict):
        from wingsdesk.server import co_owner
        return JSONResponse(await co_owner.run(host, host.auth(request), body))

    @app.post("/react")
    async def react(request: Request, data: Reaction):
        return host.react(host.auth(request), data)

    @app.post("/upload")
    async def upload(request: Request, file: UploadFile, display_name: str | None = Form(None),
                     client_id: Annotated[str | None, Form(min_length=1, max_length=once.LONGEST)] = None):
        member = host.auth(request)
        return await host.files.upload(member["room"], member["id"], file, display_name,
                                       lambda: host.auth(request), client_id=client_id)

    @app.get("/files/{file_id}")
    async def download(request: Request, file_id: str):
        member = host.auth(request)
        return host.files.download(member["room"], file_id, member["id"])

    @app.post("/join")
    async def join(data: ChannelJoin):
        host.lan.check(data.invite, route is not None)
        return host.join(data, lan=route is not None)

    search_slot = asyncio.Lock()

    @app.post("/find")
    async def search_feed(request: Request):
        from wingsdesk.server import find
        member = host.auth(request)
        host.rate(member, "find", 90)
        try:
            raw = await request.body()
            if len(raw) > 65536:
                raise ValueError
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError
        except (ValueError, RecursionError):
            raise HTTPException(422, "Invalid search request") from None
        if body == {"probe": True}:
            return {"available": True, "regex": find.re2 is not None}
        if search_slot.locked():
            raise HTTPException(429, "Search busy")
        room = member["room"]
        loop = asyncio.get_running_loop()
        stopped = False

        async def batch(after):
            # SQLite and the public feed projection belong to the host event loop.
            current = host.auth(request)
            if stopped or current["room"] != room or current["revision"] != member["revision"]:
                raise HTTPException(409, "Channel changed")
            rows = host.db.execute("""SELECT * FROM feed WHERE room=? AND removed IS NULL
                                      AND id>? ORDER BY id LIMIT 256""", (room, after))
            return [host.public(row, "shared") for row in rows]

        def source(context):
            after = 0
            while not stopped:
                rows = asyncio.run_coroutine_threadsafe(batch(after), loop).result()
                if not rows:
                    break
                for row in rows:
                    row["metadata"] = {"refs": row.get("refs", [])}
                yield from find.records(rows, False)
                after = rows[-1]["id"]

        spec = find.Collection(source, dict(sender="keyword", tag="keyword", timestamp="date",
                               size="number", file="bool", code="bool"),
                               ("timestamp", "name", "size"), ("sender", "tag", "file", "code"), "timestamp")
        async with search_slot:
            try:
                result = await asyncio.to_thread(find.execute, "shared:" + str(room), body, spec)
                current = host.auth(request)
                if current["room"] != room or current["revision"] != member["revision"]:
                    raise HTTPException(409, "Channel changed")
                return JSONResponse(result, headers={"Cache-Control": "no-store"})
            except find.Invalid as exc:
                return JSONResponse({"error": str(exc)}, status_code=400)
            finally:
                stopped = True

    @app.get("/sync")
    async def sync(request: Request, since: int = Query(0, ge=0, le=2**63-1),
                   revision: int | None = Query(None, ge=0, le=2**63-1), wait: int = Query(0, ge=0, le=20)):
        raw=request.query_params.get("work_since","")
        return JSONResponse(await host.sync(request,since,revision,wait,int(raw) if raw.isascii() and raw.isdecimal() and len(raw)<17 else None))

    @app.post("/quick")
    async def quick_send(request: Request, body: dict):
        m = host.auth(request)
        host.rate(m, "quick", 1800)  # while typing about ten a second, with the pointer and what another file needs
        host.rate(m, "quick_burst", 60, 2)  # and not all of a minute's at once: one member flooding slowed everybody's edits
        if not passes_on(body):
            raise HTTPException(422, "Invalid message")
        return host.quick.send(m["room"], m["id"], body)

    @app.get("/quick")
    async def quick_take(request: Request, after: str = Query("", max_length=40), wait: int = Query(0, ge=0, le=20)):
        m = host.auth(request)
        host.rate(m, "quick_take", 3000)
        return JSONResponse(await host.quick.take(m["room"], m["id"], after, wait, lambda: host.auth(request)))

    @app.post("/work")
    async def work(request: Request,body: dict):
        m=host.auth(request)
        method,path,agent=body.get("method"),body.get("path"),body.get("agent","")
        host.rate(m,"look" if method=="GET" else "work",240)  # many quick changes must not stop the page from seeing the result
        if method not in ("GET","POST","PATCH","DELETE") or not isinstance(path,str) or not isinstance(agent,str) or not passes_on(body):
            raise HTTPException(422,"Invalid action")
        if agent:
            offer=host.one("SELECT name FROM offers WHERE member=? AND id=?",m["id"],agent)
            if not offer:
                raise HTTPException(403,"Agent unavailable")
            agent=offer[0]
        actor=Actor(m["id"],m["name"],agent)
        result=await host.work(m["room"]).run(m["channel"],actor,method,path,body.get("data",{}))
        return {"result":result}

    @app.post("/agents/{agent_id}/request")
    async def request_agent(request: Request, agent_id: str):
        m = host.auth(request)
        if agent_id.startswith("m_"):
            host.rate(m,"agent_request",20)
            return host.relay.ask(m["channel"],m["id"],agent_id)
        return host.policy.request(m, agent_id)

    @app.post("/live")
    async def live(request: Request,data: Signal):
        m=host.auth(request)
        host.rate(m,"live",120)
        signals = host.relay.signals.setdefault(m["room"],{})
        ahead = clock(data.now, time.time(), signals.get(m["id"], (0, {}))[1].get("ahead", 0)) if data.now is not None else 0
        signals[m["id"]]=(time.monotonic(),dict(typing=data.typing, agents=clean(data.agents, ahead=ahead), presence=data.presence, ahead=ahead,
            quiet=None if data.quiet is None else clean(data.quiet, True, ahead)))
        return {"ok":True}

    @app.post("/offers")
    async def offers(request: Request, data: Publish):
        m = host.auth(request)
        host.rate(m,"publish",60)
        return host.relay.publish(m,data)

    @app.post("/undelivered")
    async def undelivered(request: Request, data: Undelivered):
        m = host.auth(request)
        host.rate(m, "undelivered", 30)
        return host.undelivered(m, data)

    @app.post("/answers")
    async def answers(request: Request, data: Answer):
        return host.relay.answer(host.auth(request),data)

    @app.post("/messages")
    async def send(request: Request, data: Message):
        return host.send(host.auth(request), data)

    @app.get("/avatars/{member_id}")
    async def get_avatar(request: Request, member_id: str):
        return host.avatar(host.auth(request)["room"], member_id)

    @app.put("/avatar")
    async def set_avatar(request: Request):
        host.auth(request)
        if request.headers.get("content-type", "").split(";")[0] != "image/png":
            raise HTTPException(415, "PNG required")
        data = await request.body()
        return host.change_avatar(host.auth(request), data)

    @app.delete("/avatar")
    async def clear_avatar(request: Request):
        return host.change_avatar(host.auth(request))

    @app.post("/leave")
    async def leave(request: Request):
        try:
            member = host.auth(request)
        except HTTPException:
            host.heard(request)
            raise
        return host.revoke(member["channel"], member["id"])

    @app.post("/heard")
    async def heard(request: Request):
        if not host.heard(request):
            raise HTTPException(403, "Membership unavailable")
        return {"ok": True}

    return app
