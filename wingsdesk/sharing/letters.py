"""Letters between the apps of a channel's members, and who has a copy of which workspace.

The host only keeps a letter until its addressee has fetched it. Sender and addressee are the verified member IDs of
the connection. What a letter asks for is decided by the addressee's own app, never here.
"""
import json
import re
import time

from fastapi import HTTPException

from wingsdesk.sharing.safe_db import make_tables

SIZE, WAITING, BYTES = 3_000_000, 200, 12_000_000   # One letter; for one addressee: letters and bytes
AGE = 7 * 24 * 3600
KIND = re.compile(r"[a-z]{2,16}")
ID = re.compile(r"[a-f0-9]{32}")


class Letters:
    def __init__(self, db):
        self.db = db
        make_tables(db, """
            CREATE TABLE IF NOT EXISTS workspace_names(
                id TEXT PRIMARY KEY, scope TEXT, name TEXT COLLATE NOCASE, UNIQUE(scope,name));
            CREATE TABLE IF NOT EXISTS letters(id INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT, sender TEXT,
                target TEXT, kind TEXT, body TEXT, at REAL);
            CREATE INDEX IF NOT EXISTS letters_target ON letters(room,target,id);
            CREATE TABLE IF NOT EXISTS workspace_copies(room TEXT, member TEXT, workspace TEXT,
                PRIMARY KEY(room,member,workspace));
            CREATE TRIGGER IF NOT EXISTS letters_leave AFTER DELETE ON members BEGIN
                DELETE FROM letters WHERE sender=OLD.id OR target=OLD.id;
                DELETE FROM workspace_copies WHERE member=OLD.id;
            END;
        """)

    def members(self, room):
        return {"owner"} | {r[0] for r in self.db.execute("SELECT id FROM members WHERE room=?", (room,))}

    def send(self, room, sender, data):
        target, kind, body = data.get("to"), data.get("kind"), data.get("body")
        if not isinstance(target, str) or target == sender or target not in self.members(room):
            raise HTTPException(404, "Unknown member")
        if not isinstance(kind, str) or not KIND.fullmatch(kind) or not isinstance(body, dict):
            raise HTTPException(422, "Invalid letter")
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        with self.db:
            self.db.execute("DELETE FROM letters WHERE at<?", (time.time() - AGE,))
            count, size = self.db.execute("SELECT count(*),coalesce(sum(length(body)),0) FROM letters WHERE room=? AND target=?",
                                          (room, target)).fetchone()
            own, own_size = self.db.execute("SELECT count(*),coalesce(sum(length(body)),0) FROM letters WHERE room=? AND target=? AND sender=?",
                                            (room, target, sender)).fetchone()
            # One member may take half of the box, so the others can still write.
            if (len(raw) > SIZE or count >= WAITING or size + len(raw) > BYTES
                    or own >= WAITING // 2 or own_size + len(raw) > max(BYTES // 2, SIZE)):
                raise HTTPException(413, "Too much is waiting for this member")
            # Never a number that was given before, also after this host went back to an older copy of its data: the other
            # apps remember how far they read. So numbers follow the clock; AUTOINCREMENT alone would count again.
            now = time.time()
            last = self.db.execute("SELECT seq FROM sqlite_sequence WHERE name='letters'").fetchone()
            number = max(int(now * 1000), last[0] + 1 if last else 1)
            self.db.execute("INSERT INTO letters(id,room,sender,target,kind,body,at) VALUES(?,?,?,?,?,?,?)",
                            (number, room, sender, target, kind, raw, now))
        return {"id": number}

    def newest(self, room, member):
        """The newest letter that waits for this member, 0 for none. Travels with the sync, so nobody has to ask."""
        return self.db.execute("SELECT coalesce(max(id),0) FROM letters WHERE room=? AND target=?", (room, member)).fetchone()[0]

    def fetch(self, room, member, data):
        """The next letters for this member. `after` is the last one the app has handled, so it can be forgotten."""
        after = data.get("after", 0)
        if type(after) is not int or after < 0:
            raise HTTPException(422, "Invalid position")
        with self.db:
            self.db.execute("DELETE FROM letters WHERE room=? AND target=? AND (id<=? OR at<?)",
                            (room, member, after, time.time() - AGE))
        rows, size = [], 0
        for number, sender, kind, body in self.db.execute(
                "SELECT id,sender,kind,body FROM letters WHERE room=? AND target=? ORDER BY id LIMIT 50", (room, member)):
            size += len(body)
            if rows and size > SIZE:
                break
            rows.append({"id": number, "from": sender, "kind": kind, "body": json.loads(body)})
        return rows

    def offer(self, room, member, data):
        """Which workspaces of this channel the member's app has a folder for. Never the folder."""
        ids = data.get("ids")
        if not isinstance(ids, list) or len(ids) > 200 or any(not isinstance(i, str) or not ID.fullmatch(i) for i in ids):
            raise HTTPException(422, "Invalid workspaces")
        known = {r[0] for r in self.db.execute("SELECT id FROM workspace_names WHERE scope=?", (room,))}
        with self.db:
            self.db.execute("DELETE FROM workspace_copies WHERE room=? AND member=?", (room, member))
            self.db.executemany("INSERT INTO workspace_copies VALUES(?,?,?)", [(room, member, i) for i in set(ids) & known])
        return {"ok": True}

    def copies(self, room):
        result = {}
        for member, workspace in self.db.execute("SELECT member,workspace FROM workspace_copies WHERE room=?", (room,)):
            result.setdefault(workspace, []).append(member)
        return result
