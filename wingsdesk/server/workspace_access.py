"""Working in another member's copy of a workspace: asking, answering, reading and suggesting changes.

Everything travels as letters between the members' apps (sharing/letters.py). The app of the copy's owner decides:
its gate (workspace_gate.py) holds the rights and is the only one that reads or writes the folder. The member ID is
the verified one of the letter, never one written inside it.
"""
import asyncio
import json
import logging
import secrets
import sqlite3
import time

from fastapi import HTTPException
from wingsdesk.sharing.safe_db import make_tables, sound

log = logging.getLogger(__name__)
WAIT = 25        # Seconds for another member's app to answer
NOTE = 1000
STOPPED = "WingsDesk was closed there while it handled your change. Look at the file: if your change is missing, send it again."
RIGHTS = ("read", "create", "modify", "delete")


def text(value, size, name, need=False):
    if not isinstance(value, str) or len(value) > size or need and not value.strip():
        raise HTTPException(422, f"Invalid {name}")
    return value.strip()


def passing(error):
    """Not the letter's fault: no room on the disk, or the host is away. Handled again later, it works."""
    return isinstance(error, (OSError, sqlite3.OperationalError)) or getattr(error, "status_code", 0) in (429, 502, 503, 504)


class Access:
    def __init__(self, folder, gate, entries, execute, who, announce):
        """`entries(channel)`: the channel's workspaces; `execute(channel, method, path, data)`: the verified way to the
        host; `who(channel)` -> (room, own member ID, {member ID: name}); `announce(event)`: to the open pages."""
        self.folder = folder
        self.gate, self.entries, self.execute, self.who, self.announce = gate, entries, execute, who, announce
        self.waiting, self.locks = {}, {}
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "workspace-letters.sqlite3"
        sound(path, "workspace requests")
        path.touch(mode=0o600, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        make_tables(self.db, """
            CREATE TABLE IF NOT EXISTS seen(room TEXT PRIMARY KEY, number INTEGER);
            CREATE TABLE IF NOT EXISTS asks(room TEXT, workspace TEXT, member TEXT, note TEXT, at REAL,
                PRIMARY KEY(room,workspace,member));
            CREATE TABLE IF NOT EXISTS mine(room TEXT, workspace TEXT, owner TEXT, state TEXT, rights TEXT,
                PRIMARY KEY(room,workspace,owner));
            CREATE TABLE IF NOT EXISTS sent(ref TEXT PRIMARY KEY, room TEXT, workspace TEXT, owner TEXT, paths TEXT,
                note TEXT, state TEXT, reason TEXT, at REAL);
            CREATE TABLE IF NOT EXISTS received(link TEXT, request TEXT, ref TEXT, member TEXT, note TEXT,
                PRIMARY KEY(link,request));
            CREATE TABLE IF NOT EXISTS doing(room TEXT, number INTEGER, member TEXT, reply TEXT, PRIMARY KEY(room,number));
            CREATE TABLE IF NOT EXISTS served(registration TEXT PRIMARY KEY);
        """)

    def served(self, registration):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO served VALUES(?)", (registration,))

    def has_served(self, registration):
        return bool(self.db.execute("SELECT 1 FROM served WHERE registration=?", (registration,)).fetchone())

    async def row(self, channel, workspace):
        row = next((w for w in await self.entries(channel) if w["id"] == workspace), None)
        if not row:
            raise HTTPException(404, "Unknown workspace")
        return row

    async def linked(self, channel, workspace):
        row = await self.row(channel, workspace)
        if not row["linked"]:
            raise HTTPException(409, "This workspace has no folder here")
        return row["link_id"]

    async def write(self, channel, to, kind, **body):
        return await self.execute(channel, "POST", "letters", {"to": to, "kind": kind, "body": body})

    # --- Letters that arrived ---

    async def collect(self, channel):
        """Fetches and handles the letters that wait for this app."""
        room, me, people = self.who(channel)
        async with self.locks.setdefault(room, asyncio.Lock()):
            known = self.db.execute("SELECT number FROM seen WHERE room=?", (room,)).fetchone()
            after, told, later = known[0] if known else 0, False, False
            await self.finish(channel, room, people)
            while not later and (rows := await self.execute(channel, "GET", "letters", {"after": after})):
                for letter in rows:
                    if type(letter.get("id")) is not int or letter["id"] <= after:
                        return
                    number, sender, kind, body = letter["id"], letter.get("from"), letter.get("kind"), letter.get("body")
                    if sender in people and sender != me and isinstance(body, dict):
                        if kind == "change":  # noted first: files must not be written twice. finish() answers if the app ends now
                            with self.db:
                                self.db.execute("INSERT OR REPLACE INTO doing VALUES(?,?,?,?)",
                                                (room, number, sender, json.dumps({"ref": body.get("ref"), "error": STOPPED})))
                                self.db.execute("INSERT OR REPLACE INTO seen VALUES(?,?)", (room, number))
                        try:
                            told |= bool(await self.handle(channel, room, sender, kind, body, number))
                        except Exception as error:
                            log.warning("A letter could not be handled: %s", type(error).__name__)
                            if kind != "change" and passing(error):
                                later = True  # it waits at the host, and all after it
                                break
                    after = number
                    with self.db:  # last: a letter that a stop interrupted is handled again
                        self.db.execute("INSERT OR REPLACE INTO seen VALUES(?,?)", (room, after))
            if told:
                await self.announce({"type": "workspace_access", "channel": channel})

    async def finish(self, channel, room, people):
        """Answers the changes whose answer did not get away: the app ended meanwhile, or the host was not there."""
        for row in self.db.execute("SELECT * FROM doing WHERE room=? ORDER BY number", (room,)).fetchall():
            try:
                if row["member"] in people:
                    await self.write(channel, row["member"], "reply", **json.loads(row["reply"]))
            except Exception as error:
                if passing(error):
                    return
            self.done(room, row["number"])

    def done(self, room, number):
        with self.db:
            self.db.execute("DELETE FROM doing WHERE room=? AND number=?", (room, number))

    async def offer(self, channel, me, rows):
        """Tells the channel which workspaces this computer has a folder for, when that changed."""
        own = {w["id"] for w in rows if w["linked"]}
        if own != {w["id"] for w in rows if me in w.get("copies", [])}:
            await self.execute(channel, "POST", "copies", {"ids": sorted(own)})

    async def handle(self, channel, room, member, kind, body, number=0):
        workspace = body.get("workspace")
        if kind == "reply":
            future, owner = self.waiting.get(body.get("ref"), (None, None))
            if future and owner == member and not future.done():
                future.set_result(body)
                return False
            # Late: the asking call has ended, but a change of this person was handled after all.
            data = body.get("data")
            state = {"applied": "applied", "pending": "waiting"}.get(data.get("status") if isinstance(data, dict) else None, "declined")
            if not isinstance(body.get("ref"), str):
                return False
            with self.db:
                return bool(self.db.execute("UPDATE sent SET state=?,reason=? WHERE ref=? AND room=? AND owner=? AND state='waiting'",
                                            (state, text(body.get("error") or "", NOTE, "answer"), body["ref"], room, member)).rowcount)
        if not isinstance(workspace, str):
            return False
        if kind == "answer":
            await self.row(channel, workspace)
            rights = body.get("rights")
            clean = {k: rights.get(k) is True for k in RIGHTS} | {"review": rights.get("review") if rights.get("review") in ("end", "full") else "before"} if isinstance(rights, dict) else None
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO mine VALUES(?,?,?,?,?)",
                                (room, workspace, member, "allowed" if clean else "declined", json.dumps(clean)))
            return True
        if kind == "result":
            paths = body.get("applied")
            with self.db:
                self.db.execute("UPDATE sent SET state=?,reason=? WHERE ref=? AND room=? AND owner=?",
                                ("applied" if paths else "declined", text(body.get("reason", ""), NOTE, "reason"), body.get("ref"), room, member))
            return True
        link = await self.linked(channel, workspace)
        if kind == "ask":
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO asks VALUES(?,?,?,?,?)",
                                (room, workspace, member, text(body.get("note", ""), NOTE, "note"), time.time()))
            return True
        if kind not in ("files", "read", "change"):
            return False
        reply = {"ref": body.get("ref")}
        try:
            if kind == "files":
                reply["data"] = await asyncio.to_thread(self.gate.files, link, member, body.get("folder") or "")
            elif kind == "read":
                reply["data"] = await asyncio.to_thread(self.gate.read, link, member, body.get("path"))
            else:
                agent, note = text(body.get("agent", ""), 64, "agent"), text(body.get("note", ""), NOTE, "note")
                done = await asyncio.to_thread(lambda: self.gate.submit(link, member, body.get("files"), agent=agent))
                reply.update(data={"status": done["status"], "paths": done["paths"]}, workspace=workspace, agent=agent)
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO received VALUES(?,?,?,?,?)",
                                    (link, done["id"], body.get("ref"), member, note))
        except Exception as error:  # the gate's sentences are meant for people; anything else stays here
            said = getattr(error, "status", None)
            reply["error"] = str(error) if said else "The other app could not do this."
            if not said:
                log.warning("Workspace request failed: %s", type(error).__name__)
        if kind == "change":
            with self.db:
                self.db.execute("UPDATE doing SET reply=? WHERE room=? AND number=?", (json.dumps(reply), room, number))
        try:
            await self.write(channel, member, "reply", **reply)
        except HTTPException as error:
            if error.status_code != 413 or "data" not in reply:
                raise
            await self.write(channel, member, "reply", ref=reply["ref"], error="This is too much at once. Ask for one folder or a smaller file.")
        if kind == "change":
            self.done(room, number)
        return kind == "change"

    # --- The member who asks ---

    async def call(self, channel, owner, kind, **body):
        ref = secrets.token_hex(16)
        future = asyncio.get_running_loop().create_future()
        self.waiting[ref] = future, owner
        try:
            await self.write(channel, owner, kind, ref=ref, **body)
            reply = await asyncio.wait_for(future, WAIT)
        except asyncio.TimeoutError:
            name = self.who(channel)[2].get(owner, "The other member")
            if kind == "change":
                self.note_sent(ref, channel, body, owner, "waiting")
                await self.announce({"type": "workspace_access", "channel": channel})
                return ref, {"status": "sent", "paths": [f.get("path") for f in body["files"]], "said": f"{name}’s app is not open. Your change waits there and is handled when it opens."}
            raise HTTPException(504, f"{name}’s app did not answer. It may be closed.") from None
        finally:
            self.waiting.pop(ref, None)
        data, short = reply.get("data"), lambda v: isinstance(v, str) and len(v) <= 1024
        if data is None:
            said = reply.get("error")
            raise HTTPException(409, said if short(said) and said else "Not possible now")
        # The other app is another person's computer: only the form that was asked for goes on to the page.
        if kind == "files":
            good = isinstance(data, list) and all(isinstance(f, dict) and short(f.get("path")) and type(f.get("size")) is int for f in data)
        elif kind == "read":
            good = isinstance(data, dict) and all(isinstance(data.get(k), str) for k in ("path", "text", "version"))
        else:
            good = isinstance(data, dict) and data.get("status") in ("applied", "pending") and isinstance(data.get("paths"), list) and all(map(short, data["paths"]))
        if not good:
            raise HTTPException(502, "The other app gave an answer that can’t be read.")
        return ref, data

    async def ask(self, channel, workspace, owner, note=""):
        room, me, people = self.who(channel)
        row = await self.row(channel, workspace)
        if owner == me or owner not in people or owner not in row.get("copies", []):
            raise HTTPException(404, "This member has no copy of the workspace")
        await self.write(channel, owner, "ask", workspace=workspace, note=text(note, NOTE, "note"))
        with self.db:
            self.db.execute("INSERT INTO mine VALUES(?,?,?,'waiting','null') ON CONFLICT DO UPDATE SET state=CASE state WHEN 'allowed' THEN state ELSE 'waiting' END",
                            (room, workspace, owner))
        await self.announce({"type": "workspace_access", "channel": channel})  # an agent may have asked, or another window
        return {"state": "waiting"}

    def note_sent(self, ref, channel, body, owner, state):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO sent VALUES(?,?,?,?,?,?,?,?,?)",
                            (ref, self.who(channel)[0], body["workspace"], owner, json.dumps([f.get("path") for f in body["files"]]),
                             body["note"], state, "", time.time()))

    async def copy(self, channel, workspace, owner):
        """Said at once, without waiting for the other app: the workspace was removed, or this member has none."""
        if owner not in (await self.row(channel, workspace)).get("copies", []):
            raise HTTPException(404, "This member has no copy of the workspace")

    async def files(self, channel, workspace, owner, folder=""):
        await self.copy(channel, workspace, owner)
        return (await self.call(channel, owner, "files", workspace=workspace, folder=folder))[1]

    async def read(self, channel, workspace, owner, path):
        await self.copy(channel, workspace, owner)
        return (await self.call(channel, owner, "read", workspace=workspace, path=text(path, 1024, "path", True)))[1]

    async def change(self, channel, workspace, owner, files, note="", agent=""):
        if not isinstance(files, list) or not 0 < len(files) <= 20 or any(not isinstance(f, dict) for f in files):
            raise HTTPException(422, "Send 1 to 20 files")
        note = text(note, NOTE, "note")
        await self.copy(channel, workspace, owner)
        ref, data = await self.call(channel, owner, "change", workspace=workspace, files=files, note=note, agent=agent)
        if data["status"] == "sent":
            return data
        self.note_sent(ref, channel, dict(workspace=workspace, files=files, note=note), owner, "applied" if data["status"] == "applied" else "waiting")
        await self.announce({"type": "workspace_access", "channel": channel})
        return data

    # --- The owner of the copy ---

    async def answer(self, channel, workspace, member, rights, ack_full=False):
        """`rights` None: declined, or taken back."""
        room, _, people = self.who(channel)
        link = await self.linked(channel, workspace)
        if rights is None:
            await asyncio.to_thread(self.gate.revoke, link, member)
        else:
            if member not in people:
                raise HTTPException(404, "This member left the channel")
            await asyncio.to_thread(self.gate.grant, link, member, rights, ack_full)
        with self.db:
            self.db.execute("DELETE FROM asks WHERE room=? AND workspace=? AND member=?", (room, workspace, member))
        await self.announce({"type": "workspace_access", "channel": channel})
        if member in people:
            await self.write(channel, member, "answer", workspace=workspace, rights=rights)
        return {"ok": True}

    def review(self, link, member):
        """Everything this member changed since the last look, each file with what was said about it."""
        result, said = self.gate.review(link, member), {}
        notes = {r["request"]: r["note"] for r in self.db.execute("SELECT request,note FROM received WHERE link=?", (link,))}
        for past in reversed(self.gate.view(link)["history"]):  # oldest first
            for path in past["open"] if past["member"] == member and notes.get(past["id"]) else ():
                said.setdefault(path, []).append(notes[past["id"]])
        for f in result["files"]:
            f["note"] = "\n".join(dict.fromkeys(said.get(f["path"], [])))
        return result

    async def decide(self, channel, workspace, request, paths, reason=""):
        link, reason = await self.linked(channel, workspace), text(reason, NOTE, "reason")
        result = await asyncio.to_thread(self.gate.decide, link, request, paths, reason)
        await self.announce({"type": "workspace_access", "channel": channel})
        row = self.db.execute("SELECT ref,member FROM received WHERE link=? AND request=?", (link, request)).fetchone()
        if row and row["member"] in self.who(channel)[2]:
            await self.write(channel, row["member"], "result", workspace=workspace, ref=row["ref"], applied=paths, reason=reason)
        return result

    async def view(self, channel):
        """What the Workspaces panel shows: every copy with its owner, and what waits for this person."""
        room, me, people = self.who(channel)
        mine = {(r["workspace"], r["owner"]): r for r in self.db.execute("SELECT * FROM mine WHERE room=?", (room,))}
        result = []
        rows = await self.entries(channel)
        await self.offer(channel, me, rows)
        for w in rows:
            copies = []
            for member in w.get("copies", []):
                if member != me and member in people:
                    got = mine.get((w["id"], member))
                    copies.append(dict(member=member, name=people[member], state=got["state"] if got else "none",
                                       rights=json.loads(got["rights"]) if got else None))
            asks = [dict(member=r["member"], name=people[r["member"]], note=r["note"], at=r["at"]) for r in self.db.execute(
                "SELECT * FROM asks WHERE room=? AND workspace=? ORDER BY at", (room, w["id"])) if r["member"] in people]
            own = await asyncio.to_thread(self.gate.view, w["link_id"]) if w["linked"] else {"grants": [], "requests": [], "history": []}
            notes = {r["request"]: r["note"] for r in self.db.execute("SELECT request,note FROM received WHERE link=?", (w["link_id"],))}
            for group in ("grants", "requests", "history"):
                own[group] = [dict(r, name=people.get(r["member"], "Someone who left")) for r in own.get(group, [])]
            for r in own["requests"]:
                r["note"] = notes.get(r["id"], "")
            sent = [dict(ref=r["ref"], owner=people.get(r["owner"], ""), paths=json.loads(r["paths"]), note=r["note"], state=r["state"],
                         reason=r["reason"], at=r["at"]) for r in self.db.execute(
                "SELECT * FROM sent WHERE room=? AND workspace=? ORDER BY at DESC LIMIT 10", (room, w["id"]))]
            result.append(dict(id=w["id"], name=w["name"], linked=w["linked"], link_id=w["link_id"], copies=copies, asks=asks, sent=sent, **own))
        return {"me": people.get(me, ""), "workspaces": result}
