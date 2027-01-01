"""Owner decisions for authenticated members of one shared channel.

Only the local desktop can decide. The guest receives its own state, never
request IDs or the list of other people's permissions.
"""
from hashlib import sha256
import re
import secrets
import time

from fastapi import HTTPException

from wingsdesk.server.router import local_tags
from wingsdesk.sharing.safe_db import make_tables


class AgentPolicy:
    def __init__(self, host, instances, changed):
        self.host = host
        self.instances = instances
        self.changed = changed
        self.served = lambda name, channel, member, own=False: None  # told for whom an agent is woken
        self.system = lambda channel, member: None  # the grant of Full system access this member holds here, see Access.system_now
        self.counts = lambda key: False  # does what a co-owner gave under this grant still count? See Access.system_counts
        self.order = lambda channel, member, number, name, grant: False  # notes an order under it, see Access.system_order
        self.ordered = {}  # of the name that consume() just gave: the grant it came under. Read before the next await
        self.held = {}  # room -> (the names holders() found, when)
        self.orders = {}  # message uid -> the grant it came under
        self.pending = {}
        self.followed = None  # the agents that ran when follow() last looked
        make_tables(host.db, """CREATE TABLE IF NOT EXISTS agent_access(
            member TEXT REFERENCES members(id) ON DELETE CASCADE,
            agent TEXT, request TEXT UNIQUE, state TEXT, updated REAL,
            PRIMARY KEY(member,agent));
            CREATE TABLE IF NOT EXISTS guest_context(
            room TEXT REFERENCES rooms(id) ON DELETE CASCADE, agent TEXT, member TEXT,
            PRIMARY KEY(room,agent));
            CREATE TABLE IF NOT EXISTS lent_access(request TEXT PRIMARY KEY, grant_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS lent_invites(invite TEXT PRIMARY KEY, grant_id TEXT NOT NULL)""")
        # Agents whose latest wake-up came from a guest, and that guest's room.
        # A plain dict, because chat tools read it on worker threads.
        self.working = {r["agent"]: r["room"] for r in host.db.execute("SELECT room,agent FROM guest_context")}
        self.refresh_permissions()

    def _live(self, instances=None):
        for name, item in (self.instances() if instances is None else instances).items():
            if item.get("private_tools") or item.get("state") != "active" or not item.get("identity_id"):
                continue
            # Bind to the registration, not a mutable display label or reusable slot.
            yield sha256(f'{item["identity_id"]}:{item["epoch"]}'.encode()).hexdigest()[:32], name, item

    def running(self, instances=None):
        return {key: dict(id=key, name=name, label=item["label"]) for key, name, item in self._live(instances)}

    def follow(self):
        """An agent that was started again is a new registration. It keeps what its owner allowed if it has the same name,
        program and folder. If the same name now runs another program or in another folder, the permission ends."""
        live = {key: (name, item.get("home")) for key, name, item in self._live()}
        if live == self.followed:
            return
        moved, ended = [], []
        for key, (name, home) in live.items():
            for r in self.host.db.execute("SELECT room,agent,home FROM channel_registrations WHERE name=? AND agent<>?", (name, key)).fetchall():
                if r["agent"] not in live:
                    (moved if home and r["home"] == home else ended).append((key, r["agent"], r["room"]))
        if moved or ended:
            with self.host.db:
                for key, old, room in moved:
                    # What was decided for the new registration is newer and stays.
                    self.host.db.execute("""UPDATE OR IGNORE agent_access SET agent=? WHERE agent=?
                        AND member IN (SELECT id FROM members WHERE room=?)""", (key, old, room))
                    self.host.db.execute("""DELETE FROM agent_access WHERE agent=?
                        AND member IN (SELECT id FROM members WHERE room=?)""", (old, room))
                    self.host.db.execute("UPDATE OR IGNORE guest_context SET agent=? WHERE agent=? AND room=?", (key, old, room))
                    self.host.db.execute("DELETE FROM guest_context WHERE agent=? AND room=?", (old, room))
                    self.host.db.execute("UPDATE OR IGNORE channel_registrations SET agent=? WHERE agent=? AND room=?", (key, old, room))
                    self.host.db.execute("DELETE FROM channel_registrations WHERE agent=? AND room=?", (old, room))
                    self.host.bump(room)
                    if old in self.working:
                        self.working[key] = self.working.pop(old)
                for _, old, room in ended:
                    self.host.db.execute("""DELETE FROM agent_access WHERE agent=?
                        AND member IN (SELECT id FROM members WHERE room=?)""", (old, room))
                    self.host.db.execute("DELETE FROM guest_context WHERE agent=? AND room=?", (old, room))
                    self.host.db.execute("DELETE FROM channel_registrations WHERE agent=? AND room=?", (old, room))
                    self.working.pop(old, None)
                    self.host.bump(room)
            self.refresh_permissions()
        self.followed = live

    def added(self, room):
        return {k: a for k, a in self.running().items() if self.host.selection.includes(room, a["name"])}

    def rows(self, member):
        return {r["agent"]: r for r in self.host.db.execute("""SELECT a.*,l.grant_id FROM agent_access a
            LEFT JOIN lent_access l USING(request) WHERE member=?""", (member,)) if self.valid(r)}

    def valid(self, row):
        """False for a yes of a co-owner whose own access ended: what he gave ends with it."""
        return row["state"] != "allowed" or not row["grant_id"] or self.counts(row["grant_id"])

    def lent_keys(self):
        return [r[0] for r in self.host.db.execute("SELECT grant_id FROM lent_access UNION SELECT grant_id FROM lent_invites")]

    def lent_ended(self, keys):
        """These Full system accesses are over for good. -> ([(member, agent)] whose use ended, the open invites that ended, the members who came with one)"""
        ended, db = [], self.host.db
        invites, came = 0, []
        with db:
            for grant in keys:
                for r in db.execute("""DELETE FROM agent_access WHERE state='allowed' AND request IN (SELECT request FROM lent_access WHERE grant_id=?)
                        RETURNING member,agent""", (grant,)).fetchall():
                    who = self.host.one("SELECT name,room FROM members WHERE id=?", r["member"])
                    agent = who and self.host.one("SELECT name FROM channel_registrations WHERE room=? AND agent=?", who["room"], r["agent"])
                    if agent:
                        ended.append((who["name"], agent["name"]))
                        self.host.bump(who["room"])
                db.execute("DELETE FROM lent_access WHERE grant_id=?", (grant,))
                came += [r[0] for r in db.execute("""SELECT m.name FROM joined_with j JOIN lent_invites l ON l.invite=j.invite
                    JOIN members m ON m.id=j.member WHERE l.grant_id=?""", (grant,))]
                invites += db.execute("DELETE FROM invites WHERE public_id IN (SELECT invite FROM lent_invites WHERE grant_id=?) AND uses>0 AND expires>?",
                                      (grant, time.time())).rowcount
                db.execute("DELETE FROM lent_invites WHERE grant_id=?", (grant,))
        self.refresh_permissions()
        return ended, invites, came

    def guest(self, member):
        self.follow()
        rows = self.rows(member["id"])
        holds = self.system(member["channel"], member["id"])  # needs no permission of its own for an agent
        return [dict(agent, state="allowed" if holds else rows[key]["state"] if key in rows else "none")
                for key, agent in self.added(member["room"]).items()]

    def owner(self, channel):
        self.follow()
        requests, access = [], []
        room = self.host.rooms.get(channel)
        live = self.added(room)
        # A permission outlives a stop of the agent, so its owner can take it back meanwhile.
        stopped = {r["agent"]: dict(label=r["name"], name=r["name"]) for r in self.host.db.execute(
            "SELECT agent,name FROM channel_registrations WHERE room=? AND home<>''", (room,)) if r["agent"] not in live}
        for row in self.host.db.execute("""SELECT a.*,m.name,l.grant_id FROM agent_access a
                JOIN members m ON m.id=a.member LEFT JOIN lent_access l USING(request) WHERE m.room=?""", (room,)).fetchall():
            if not self.valid(row):
                continue
            agent = live.get(row["agent"]) or stopped.get(row["agent"])
            if not agent:
                continue
            item = dict(member_id=row["member"], agent_id=row["agent"], agent=agent["label"], agent_name=agent["name"])
            if row["state"] == "waiting" and row["agent"] in live:
                requests.append(dict(item, id=row["request"], member=row["name"]))
            elif row["state"] == "allowed":
                access.append(item)
        return dict(requests=requests, access=access)

    def request(self, member, agent):
        self.host.rate(member, "agent_request", 20)
        self.follow()
        live = self.added(member["room"])
        if agent not in live:
            raise HTTPException(404, "Agent unavailable")
        old = self.rows(member["id"]).get(agent)
        if old:
            if old["state"] != "declined":
                return {"state": old["state"]}
            if time.time() - old["updated"] < 60:
                raise HTTPException(429, "Wait one minute before asking again")
        with self.host.db:
            home = next(item.get("home", "") for key, _, item in self._live() if key == agent)
            self.host.db.execute("INSERT OR IGNORE INTO channel_registrations VALUES(?,?,?,?)",
                                 (member["room"], live[agent]["name"], agent, home))
            self.host.db.execute("INSERT OR REPLACE INTO agent_access VALUES(?,?,?,?,?)",
                                 (member["id"], agent, secrets.token_hex(16), "waiting", time.time()))
            self.host.bump(member["room"])
        self.changed(member["channel"])
        return {"state": "waiting"}

    def decide(self, channel, data, by=None):
        """`by`: the Full system access of the co-owner who answers. The yes ends with it."""
        room = self.host.rooms.get(channel)
        with self.host.db:
            if hasattr(data, "allow"):
                row = self.host.one("""SELECT agent,name FROM agent_access JOIN members ON member=id
                    WHERE room=? AND request=? AND state='waiting'""", room, data.id)
                if not row or row[0] not in self.added(room):
                    raise HTTPException(409, "Request no longer active")
                self.host.db.execute("UPDATE agent_access SET state=?,updated=? WHERE request=?",
                                     ("allowed" if data.allow else "declined", time.time(), data.id))
                if data.allow and by:
                    self.host.db.execute("INSERT OR REPLACE INTO lent_access VALUES(?,?)", (data.id, by))
                # A no stays between the two people.
                note = f"{self.host.owner} allowed {row[1]} to use {self.host.owner}/{self.added(room)[row[0]]['name']}." if data.allow else None
            else:
                agent = self.host.one("SELECT name FROM channel_registrations WHERE room=? AND agent=?", room, data.agent_id)
                person = self.host.one("SELECT name FROM members WHERE id=? AND room=?", data.member_id, room)
                deleted = self.host.db.execute("""DELETE FROM agent_access WHERE member=? AND agent=?
                    AND state='allowed' AND member IN (SELECT id FROM members WHERE room=?)""",
                    (data.member_id, data.agent_id, room))
                if not deleted.rowcount:
                    raise HTTPException(404, "Access not found")
                note = f"{self.host.owner} no longer allows {person[0]} to use {self.host.owner}/{agent[0]}." if agent else None
            self.host.bump(room)
        self.refresh_permissions()
        if note:
            self.host.notice(channel, note)
        self.changed(channel)
        return {"ok": True}

    def holders(self, room):
        """The names of the members who hold Full system access here now: the co-owners of this computer in that channel."""
        names, at = self.held.get(room, ((), 0))
        if time.monotonic() - at > 1:  # only for a sentence; one sync says it for a hundred questions
            channel = next((c for c, r in self.host.rooms.items() if r == room), "")
            names = [name for member, name in self.host.roster(room).items() if member != "owner" and self.system(channel, member)]
            self.held[room] = names, time.monotonic()
        return names

    def job_order(self, channel, member, job, number, name):
        """What makes a message in a job an order, as dispatch.py does for one in the channel. {}: an ordinary request."""
        from wingsdesk.agents.order_guard import JOB
        grant, number = self.system(channel, member), job * JOB + number
        if not grant or not self.order(channel, member, number, name, grant["id"]):
            return {}
        return dict(system_grant=grant["id"], system_from=member, system_message=number)

    def capture(self, member, msg, asking=None):
        """`asking`: the agent whose question this message answers. It hears the answer whatever its tag looks like."""
        # Never evaluate slash commands, agent-family aliases or owner defaults here.
        if "@" not in msg["text"]:
            return
        self.follow()
        running = self.added(member["room"])
        own = {row[0].lower() for row in self.host.db.execute("SELECT name FROM offers WHERE member=?", (member["id"],))}

        def tagged(words):
            plain = re.sub(r"(?<![\w.-])@([\w-]+)(?![\w/-])", lambda m: " " if m[1].lower() in own else m[0], words)
            text = local_tags(plain, self.host.owner, {a["name"].lower() for a in running.values()})
            return {m.lower() for m in re.findall(r"(?<![\w.-])@([\w-]+)", text)}
        asked = {asking.lower()} if asking else set()
        tags = tagged(msg["text"]) | asked
        if not tags:
            return
        rows = self.rows(member["id"])
        holds = self.system(member["channel"], member["id"])
        # An order needs the agent's name in the person's own words: one that stands in a quote or in code is somebody else's.
        from wingsdesk.server.routes.workspace_use import unquoted
        said = tagged(unquoted(msg["text"])) | asked if holds else set()
        ordered = {key for key, agent in running.items() if "all" in said or agent["name"].lower() in said}
        tickets = {key: rows[key]["request"] if key in rows and rows[key]["state"] == "allowed" else None for key, agent in running.items()
                   if ("all" in tags or agent["name"].lower() in tags)
                   and (key in ordered or key in rows and rows[key]["state"] == "allowed")}
        if tickets:
            if len(self.pending) >= 1024:
                old = next(iter(self.pending))
                self.pending.pop(old)
                self.orders.pop(old, None)
            if ordered:
                self.orders[msg["uid"]] = holds["id"], ordered
            self.pending[msg["uid"]] = tickets

    def consume(self, msg):
        # Recheck after WebSocket broadcast. Even re-approval issues a new request ID.
        tickets = self.pending.pop(msg.get("uid"), None)
        order, ordered = self.orders.pop(msg.get("uid"), None) or (None, ())
        room = self.host.rooms.get(msg.get("channel"))
        if not tickets or not room or room != msg.get("shared_channel_id"):
            return
        member = msg["member_id"]
        if not self.host.one("SELECT 1 FROM members WHERE id=? AND room=?", member, room):
            return
        holds = order and (self.system(msg["channel"], member) or {}).get("id") == order
        for key, request in tickets.items():
            agent = self.added(room).get(key)
            if agent and holds and key in ordered:
                self.ordered = {agent["name"]: order}
                yield agent["name"]
            elif agent and request and (row := self.rows(member).get(key)) and (row["request"], row["state"]) == (request, "allowed"):
                self.ordered = {}
                yield agent["name"]

    def still(self, channel, member, name):
        """May this person ask this agent of the owner now? For a request that waited since they asked."""
        self.follow()
        room = self.host.rooms.get(channel)
        key = next((k for k, a in self.added(room).items() if a["name"] == name), None) if room else None
        return bool(key and self.host.one("""SELECT 1 FROM agent_access JOIN members ON members.id=member
            WHERE room=? AND member=? AND agent=? AND state='allowed'""", room, member, key))

    def refresh_permissions(self):
        # MCP reads run on worker threads. Publish an immutable snapshot instead
        # of sharing the event loop's SQLite connection with those threads.
        rows = self.host.db.execute("""SELECT room,member,agent,grant_id FROM agent_access JOIN members ON member=id
               LEFT JOIN lent_access USING(request) WHERE state='allowed'""").fetchall()
        self.permissions = frozenset(tuple(r)[:3] for r in rows if not r["grant_id"])
        self.lent = tuple((tuple(r)[:3], r["grant_id"]) for r in rows if r["grant_id"])

    @property
    def permissions(self):
        """(room, member, agent) of everybody who may ask now. Any thread."""
        lent = self.lent
        if not lent:
            return self.given
        counts = {key: self.counts(key) for key in {key for _, key in lent}}
        return self.given | {who for who, key in lent if counts[key]}

    @permissions.setter
    def permissions(self, given):
        self.given, self.lent = given, ()

    def may(self, channel, member, name):
        """Whether this member may ask this agent in this channel now: its owner allowed it, or the member holds Full
        system access here. The one question for every way to an agent but the channel's own messages, where capture()
        and consume() also look at the exact words. Any thread."""
        key = self.key_for(name)
        return bool(key) and ((self.host.rooms.get(channel), member, key) in self.permissions or bool(self.system(channel, member)))

    def key_for(self, name):
        return next((k for k, a in self.running().items() if a["name"] == name), None)

    def remember(self, channel, target, member):
        room = self.host.rooms.get(channel)
        key = self.key_for(target)
        if not room or not key:
            return
        # Keep the restriction even if the guest leaves or loses access.
        # Only a fresh owner instruction clears it for this channel and agent.
        if member:
            self.working[key] = room
            self.served(target, channel, member)
        else:
            self.working.pop(key, None)
            self.served(target, channel, "owner", True)
        with self.host.db:
            if member:
                self.host.db.execute("INSERT OR REPLACE INTO guest_context VALUES(?,?,?)",
                                     (room, key, member))
            else:
                self.host.db.execute("DELETE FROM guest_context WHERE room=? AND agent=?", (room, key))

    def normal_work(self, name):
        """The agent was woken by the owner's side, not for a guest."""
        self.working.pop(self.key_for(name), None)

    def guest_elsewhere(self, sender, channel=None):
        """True when this agent works for a guest of another channel. Jobs pass no channel."""
        room = self.working.get(self.key_for(sender))
        return room is not None and room != self.host.rooms.get(channel)

    def context(self, channel, sender):
        room = self.host.rooms.get(channel)
        if room:
            row = self.host.one("SELECT member FROM guest_context WHERE room=? AND agent=?",
                                room, self.key_for(sender))
            return row[0] if row else None

    def permits_handoff(self, channel, member, sender, target):
        room = self.host.rooms.get(channel)
        return all((room, member, self.key_for(name)) in self.permissions for name in (sender, target))
