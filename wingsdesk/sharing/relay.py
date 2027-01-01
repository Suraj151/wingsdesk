"""Channel-local advertisements. A relay decision is for display only.
The computer running each agent checks its own grants before waking it.
"""

import re
import secrets
import time

from fastapi import HTTPException
from pydantic import Field, StrictBool
from wingsdesk.team.service import Body
from wingsdesk.sharing.safe_db import make_tables


class Offer(Body):
    name: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    label: str = Field(min_length=1, max_length=64)
    key: str = Field(pattern=r"^[a-f0-9]{32}$")
    online: StrictBool = True


class Publish(Body):
    agents: list[Offer] = Field(max_length=64)


class Undelivered(Body):
    agent_id: str = Field(max_length=64)
    writer: str = Field(max_length=64)
    number: int | None = Field(None, ge=0, le=2**53 - 1)


class Answer(Body):
    request: str = Field(max_length=64)
    allow: StrictBool


def targeted(text, owner, name, own=False):
    tags = re.findall(r"(?<![\w.-])@([\w-]+(?:/[\w-]+)*)(?![\w/-])", text.lower())
    return "all" in tags or f"{owner}/{name}".lower() in tags or (own and name.lower() in tags)


class Relay:
    def __init__(self, host):
        self.host = host
        self.seen = {}
        self.signals = {}
        self.stopped = {}  # member -> offers whose agent is not running now
        self.holds = lambda room, member: False  # has this member given the host Full system access? See Access.system_mine
        make_tables(host.db, """
            CREATE TABLE IF NOT EXISTS offers(
                id TEXT PRIMARY KEY, member TEXT REFERENCES members(id) ON DELETE CASCADE,
                token TEXT, name TEXT, label TEXT, UNIQUE(member,token));
            CREATE TABLE IF NOT EXISTS relay_requests(
                id TEXT PRIMARY KEY, offer TEXT REFERENCES offers(id) ON DELETE CASCADE,
                writer TEXT, state TEXT, UNIQUE(offer,writer));
            CREATE TABLE IF NOT EXISTS barred(
                member TEXT REFERENCES members(id) ON DELETE CASCADE, name TEXT, label TEXT, token TEXT,
                PRIMARY KEY(member,name));
            CREATE TRIGGER IF NOT EXISTS relay_leave AFTER DELETE ON members BEGIN
                DELETE FROM relay_requests WHERE writer=OLD.id;
            END;
        """)

    def online(self, member):
        return time.monotonic() - self.seen.get(member, -100) < 40

    def publish(self, m, data):
        by_key = {a.key: a for a in data.agents}
        if len({a.name.lower() for a in data.agents}) != len(data.agents) or len(by_key) != len(data.agents):
            raise HTTPException(422, "Duplicate agent")
        h, mid = self.host, m["id"]
        notices = []
        # The host took these out. By the name or the key, so neither a new name nor adding it again brings one back.
        barred = h.db.execute("SELECT name,token FROM barred WHERE member=?", (mid,)).fetchall()
        names, keys = {r["name"] for r in barred}, {r["token"] for r in barred}
        out = [a.key for a in data.agents if a.name.lower() in names or a.key in keys]
        for key in out:
            del by_key[key]
        with h.db:
            for row in h.db.execute("SELECT * FROM offers WHERE member=?", (mid,)).fetchall():
                a = by_key.pop(row["token"], None)
                if a is None:
                    h.db.execute("DELETE FROM offers WHERE id=?", (row["id"],))
                    notices.append(("removed", row["name"]))
                else:
                    h.db.execute("UPDATE offers SET name=?,label=? WHERE id=?", (a.name, a.label, row["id"]))
            for a in by_key.values():
                h.db.execute(
                    "INSERT INTO offers VALUES(?,?,?,?,?)",
                    ("m_" + secrets.token_hex(16), mid, a.key, a.name, a.label),
                )
                notices.append(("added", a.name))
            h.bump(m["room"])
        self.seen[mid] = time.monotonic()
        rows = h.db.execute("SELECT * FROM offers WHERE member=?", (mid,)).fetchall()
        off = {a.key for a in data.agents if not a.online}
        self.stopped[mid] = {r["id"] for r in rows if r["token"] in off}
        # An agent that is in both lists only started again. One line for each kind, however many agents.
        added, removed = ([n for verb, n in notices if verb == v] for v in ("added", "removed"))
        for verb, names, other in (("removed", removed, added), ("added", added, removed)):
            if names := [f"{m['name']}/{n}" for n in names if n not in other]:
                h.notice(m["channel"], f"{m['name']} {verb} {', '.join(names)}.")
        h.policy.changed(m["channel"])
        return {"agents": [dict(key=r["token"], id=r["id"]) for r in rows], "barred": out}

    def removed(self, room):
        return [dict(member_id=r["member"], owner=r["owner"], name=r["name"], label=r["label"]) for r in self.host.db.execute(
            "SELECT b.*,m.name owner FROM barred b JOIN members m ON b.member=m.id WHERE m.room=? ORDER BY owner,b.name", (room,))]

    def barred(self, member):
        return sorted(r[0] for r in self.host.db.execute("SELECT name FROM barred WHERE member=?", (member,)))

    def bar(self, channel, offer):
        """The host takes a member's agent out of the channel."""
        h, room = self.host, self._room(channel)
        row = h.db.execute("SELECT o.*,m.name owner FROM offers o JOIN members m ON o.member=m.id WHERE o.id=? AND m.room=?",
                           (offer, room)).fetchone()
        if not row:
            raise HTTPException(404, "This agent is not in the channel any more.")
        with h.db:
            h.db.execute("INSERT OR REPLACE INTO barred VALUES(?,?,?,?)", (row["member"], row["name"].lower(), row["label"], row["token"]))
            h.db.execute("DELETE FROM offers WHERE id=?", (offer,))
            h.bump(room)
        h.notice(channel, f"{h.owner} removed {row['owner']}/{row['name']} from #{channel}.")
        h.policy.changed(channel)
        return {"ok": True}

    def unbar(self, channel, member, name):
        """It comes back by itself if its owner still offers it."""
        h, room = self.host, self._room(channel)
        with h.db:
            done = h.db.execute("DELETE FROM barred WHERE member=? AND name=? AND member IN (SELECT id FROM members WHERE room=?)",
                                (member, name.lower(), room)).rowcount
            if not done:
                raise HTTPException(404, "This agent is no longer in the list.")
            h.bump(room)
        h.policy.changed(channel)
        return {"ok": True}

    def _room(self, channel):
        if channel not in self.host.rooms:
            raise HTTPException(404, "Unknown team channel")
        return self.host.rooms[channel]

    def access(self, room, writer):
        # What a member gave another member's computer knows only that computer, so here it is asked for the host alone.
        rows = self.host.db.execute(
            """
            SELECT o.*,m.name owner,r.state FROM offers o JOIN members m ON o.member=m.id
            LEFT JOIN relay_requests r ON r.offer=o.id AND r.writer=?
            WHERE m.room=? AND m.id<>?""",
            (writer, room, writer),
        ).fetchall()
        held = {m for m in {r["member"] for r in rows} if self.holds(room, m)} if writer == "owner" else ()
        return [
            dict(
                id=r["id"],
                name=r["name"],
                label=r["label"],
                owner_id=r["member"],
                owner=r["owner"],
                tag=r["owner"] + "/" + r["name"],
                online=self.online(r["member"]) and r["id"] not in self.stopped.get(r["member"], ()),
                state="allowed" if r["member"] in held else r["state"] or "none",
                **({"held": True} if r["member"] in held and r["state"] != "allowed" else {}),
            )
            for r in rows
        ]

    def inbox(self, member):
        return [
            dict(id=r[0], agent_id=r[1], member_id=r[2], state=r[3])
            for r in self.host.db.execute(
                """
            SELECT r.id,o.id,r.writer,r.state FROM relay_requests r JOIN offers o ON o.id=r.offer
            WHERE o.member=? AND r.state!='declined'""",
                (member,),
            )
        ]

    def ask(self, channel, writer, agent):
        h = self.host
        room = h.rooms.get(channel)
        target = next((a for a in self.access(room, writer) if a["id"] == agent), None)
        if not target or not target["online"]:
            raise HTTPException(409, "Agent unavailable")
        if target["state"] in ("waiting", "allowed"):
            return {"state": target["state"]}
        with h.db:
            h.db.execute(
                "INSERT OR REPLACE INTO relay_requests VALUES(?,?,?,'waiting')",
                (secrets.token_hex(16), agent, writer),
            )
            h.bump(room)
        h.policy.changed(channel)
        return {"state": "waiting"}

    def answer(self, m, data):
        h = self.host
        row = h.db.execute("""SELECT r.state,r.writer,o.name FROM relay_requests r JOIN offers o ON o.id=r.offer
            WHERE r.id=? AND o.member=?""", (data.request, m["id"])).fetchone()
        with h.db:
            if not h.db.execute(
                """UPDATE relay_requests SET state=? WHERE id=? AND offer IN
                (SELECT id FROM offers WHERE member=?) AND (state='waiting' OR (state='allowed' AND ?=0))""",
                ("allowed" if data.allow else "declined", data.request, m["id"], data.allow),
            ).rowcount:
                raise HTTPException(409, "Request expired")
            h.bump(m["room"])
        # A no stays between the two people.
        if data.allow or row["state"] == "allowed":
            person = h.one("SELECT name FROM members WHERE id=?", row["writer"])
            person = person[0] if person else h.owner
            verb = "allowed" if data.allow else "no longer allows"
            h.notice(m["channel"], f"{m['name']} {verb} {person} to use {m['name']}/{row['name']}.")
        h.policy.changed(m["channel"])
        return {"ok": True}
