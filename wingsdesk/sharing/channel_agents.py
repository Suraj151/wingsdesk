"""Channel membership uses stable local tag names. Access uses individual registrations."""
import secrets

from fastapi import HTTPException


class ChannelAgents:
    def __init__(self, host, previous):
        self.host = host
        db = host.db
        # Old installations exposed each running agent in every shared room.
        # Include registrations waiting for their first heartbeat after restart.
        existing = {}
        with db:
            if not host.one("SELECT 1 FROM sqlite_master WHERE type='table' AND name='channel_agents'"):
                db.execute("BEGIN")
                db.execute("""CREATE TABLE channel_agents(
                    room TEXT REFERENCES rooms ON DELETE CASCADE, name TEXT, version TEXT UNIQUE,
                    PRIMARY KEY(room,name))""")
                if host.rooms:
                    existing = previous()
                for room in host.rooms.values():
                    for name in existing:
                        self.insert(room, name)
            # Keep a record of each registration that received grants, even
            # after the agent goes offline. Removal must invalidate all of them.
            db.execute("""CREATE TABLE IF NOT EXISTS channel_registrations(
                room TEXT, name TEXT, agent TEXT, home TEXT DEFAULT '', PRIMARY KEY(room,name,agent),
                FOREIGN KEY(room,name) REFERENCES channel_agents ON DELETE CASCADE ON UPDATE CASCADE)""")
            if "home" not in {c[1] for c in db.execute("PRAGMA table_info(channel_registrations)")}:
                db.execute("ALTER TABLE channel_registrations ADD COLUMN home TEXT DEFAULT ''")
            # Map old grants before the wrappers reconnect. An offline agent can
            # already be removed by its owner during this interval.
            for key, agent in host.policy.running(existing).items():
                db.execute("""INSERT OR IGNORE INTO channel_registrations(room,name,agent)
                    SELECT room,name,? FROM channel_agents WHERE name=?""", (key, agent["name"]))
        self.refresh()

    def insert(self, room, name):
        self.host.db.execute("INSERT INTO channel_agents VALUES(?,?,?)",
                             (room, name, secrets.token_hex(16)))

    def refresh(self):
        # MCP tools can run on worker threads. Never use the host connection there.
        self.versions = {(r, n): v for r, n, v in self.host.db.execute(
            "SELECT room,name,version FROM channel_agents")}
        self.host.lists_changed()

    def private_names(self):
        return {n for n, a in self.host.policy.instances().items() if a.get("private_tools")}

    def names(self, room):
        return {name for r, name in self.versions if r == room} - self.private_names()

    def includes(self, room, name):
        return (room, name) in self.versions and name not in self.private_names()

    def choices(self, room):
        added = self.names(room)
        labels = {n: a["label"] for n, a in self.host.policy.instances().items() if a["state"] == "active" and not a.get("private_tools")}
        return [dict(name=name, label=labels.get(name, name), added=name in added, running=name in labels)
                for name in sorted(added | labels.keys())]

    def initial(self, room, names):
        active = {n for n, a in self.host.policy.instances().items() if a["state"] == "active" and not a.get("private_tools")}
        if not set(names) <= active:
            raise HTTPException(409, "An agent is no longer available. Check the list and try again.")
        for name in dict.fromkeys(names):
            self.insert(room, name)

    def renamed(self, old, new):
        """An agent keeps its channels and grants under a new name, such as claude-1 once a second Claude starts."""
        if old == new or not any(name == old for _, name in self.versions):
            return
        db = self.host.db
        with db:
            db.execute("DELETE FROM channel_agents WHERE name=? AND room IN (SELECT room FROM channel_agents WHERE name=?)", (new, old))
            db.execute("UPDATE channel_agents SET name=? WHERE name=?", (new, old))
            for room in {r for r, name in self.versions if name == old}:
                self.host.bump(room)
        self.refresh()

    def change(self, channel, name, add):
        host = self.host
        room = host.rooms.get(channel)
        if not room:
            raise HTTPException(404, "Unknown team channel")
        if self.includes(room, name) == add:
            return {"ok": True}
        with host.db:
            if add:
                self.initial(room, [name])
            else:
                ids = {r[0] for r in host.db.execute(
                    "SELECT agent FROM channel_registrations WHERE room=? AND name=?", (room, name))}
                key = host.policy.key_for(name)
                if key:
                    ids.add(key)
                host.db.executemany("""DELETE FROM agent_access WHERE agent=? AND
                    member IN (SELECT id FROM members WHERE room=?)""", ((i, room) for i in ids))
                host.db.execute("DELETE FROM channel_agents WHERE room=? AND name=?", (room, name))
            host.bump(room)
        self.refresh()
        host.policy.refresh_permissions()
        verb = "added" if add else "removed"
        where = "to" if add else "from"
        host.notice(channel, f"{host.owner} {verb} {host.owner}/{name} {where} #{channel}.")
        host.policy.changed(channel)
        return {"ok": True}
