"""Working in another member's copy of a workspace: asking, answering, reading and suggesting changes.

Everything travels as letters between the members' apps (sharing/letters.py). The app of the copy's owner decides:
its gate (workspace_gate.py) holds the rights and is the only one that reads or writes the folder. The member ID is
the verified one of the letter, never one written inside it.
"""
import asyncio
from contextlib import closing
from .workspace_errors import public_error
import hashlib
import json
import logging
import os
import secrets
import sqlite3
import time

from fastapi import HTTPException
from wingsdesk.server import once, system_access, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_gate import REMOVED, REMOVED as GATE_REMOVED, off_link, off_workspace, removed_text
from wingsdesk.sharing.safe_db import make_tables, sound

log = logging.getLogger(__name__)
WAIT = 25        # Seconds for another member's app to answer
NOTE = 1000
WEEK = 7 * 24 * 3600   # Seconds. So long the host keeps a letter that waits: one that was handled can come again
KEEP = 90 * 24 * 3600  # Seconds a handled letter is remembered
MOST = 5000            # Handled letters remembered of one member. Those of the last week always stay
FULL = "Too many changes from you came here in the last 7 days. Send this one again in a few days, or ask the owner to make it."
TOLD, TOLD_SIZE = 200, 2_000_000  # Lines kept of what one person did for this one or undid, and characters of their file names
TOLD_TEXTS = 20  # Of these, the newest ones that keep their text for "Edit again", also within TOLD_SIZE
LISTED = 20      # Seconds the file names for the # list are kept
STOPPED = "WingsDesk was closed there while it handled your change. Look at the file: if your change is missing, send it again."
RIGHTS = ("read", "create", "modify", "delete")
OLDER = "The owner’s WingsDesk is older and can’t show changes yet."


def shaped(what, data):
    """One form for each view of a copy, whether the own app made it or another person's app sent it: only these fields,
    each of its kind. The agent's tool gives the same answer on every path."""
    s = lambda v: v if isinstance(v, str) else ""
    where = lambda f: dict(path=s(f.get("path")), repo_path=s(f.get("repo_path")), repo_kind=f.get("repo_kind") if f.get("repo_kind") in ("main", "submodule", "repo") else "main")
    if what == "changes":
        row = lambda f: {k: f[k] for k in ("path", "status", "staged", "unstaged") if isinstance(f.get(k), str)} | ({"folder": True} if f.get("folder") is True else {})
        return dict(changes=[row(f) for f in data["changes"]], cut=data.get("cut") is True, git=data.get("git") is not False)
    if what == "find":
        return dict(files=[where(f) for f in data["files"]], cut=data.get("cut") is True)
    if what == "search":
        pair = lambda x: isinstance(x, list) and len(x) == 2 and all(type(v) is int for v in x)
        line = lambda r: {k: r[k] for k in ("line", "text", "at", "size") if type(r.get(k)) is (str if k == "text" else int)} | (
            {"ranges": [list(x) for x in r["ranges"][:200]]} if isinstance(r.get("ranges"), list) and all(map(pair, r["ranges"][:200])) else {})
        return dict(files=[where(f) | dict(lines=[line(r) for r in f.get("lines", []) if isinstance(r, dict)][:50]) for f in data["files"]],
                    cut=data.get("cut") is True, regex=data.get("regex") is True)
    if what == "versions":
        if "versions" not in data:
            return dict(path=s(data.get("path")), kept=True, id=s(data.get("id")), text=s(data.get("text")))
        return dict(path=s(data.get("path")), kept=True, versions=[{k: v[k] for k in ("id", "at", "who", "size") if k in v} for v in data["versions"]
                                                                    if isinstance(v, dict)][:100])
    if what == "diff":
        return dict(path=s(data.get("path")), text="", version="", diff=s(data.get("diff")), cut=data.get("cut") is True, side=s(data.get("side")) or "all")
    return data


def text(value, size, name, need=False):
    if not isinstance(value, str) or len(value) > size or need and not value.strip():
        raise HTTPException(422, f"Invalid {name}")
    return value.strip()


def a_ref(value):
    return isinstance(value, str) and 0 < len(value) <= 64


def letter_key(room, sender, kind, body):
    """The same for a letter that comes a second time under another number, as the host went back to an older copy
    (sharing/letters.py). None: it does no harm twice, or it is from an older app, which puts no mark in it."""
    mark = {"change": "ref", "askedchange": "ref", "ask": "mark", "answer": "mark", "removed": "mark"}.get(kind) if isinstance(kind, str) else None
    if not mark or not isinstance(body, dict) or not a_ref(body.get(mark)):
        return None
    return hashlib.sha256(json.dumps([room, sender, kind, body[mark]]).encode()).hexdigest()


def passing(error):
    """Not the letter's fault: no room on the disk, or the host is away. Handled again later, it works."""
    return isinstance(error, (OSError, sqlite3.OperationalError)) or getattr(error, "status_code", 0) in (429, 502, 503, 504)


# Letters of somebody this app does not list yet, for one channel: how many, of one sender, how large together, how long.
UNLISTED_LETTERS, STRANGER_LETTERS, UNLISTED_BYTES, UNLISTED_AGE = 60, 20, 6_000_000, 600
TOLD_REMOVED, TOLD_RIGHTS = "removed", "rights"  # handle(): a permission ended or changed. Told at once, never merged with other news


def told_rights(grant):
    """A stored permission as its member hears of it. None for none."""
    return {k: grant[k] for k in (*RIGHTS, "review", "exceptions")} if grant and "revision" in grant else None


class Access:
    def __init__(self, folder, gate, entries, execute, who, announce, latest=lambda channel: 0, whose=None, request=None):
        """`entries(channel)`: the channel's workspaces; `execute(channel, method, path, data)`: the verified way to the
        host; `who(channel)` -> (room, own member ID, {member ID: name}); `announce(event)`: to the open pages."""
        from wingsdesk.server.terminal_requests import Pairings
        from .workspace_transfer import Uploads
        self.uploads = Uploads()
        self.pairings = Pairings(self)
        self.folder = folder
        self.gate, self.entries, self.execute, self.who, self.announce = gate, entries, execute, who, announce
        self.whose = whose or who  # the same, and in a private channel only this person
        self.request = request  # (channel, message, member, agent) -> who asks this member's agent with that message
        self.latest = latest  # the number of the newest message: what was written before or after, whatever the clocks say
        self.changing = {}  # ref -> the task that sends this suggestion
        self.waiting, self.locks, self.listed, self.moving = {}, {}, {}, set()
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
            CREATE TABLE IF NOT EXISTS handled(letter TEXT PRIMARY KEY, room TEXT, sender TEXT, number INTEGER, reply TEXT, at REAL);
            CREATE INDEX IF NOT EXISTS handled_sender ON handled(room,sender,at);
            CREATE TABLE IF NOT EXISTS told(ref TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS answers(ref TEXT PRIMARY KEY, applied TEXT);
            CREATE TABLE IF NOT EXISTS kept(ref TEXT PRIMARY KEY, files TEXT);
            CREATE TABLE IF NOT EXISTS asked(link TEXT, request TEXT, number INTEGER, PRIMARY KEY(link,request));
            CREATE TABLE IF NOT EXISTS changed(room TEXT, workspace TEXT, member TEXT, number INTEGER, PRIMARY KEY(room,workspace,member));
            CREATE TABLE IF NOT EXISTS served(registration TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS system_asks(room TEXT, workspace TEXT, member TEXT, note TEXT, at REAL, PRIMARY KEY(room,member));
            CREATE TABLE IF NOT EXISTS system_mine(room TEXT, owner TEXT, state TEXT, id TEXT, until REAL, PRIMARY KEY(room,owner));
            CREATE TABLE IF NOT EXISTS unlisted(room TEXT, number INTEGER, channel TEXT, sender TEXT, kind TEXT, body TEXT, at REAL,
                PRIMARY KEY(room,number));
            CREATE TABLE IF NOT EXISTS askers(registration TEXT PRIMARY KEY, channel TEXT, member TEXT);
        """)
        with self.db:
            self.forget_unlisted()
        self.on_rights = None  # called after a level ended or began: open files learn it at once
        self.watching = None
        self.watched = False
        self.closed = set()  # ended grants whose terminals and pages are done; the member is not told yet
        self.pairings.standing = self.system_now
        system_access.present[os.path.realpath(folder)] = self.here

    # --- Full system access: over the stored level, see system_access.py ---

    def here(self, grant):
        """Is the holder in that channel now, as the person who was allowed? See system_access.reason."""
        try:
            room, me, people = self.who(workspaces.scope_channel(grant["scope"]))
        except Exception:
            return "the channel can't be checked now", False
        if (room, me) != (grant["room"], grant["me"]):
            return "the channel is another one", True
        if "owner" not in (me, grant["member"]) or people.get(grant["member"]) != grant["name"]:
            return "the member left or has another name", True
        return "", False

    def system_now(self, channel, member):
        """The grant that this member of the channel holds on this computer now, or None."""
        try:
            room, me, people = self.who(channel)
            if member not in people or member == me:
                return None
            with closing(workspaces.database(self.folder)) as db:
                return system_access.held(db, room, me, member)
        except Exception as error:
            log.debug("Full system access was not found: %s", type(error).__name__)
            return None

    def system_name(self, channel, member, key, number, agent):
        """The holder's name, only if this message was an order to this agent under the grant `key` and that one still counts."""
        grant = self.system_now(channel, member)
        if not grant or not isinstance(key, str) or grant["id"] != key:
            return ""
        with closing(workspaces.database(self.folder)) as db:
            return grant["name"] if system_access.ordered(db, channel, number, agent, member) else ""

    def system_note(self, key, what, detail):
        """Into the list of what a co-owner did here. What is done already must not fail because of it."""
        try:
            with closing(workspaces.database(self.folder)) as db, db:
                system_access.note(db, key, what, detail)
        except sqlite3.Error as error:
            log.warning("Not noted what a co-owner did: %s", type(error).__name__)

    def system_log(self, channel):
        """For the owner: who held Full system access here, and what they did with it, newest first."""
        room, me, _ = self.who(channel)
        with closing(workspaces.database(self.folder)) as db:
            rows = [r for kind in (2, 1, 0) for r in db.execute(
                f"""SELECT l.at,l.what,l.detail,g.name,l.rowid FROM system_log l JOIN system_grants g ON g.id=l.grant_id
                    WHERE g.room=? AND g.me=? AND {system_access.KINDS}=? ORDER BY l.rowid DESC LIMIT 200""", (room, me, kind))]
        return [dict(at=r[0], what="did" if r[1] == "gave" else r[1], detail=r[2], name=r[3]) for r in sorted(rows, key=lambda r: -r[4])]

    def asked(self, room):
        """The open requests for a workspace of this computer in this channel. Not those for Full system access."""
        return [dict(r) for r in self.db.execute("SELECT workspace,member,note,at FROM asks WHERE room=? ORDER BY at", (room,))]

    def system_unsure(self, key):
        """This grant runs, but the channel can't be asked now, as right after a start of the app."""
        with closing(workspaces.database(self.folder)) as db:
            return any(why and not final for g in system_access.running(db) if g["id"] == key for why, final in [system_access.reason(db, g)])

    def system_order(self, channel, member, number, agent, key):
        """Notes at receipt that this message of the holder is an order to this agent. -> whether it counts."""
        grant = self.system_now(channel, member)
        if not grant or grant["id"] != key or type(number) is not int or not 0 < number < 2**53:
            return False
        with closing(workspaces.database(self.folder)) as db:
            system_access.order(db, key, channel, number, agent)
        return True

    async def system_stopped(self, channel, key, number, agent, result):
        with closing(workspaces.database(self.folder)) as db:
            said = system_access.stopped(db, key, channel, number, agent, result) if isinstance(
                key, str) and type(number) is int and 0 < number < 2**53 else None
        if said == "new":
            await self.announce({"type": "workspace_access", "channel": channel})
        return said

    async def system_stop_anyway(self, channel, key, number, agent):
        room, me, _ = self.who(channel)
        if not isinstance(key, str) or not isinstance(agent, str) or type(number) is not int or not 0 < number < 2**53:
            raise HTTPException(422, "Unknown work")
        with closing(workspaces.database(self.folder)) as db:
            if not system_access.stop_anyway(db, room, me, key, number, agent):
                raise HTTPException(404, "This work is over or already being stopped.")
        await self.announce({"type": "workspace_access", "channel": channel})
        return {"ok": True}

    def system_mine(self, room, owner):
        row = self.db.execute("SELECT * FROM system_mine WHERE room=? AND owner=?", (room, owner)).fetchone()
        return row if row and (row["state"] != "given" or not row["until"] or row["until"] > time.time()) else None

    def system_held(self, room, owner):
        """Does this person hold Full system access on this member's computer, as far as that one has said?"""
        row = self.system_mine(room, owner)
        return bool(row) and row["state"] == "given"

    async def system_give(self, channel, workspace, member, wanted):
        room, me, people = self.who(channel)
        minutes = wanted.get("minutes") if isinstance(wanted, dict) and set(wanted) == {"minutes"} else None
        if type(minutes) is not int or not 0 <= minutes <= system_access.MAX_MINUTES:
            raise HTTPException(422, "Choose 1 to 1440 whole minutes, or until you end it.")
        if member not in people or member == me:
            raise HTTPException(404, "This member left the channel")
        if "owner" not in (me, member):
            raise HTTPException(403, "Only available with the person who hosts this channel")
        link = await self.linked(channel, workspace)
        if await asyncio.to_thread(off_link, self.gate.data, link):
            raise HTTPException(403, removed_text(channel))
        with closing(workspaces.database(self.folder)) as db:
            before = system_access.held(db, room, me, member)
            grant = system_access.give(db, link=link, room=room, me=me, member=member, name=people[member], channel=channel,
                                       workspace=workspace, minutes=minutes)
        if before:
            await self.pairings.end_standing(before["id"])
        with self.db:
            self.db.execute("DELETE FROM asks WHERE room=? AND member=?", (room, member))
            self.db.execute("DELETE FROM system_asks WHERE room=? AND member=?", (room, member))
        self.watch()
        await self.system_changed(channel)
        try:
            await self.write(channel, member, "system", step="given", workspace=workspace, id=grant["id"], until=grant["until"])
        except BaseException:  # the owner is told that it failed, so nothing may stay open
            await self.system_stop(grant, "the member could not be told")
            raise
        return {"ok": True, "system": system_access.shown(grant)}

    async def system_changed(self, channel, removed=False):
        if self.on_rights:
            await self.on_rights()
        from wingsdesk.server import state
        if state.sharing:
            state.sharing.policy.held.clear()
        await self.announce({"type": "workspace_access", "channel": channel, TOLD_REMOVED if removed else TOLD_RIGHTS: True})

    async def system_stop(self, grant, why):
        """Ends it here first, then closes what runs under it, then tells the member."""
        again = grant["id"] in system_access.over  # ended before, but it was not on the disk yet
        try:
            with closing(workspaces.database(self.folder)) as db:
                done = system_access.end(db, grant["id"], why)
        except Exception as error:
            log.warning("The end of a Full system access is not saved yet: %s", type(error).__name__)
            system_access.over.add(grant["id"])  # also when the database could not even be opened. The watcher saves it later
            grant["unsaved"] = not system_access.unmark(self.folder, grant["id"])  # without its mark it is over after a restart too
            done = not again
        if not done:
            return False
        await self.system_close(grant)
        self.watch()
        return True

    async def system_close(self, grant):
        self.closed.add(grant["id"])
        await self.pairings.end_standing(grant["id"])
        channel = workspaces.scope_channel(grant["scope"])
        try:
            from wingsdesk.server import co_owner
            await co_owner.ended(channel, grant, await self.system_lent(grant["id"], grant["scope"]))
        except Exception:  # each of them is checked again before it does something
            log.exception("What a co-owner started could not be ended")
        await self.system_changed(channel, removed=True)
        await self.system_tell(grant)

    def system_counts(self, key):
        """Does what a co-owner gave under this grant still count? Any thread."""
        try:
            with closing(workspaces.database(self.folder)) as db:
                return system_access.counts(db, key)
        except Exception as error:
            log.warning("What a co-owner gave could not be checked: %s", type(error).__name__)
            return False

    def system_gone(self, room, keys):
        """Those of these grants of this channel that are over for good."""
        with closing(workspaces.database(self.folder)) as db:
            return [key for key in keys if db.execute("SELECT 1 FROM system_grants WHERE id=? AND room=?", (key, room)).fetchone() and system_access.gone(db, key)]

    def system_over(self, member):
        """Has this person no access here any more, for good? False while only the channel can't be asked now. Any thread."""
        with closing(workspaces.database(self.folder)) as db:
            return all(system_access.gone(db, r[0]) for r in db.execute("SELECT id FROM system_grants WHERE member=? AND ended IS NULL", (member,)).fetchall())

    async def system_lent(self, key, scope):
        """The permissions for workspaces that a co-owner gave under this grant end. -> [(member, workspace)] in this scope"""
        ended = []
        for row in await asyncio.to_thread(self.gate.lent, key):
            channel, member, workspace = workspaces.scope_channel(row["scope"]), row["member"], row["workspace"]
            try:
                room, _, people = self.who(channel)
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO changed VALUES(?,?,?,?)", (room, workspace, member, self.latest(channel)))
                if member in people:
                    if row["scope"] == scope:
                        ended.append((people[member], (await self.row(channel, workspace))["name"]))
                    await self.write(channel, member, "answer", workspace=workspace, rights=told_rights(row["rights"]))
                    for request in row["dropped"]:
                        await self.result(channel, workspace, row["link"], request, [], "The permission ended before this was answered.")
            except Exception as error:  # it has ended here; their app reads it at its next use
                log.warning("A member was not told that a permission ended: %s", type(error).__name__)
        return ended

    async def system_tell(self, grant):
        channel = workspaces.scope_channel(grant["scope"])
        try:
            room, _, people = self.who(channel)
            if room == grant["room"] and grant["member"] in people:
                asked = bool(self.db.execute("SELECT 1 FROM system_asks WHERE room=? AND member=?", (room, grant["member"])).fetchone())
                await self.write(channel, grant["member"], "system", step="end", workspace=grant["workspace"], id=grant["id"], asked=asked)
        except Exception as error:
            if getattr(error, "status_code", 0) not in (403, 404, 410):
                return  # tried again by the watcher. The access itself has ended.
        try:
            with closing(workspaces.database(self.folder)) as db:
                system_access.told(db, grant["id"])
            self.closed.discard(grant["id"])
        except sqlite3.Error as error:
            log.warning("Not noted that a member was told: %s", type(error).__name__)

    async def system_end(self, channel, member, side=""):
        """Either of the two ends it. Two people can have given it to each other: `side` "given" ends what this member holds
        here, "held" what this person holds there; without it the first of the two that there is."""
        room, me, people = self.who(channel)
        with closing(workspaces.database(self.folder)) as db:
            mine = [g for g in system_access.running(db) if (g["room"], g["me"], g["member"]) == (room, me, member)]
        if side not in ("", "given", "held"):
            raise HTTPException(422, "Unknown side")
        asked = held = None
        if side != "held":
            for grant in mine:
                await self.system_stop(grant, "ended by the owner")
            with self.db:
                asked = self.db.execute("DELETE FROM system_asks WHERE room=? AND member=?", (room, member)).rowcount
        unsaved = any(grant.get("unsaved") for grant in mine)
        if side == "held" or not side and not mine and not asked:
            held = self.db.execute("SELECT id FROM system_mine WHERE room=? AND owner=?", (room, member)).fetchone()
        if member in people and member != me:
            if asked and not mine:
                try:
                    await self.write(channel, member, "system", step="end", workspace="", id="")
                except HTTPException as error:  # the answer to an ask: it gives nothing, so it must not undo the owner's no
                    log.warning("A member was not told of a no: %s", error.status_code)
            if held:
                await self.write(channel, member, "system", step="drop", workspace="", id=held["id"] or "")  # first: only their app can end it
                with self.db:
                    self.db.execute("DELETE FROM system_mine WHERE room=? AND owner=? AND id=?", (room, member, held["id"]))
                await self.system_changed(channel, removed=True)
        if unsaved:
            raise HTTPException(507, "The access has ended, but this computer could not save that. It could count again after a restart of "
                                "WingsDesk. Free some space on the disk, then end it again.")
        return {"ok": True}

    def watch(self):
        """Ends what is over, also when nobody looks. Runs only while something has to be watched."""
        self.watched = True
        if self.watching is None or self.watching.done():
            self.watching = asyncio.create_task(self.system_watch())

    async def system_watch(self):
        tries = 0
        while True:
            try:
                with closing(workspaces.database(self.folder)) as db:
                    running, owed = system_access.running(db), system_access.owed(db)
                    over = [(g, why) for g in running for why, final in [system_access.reason(db, g)] if why and final]
                for grant, why in over:
                    await self.system_stop(grant, why)
                for grant in owed:
                    if grant["id"] not in self.closed:  # it ended with its folder or tag, or before the app was started again
                        await self.system_close(grant)
                    elif tries % 15 == 14:
                        await self.system_tell(grant)
                if not running and not owed and not over:
                    return
            except Exception as error:
                log.warning("Full system access was not looked at: %s", type(error).__name__)
            tries += 1
            await asyncio.sleep(1)

    async def system_letter(self, channel, room, member, body):
        _, me, _ = self.who(channel)
        step, key = body.get("step"), body.get("id")
        if "owner" not in (me, member) or key is not None and (not isinstance(key, str) or len(key) > 32):
            return False
        if step == "ask":
            try:
                link = await self.linked(channel, body.get("workspace"))
            except HTTPException as error:
                if error.status_code not in (404, 409):
                    raise
                link = None
            if not link or await asyncio.to_thread(off_link, self.gate.data, link):
                await self.write(channel, member, "system", step="end", workspace="", id="")  # nobody can answer it: said, not left waiting
                return False
            if grant := self.system_now(channel, member):  # its answer was lost
                await self.write(channel, member, "system", step="given", workspace=body["workspace"], id=grant["id"], until=grant["until"])
                return False
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO system_asks VALUES(?,?,?,?,?)",
                                (room, body["workspace"], member, text(body.get("note", ""), NOTE, "note"), time.time()))
            await self.write(channel, member, "system", step="got", workspace=body["workspace"])
            return True
        if step == "drop":
            with closing(workspaces.database(self.folder)) as db:
                mine = [g for g in system_access.running(db) if (g["room"], g["me"], g["member"]) == (room, me, member)]
            for grant in mine:
                await self.system_stop(grant, "ended by the member")
            with self.db:
                self.db.execute("DELETE FROM system_asks WHERE room=? AND member=?", (room, member))
            return True
        with self.db:
            if step == "got":  # the letter with the end of an older access can have taken the line of the new request away
                return bool(self.db.execute("INSERT INTO system_mine VALUES(?,?,'waiting','',0) ON CONFLICT DO UPDATE SET state='waiting' WHERE state='sent'",
                                            (room, member)).rowcount)
            if step == "given":
                until = body.get("until")
                if not key or type(until) not in (int, float) or not 0 <= until < 1e11:
                    return False
                self.db.execute("INSERT OR REPLACE INTO system_mine VALUES(?,?,'given',?,?)", (room, member, key, until))
                self.db.execute("DELETE FROM mine WHERE room=? AND owner=? AND state='waiting'", (room, member))  # answered with it: can be asked again later
                return TOLD_RIGHTS
            if step == "end":
                # Not a later one that is already here, nor a new request that waits there
                if key and body.get("asked") is True:
                    done = self.db.execute("DELETE FROM system_mine WHERE room=? AND owner=? AND state='given' AND id=?", (room, member, key)).rowcount
                    return TOLD_REMOVED if done else False
                done = self.db.execute("DELETE FROM system_mine WHERE room=? AND owner=? AND (state<>'given' OR id=?)", (room, member, key or "")).rowcount
                return TOLD_REMOVED if done else False
        return False

    def served(self, registration):
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO served VALUES(?)", (registration,))

    def asked_by(self, registration, channel, member):
        """The last request this app woke the agent for, in a message or a job of any shared channel."""
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO askers VALUES(?,?,?)", (registration, channel, member))

    def asker(self, registration):
        return tuple(self.db.execute("SELECT channel,member FROM askers WHERE registration=?", (registration,)).fetchone() or ())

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
        return await self.execute(channel, "POST", "letters", {"to": to, "kind": kind, "body": {"mark": secrets.token_hex(16), **body}})

    # --- Letters that arrived ---

    async def collect(self, channel):
        """Fetches and handles the letters that wait for this app. -> False: something still waits and has to be tried again"""
        room = self.who(channel)[0]
        async with self.locks.setdefault(room, asyncio.Lock()):
            here, me, people = self.who(channel)
            if here != room or me not in people:  # right after a start the members are not known yet: the letters wait at the host
                return False
            known = self.db.execute("SELECT number FROM seen WHERE room=?", (room,)).fetchone()
            after, told = known[0] if known else 0, False
            owed = await self.finish(channel, room, people)
            try:
                more, later = await self.release(channel, room, people)
                told |= more
                while not later and (rows := await self.execute(channel, "GET", "letters", {"after": after})):
                    here, me, people = self.who(channel)  # somebody can have joined while they were on their way
                    if here != room or me not in people:
                        return False
                    more, later = await self.release(channel, room, people)
                    told |= more
                    for letter in () if later else rows:
                        if type(letter.get("id")) is not int or letter["id"] <= after:
                            return
                        number, sender, kind, body = letter["id"], letter.get("from"), letter.get("kind"), letter.get("body")
                        once, stranger = None, False
                        if isinstance(sender, str) and sender != me and isinstance(body, dict):
                            if sender in people:
                                once, more, later = await self.one(channel, room, people, number, sender, kind, body)
                                told |= more
                                if later:  # it waits at the host, and all after it
                                    break
                            else:
                                stranger = isinstance(kind, str)
                        after = number
                        with self.db:  # last: a letter that a stop interrupted is handled again
                            if stranger:
                                self.keep_unlisted(channel, room, number, sender, kind, body)
                            self.position(room, after)
                            self.note_handled(once, room, sender, number)
                return not later and not owed
            finally:  # what was handled is told, also if asking for more was refused: the next try no longer finds it
                if told:
                    await self.announce({"type": "workspace_access", "channel": channel})

    async def one(self, channel, room, people, number, sender, kind, body):
        """Handles one letter of a listed member. -> (its key for note_handled, whether the pages have to be told,
        whether it could not be done now and has to wait)"""
        once, told = letter_key(room, sender, kind, body), False
        change = kind in ("change", "askedchange")
        if change and not once:
            log.warning("A change without a proper number was left out")
            return None, False, False
        before = self.handled(once, sender, body)
        if change:  # noted first: files must not be written twice. finish() answers if the app ends now
            reply = before["reply"] if before else json.dumps({"ref": body.get("ref"), "error": STOPPED})
            with self.db:
                if not self.note_handled(once, room, sender, number, reply):  # not done, as it could not be told from a new one later
                    once, reply = None, json.dumps({"ref": body["ref"], "error": FULL})
                    before = {"reply": reply}
                self.db.execute("INSERT OR REPLACE INTO doing VALUES(?,?,?,?)", (room, number, sender, reply))
                self.position(room, number)
        try:
            if before:  # it comes again, as the host went back to an older copy (the files, or the permission, can be others by now), or the list is full
                await self.finish(channel, room, people)
                done = False
            else:
                done = await self.handle(channel, room, sender, kind, body, number)
            if done in (TOLD_REMOVED, TOLD_RIGHTS):  # never waits for the letters behind it
                await self.announce({"type": "workspace_access", "channel": channel, done: True})
            else:
                told = bool(done)
        except Exception as error:
            log.warning("A letter could not be handled: %s", type(error).__name__)
            if not change and passing(error):
                return once, told, True
        return once, told, False

    def position(self, room, number):
        """How far this app has read. Never back: a letter that was kept has a lower number than those behind it."""
        self.db.execute("INSERT INTO seen VALUES(?,?) ON CONFLICT DO UPDATE SET number=max(number,excluded.number)", (room, number))

    # Somebody joins and writes at once: the letter can be here before this app lists them. It is kept, unread and with no
    # effect, until they are listed. Few, small and not for long, as this app can't say yet who that is.

    def keep_unlisted(self, channel, room, number, sender, kind, body):
        """In the caller's transaction, together with the position."""
        raw = json.dumps(body)
        self.forget_unlisted()
        count, size, own, own_size = self.db.execute("""SELECT count(*),coalesce(sum(length(body)),0),coalesce(sum(sender=:s),0),
            coalesce(sum(CASE WHEN sender=:s THEN length(body) END),0) FROM unlisted WHERE room=:r""", dict(r=room, s=sender)).fetchone()
        if (len(sender) > 64 or len(kind) > 32 or count >= UNLISTED_LETTERS or own >= STRANGER_LETTERS
                or size + len(raw) > UNLISTED_BYTES or own_size + len(raw) > UNLISTED_BYTES // 2):
            log.warning("A letter of somebody who is not listed was left out")
            return
        self.db.execute("INSERT OR IGNORE INTO unlisted VALUES(?,?,?,?,?,?,?)", (room, number, channel, sender, kind, raw, time.time()))

    def forget_unlisted(self):
        now = time.time()
        self.db.execute("DELETE FROM unlisted WHERE at<? OR at>?", (now - UNLISTED_AGE, now + 60))

    def ready(self, channel):
        """Is somebody listed now whose letter was kept?"""
        try:
            room, me, people = self.who(channel)
        except HTTPException:
            return False
        now = time.time()
        return any(r[0] in people for r in self.db.execute(
            "SELECT DISTINCT sender FROM unlisted WHERE room=? AND at BETWEEN ? AND ?", (room, now - UNLISTED_AGE, now + 60)))

    async def release(self, channel, room, people):
        """Handles the kept letters of those who are listed now, before anything newer of them. -> (told, later) as one()"""
        rows = self.db.execute("SELECT * FROM unlisted WHERE room=? ORDER BY number", (room,)).fetchall()
        if not rows:
            return False, False
        told, now = False, time.time()
        for row in rows:
            if row["sender"] not in people or not now - UNLISTED_AGE <= row["at"] <= now + 60:
                continue
            once, more, later = await self.one(channel, room, people, row["number"], row["sender"], row["kind"], json.loads(row["body"]))
            told |= more
            if later:
                return told, True
            with self.db:
                self.db.execute("DELETE FROM unlisted WHERE room=? AND number=?", (room, row["number"]))
                self.note_handled(once, room, row["sender"], row["number"])
        with self.db:
            self.forget_unlisted()
        return told, False

    def handled(self, letter, sender, body):
        """This letter, if it was here before. A version without this list kept only the changes that it took."""
        if row := letter and self.db.execute("SELECT reply FROM handled WHERE letter=?", (letter,)).fetchone():
            return row
        if letter and isinstance(body.get("ref"), str) and self.db.execute("SELECT 1 FROM received WHERE ref=? AND member=?", (body["ref"], sender)).fetchone():
            return {"reply": json.dumps({"ref": body["ref"], "data": {"status": "pending", "paths": []}})}  # its sender knows more

    def note_handled(self, letter, room, sender, number, reply=None):
        """-> False: there is no room for another letter of this member."""
        if not letter:
            return False
        now = time.time()
        if not self.db.execute("SELECT 1 FROM handled WHERE letter=?", (letter,)).fetchone():
            self.db.execute("DELETE FROM handled WHERE at<?", (now - KEEP,))
            over = self.db.execute("SELECT count(*) FROM handled WHERE room=? AND sender=?", (room, sender)).fetchone()[0] - MOST + 1
            if over > 0 and self.db.execute("""DELETE FROM handled WHERE letter IN (SELECT letter FROM handled WHERE room=? AND sender=? AND at<?
                    ORDER BY at LIMIT ?)""", (room, sender, now - WEEK, over)).rowcount < over:
                return False
        self.db.execute("""INSERT INTO handled VALUES(?,?,?,?,?,?) ON CONFLICT DO UPDATE SET number=excluded.number,
            reply=coalesce(excluded.reply,reply),at=excluded.at""", (letter, room, sender, number, reply, now))
        return True

    def answer_is(self, room, number, reply):
        """What the sender of this change is told, now and if it comes again. Then the names of many files, or a long reason, are not needed."""
        kept = json.dumps(reply)
        if len(kept) > 2000:
            kept = json.dumps({"ref": reply["ref"], **({"error": reply["error"][:300]} if "error" in reply else {"data": {"status": reply["data"]["status"], "paths": []}})})
        with self.db:
            self.db.execute("UPDATE doing SET reply=? WHERE room=? AND number=?", (json.dumps(reply), room, number))
            self.db.execute("UPDATE handled SET reply=? WHERE room=? AND number=?", (kept, room, number))

    async def finish(self, channel, room, people):
        """Answers the changes whose answer did not get away: the app ended meanwhile, or the host was not there. -> True: it still is not"""
        for row in self.db.execute("SELECT * FROM doing WHERE room=? ORDER BY number", (room,)).fetchall():
            try:
                if row["member"] in people:
                    await self.write(channel, row["member"], "reply", **json.loads(row["reply"]))
            except Exception as error:
                if passing(error):
                    return True
            self.done(room, row["number"])
        return False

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
        if kind == "termpair":
            try:
                await self.pairings.signal(channel, member, body, incoming=True)
            except HTTPException as error:
                if passing(error):
                    raise  # the host was away while the request was looked at: it still waits
                # stale, duplicated or malformed offers cannot block the channel
            return False
        if kind == "system":
            return await self.system_letter(channel, room, member, body)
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
                told = bool(self.db.execute("UPDATE sent SET state=?,reason=? WHERE ref=? AND room=? AND owner=? AND state='waiting'",
                                            (state, text(body.get("error") or "", NOTE, "answer"), body["ref"], room, member)).rowcount)
                if told and state != "waiting":
                    paths = data.get("paths", []) if state == "applied" else []
                    if state == "applied" and not paths:  # a second answer without the names (answer_is): all of it was accepted
                        paths = json.loads(self.db.execute("SELECT paths FROM sent WHERE ref=?", (body["ref"],)).fetchone()[0])
                    self.answered(body["ref"], paths)
                return told
        if not isinstance(workspace, str) or len(workspace) > 200:
            return False
        if kind == "removed":
            # The member took their own copy out of this channel (workspace_teams.py). Its rights there ended: tagged again,
            # it has to be allowed again. What was sent stays; the copy leaves the list, a file open from it closes on the page.
            with self.db:
                self.db.execute("UPDATE mine SET state='moved',rights='null' WHERE room=? AND workspace=? AND owner=? AND state='allowed'",
                                (room, workspace, member))
            await self.announce({"type": "workspace-access-removed", "channel": channel, "workspace": workspace, "owner": member,
                                 "message": f"Access removed from #{channel}"})
            return True
        if kind == "answer":
            await self.row(channel, workspace)
            rights = body.get("rights")
            clean = {k: rights.get(k) is True for k in RIGHTS} | {"review": rights.get("review") if rights.get("review") in ("end", "full") else "before"} if isinstance(rights, dict) else None
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO mine VALUES(?,?,?,?,?)",
                                (room, workspace, member, "allowed" if clean else "moved" if body.get("moved") is True
                                 else "removed" if str(body.get("removed") or "").startswith(GATE_REMOVED) else "declined", json.dumps(clean)))
            return TOLD_RIGHTS if clean else TOLD_REMOVED
        if kind == "result":
            paths = body.get("applied") if isinstance(body.get("applied"), list) else []
            with self.db:
                if self.db.execute("UPDATE sent SET state=?,reason=? WHERE ref=? AND room=? AND owner=? AND state='waiting'",
                                   ("applied" if paths else "declined", text(body.get("reason", ""), NOTE, "reason"), body.get("ref"), room, member)).rowcount:
                    self.answered(body["ref"], paths)
            return True
        if kind == "undone":
            paths, ref = body.get("paths"), body.get("ref")
            if not a_ref(ref) or not isinstance(paths, list) or not 0 < len(paths) <= 5000 or any(not isinstance(p, str) or len(p) > 1024 for p in paths):
                return False
            if self.db.execute("SELECT 1 FROM sent WHERE ref=?", (ref,)).fetchone():
                return False  # told before, or not the owner's to use
            if not self.db.execute("SELECT 1 FROM mine WHERE room=? AND workspace=? AND owner=?", (room, workspace, member)).fetchone():
                return False  # this person never worked in that copy
            self.note_sent(ref, channel, dict(workspace=workspace, files=[{"path": p} for p in paths], note=""), member, "undone", told=True)
            with self.db:
                self.db.execute("UPDATE sent SET reason=? WHERE ref=?", (text(body.get("reason", ""), NOTE, "reason"), ref))
                self.answered(ref, [])
            return True
        if kind == "behalf":
            # The owner's agent handed in a change that this person asked it for. The answer comes to this person.
            sent, ref = body.get("files"), body.get("ref")
            if not a_ref(ref) or not isinstance(sent, list) or not 0 < len(sent) <= 20 or any(
                    not isinstance(f, dict) or not isinstance(f.get("path"), str) or len(f["path"]) > 1024
                    or f.get("op") not in ("create", "modify", "delete") or not isinstance(f.get("text") or "", str) for f in sent):
                return False
            if self.db.execute("SELECT 1 FROM sent WHERE ref=?", (ref,)).fetchone():
                return False  # never over a change of this person's own
            self.note_sent(ref, channel, dict(workspace=workspace, files=sent, note=text(body.get("note", ""), NOTE, "note")), member,
                           "applied" if body.get("status") == "applied" else "waiting", told=True)
            return True
        try:
            link = await self.linked(channel, workspace)
        except HTTPException as error:
            if kind == "ask" and error.status_code in (404, 409):  # nobody can answer it any more: said, or they would wait for ever
                await self.write(channel, member, "answer", workspace=workspace, rights=None, removed=removed_text(channel))
                return False
            if kind.removeprefix("asked") not in ("files", "read", "change"):
                raise
            # Not in this channel (any more), or untagged here: the member is told at once instead of waiting.
            off = await asyncio.to_thread(off_workspace, self.gate.data, workspace)
            reply = dict(ref=body.get("ref"), **(dict(error=removed_text(channel), none=True) if off else dict(error=str(error.detail))))
            if kind.endswith("change"):
                self.answer_is(room, number, reply)
            await self.write(channel, member, "reply", **reply)
            if kind.endswith("change"):
                self.done(room, number)
            return False
        # From an agent that several people may ask. Letters of their own kind: an older app leaves them alone, and doesn't
        # take them for a request of the member.
        asked, kind = kind.startswith("asked"), kind.removeprefix("asked")
        if kind == "ask":
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO asks VALUES(?,?,?,?,?)",
                                (room, workspace, member, text(body.get("note", ""), NOTE, "note"), time.time()))
            return True
        if kind not in ("files", "read", "change"):
            return False
        reply = {"ref": body.get("ref")}
        # An agent of the member never works with the member's Full system access. An older app doesn't say who asks: an agent.
        of_agent = system_access.AGENT.set(bool(asked or body.get("by_agent") is not False or body.get("agent")))
        try:
            agent = text(body.get("agent", ""), 64, "agent")
            by, limit = await self.allowed(channel, link, member, body.get("message"), agent) if asked else ("", ((), ()))
            if kind == "files":
                what = body.get("what")  # an older app doesn't know it and sends the folder's entries: the asking app says so
                if what == "transfer":
                    from .workspace_transfer import snapshot, digest, hashes
                    path = body.get("path")
                    if "paths" in body:
                        from .workspace_transfer import versions
                        result = {"versions": await asyncio.to_thread(versions, self.gate, link, member, body["paths"], limit)}
                    elif "upload" in body:
                        def ticket():
                            with self.gate.reading(link, member) as tx:
                                rights = tx.rights(member, limit)
                                if not (rights["read"] and rights["review"] == "full" and isinstance(path, str)
                                        and tx.tree.allowed([path])):
                                    raise ChangesError(403, "Full access required")
                                return tx.ticket
                        result = self.uploads.accept((room, link, member, path), await asyncio.to_thread(ticket), body)
                    else:
                        raw = await asyncio.to_thread(snapshot, self.gate, link, member, path, limit)
                        version = await asyncio.to_thread(digest, raw)
                        result = {"version": version}
                        if raw and body.get("compare") == version:
                            result["hashes"] = await asyncio.to_thread(hashes, raw)
                    reply["data"] = {"transfer": result}
                elif what == "changes":  # every changed file, staged and not staged
                    reply["data"] = {"changes": await asyncio.to_thread(self.gate.changed_files, link, member, body.get("folder") or "", limit)}
                elif what == "find":  # Go to file: names with these letters
                    reply["data"] = {"find": await self.gate.offload(self.gate.find, link, member, body.get("words"), limit)}
                elif what == "search":  # lines with these words, as the Search view finds them
                    o = body.get("options") if isinstance(body.get("options"), dict) else {}
                    reply["data"] = {"search": await self.gate.offload(
                        self.gate.search, link, member, body.get("words"), o.get("case") is True, o.get("word") is True, o.get("regex") is True,
                        o.get("include") or "", o.get("exclude") or "", limit)}
                elif body.get("deep") is True:  # the names of all files for the # list, as many as can be read quickly
                    reply["data"] = await self.gate.offload(self.gate.names, link, member, limit)
                else:  # the entries of one folder
                    reply["data"] = await asyncio.to_thread(self.gate.files, link, member, body.get("folder") or "", limit, body.get("after") or "")
            elif kind == "read":
                want = body.get("want")
                work = (self.gate.compare, link, member, body.get("path"), body.get("side") or "all", limit) if want == "changes" else \
                    (self.gate.kept, link, member, body.get("path"), body.get("key") or "", limit) if want == "versions" else \
                    (self.gate.read, link, member, body.get("path"), limit)
                reply["data"] = await asyncio.to_thread(*work)
            else:
                note, name = text(body.get("note", ""), NOTE, "note"), self.who(channel)[2].get(member, "") + (f"/{agent}" if agent else "")  # who stands in Versions
                files = body.get("files")
                if isinstance(files, list) and len(files) == 1 and isinstance(files[0], dict) and files[0].get("op") == "transfer":
                    file = files[0]
                    upload = self.uploads.take((room, link, member, file.get("path")), file.get("upload"))
                    done = await asyncio.to_thread(self.gate.receive_copy, link, member, file, upload, agent, [by or name], limit)
                else:
                    done = await asyncio.to_thread(lambda: self.gate.submit(link, member, files, agent=agent, people=[by or name], limit=limit))
                reply.update(data={"status": done["status"], "paths": done["paths"]}, workspace=workspace, agent=agent)
                with self.db:
                    self.db.execute("INSERT OR REPLACE INTO received VALUES(?,?,?,?,?)",
                                    (link, done["id"], body.get("ref"), member, note))
            if asked and kind != "change":  # it may have been taken back while the files were read
                await self.allowed(channel, link, member, body.get("message"), agent)
        except Exception as error:  # the gate's sentences are meant for people; anything else stays here
            said, message = public_error(error)
            reply.pop("data", None)
            reply.update(error=message, status=said)
            if said == 403 and not asked and not str(error).startswith(REMOVED):
                # The other app may still show a permission that ended with the folder: it is told, so that it can ask again.
                await self.moved(channel, workspace, link, await asyncio.to_thread(self.gate.moved, link))
                if said := await self.lost(channel, link, member):
                    reply.update(none=True, error=said)
        finally:
            system_access.AGENT.reset(of_agent)
        if kind == "change":
            self.answer_is(room, number, reply)
        try:
            await self.write(channel, member, "reply", **reply)
        except HTTPException as error:
            if error.status_code != 413 or "data" not in reply:
                raise
            await self.write(channel, member, "reply", ref=reply["ref"], error="This is too much at once. Ask for one folder or a smaller file.")
        if kind == "change":
            self.done(room, number)
        return kind == "change"

    async def allowed(self, channel, link, member, message, agent):
        """Whether this member's agent may work here for who asked it, and only while everybody in the channel may read this copy,
        because they all read what the agent answers. -> (the name of the work, the limit for the gate: for somebody who is
        neither the owner nor this member, both permissions have to allow a step)"""
        _, me, people = self.who(channel)
        if type(message) is not int or message <= 0 or not agent:
            raise ChangesError(422, "Say which message asks for this.")
        for _ in range(10):  # the member's app can know a new message a moment before this one
            try:
                by = self.request(channel, message, member, agent)
                break
            except LookupError:
                await asyncio.sleep(.5)
        else:
            raise ChangesError(403, "The message that asks for this is not in this channel.")
        for other in people:
            if other != me and not (await asyncio.to_thread(self.gate.may, link, other))["read"]:
                raise ChangesError(403, f"{people[other]} is in this channel and may not read this workspace, so this agent can’t work in it here: "
                                   "everybody would read its answers." if other != member else "Read access required")
        return f"{people[member]}/{agent}, asked by {people[by]}", ((by,) if by not in (me, member) else (), tuple(p for p in people if p != me))

    # --- The member who asks ---

    async def call(self, channel, owner, kind, asked=None, ref=None, **body):
        """`asked`: {agent, message} of an agent that works on somebody's message. `ref`: the number of a letter that may
        have been sent before. Its addressee handles it once and gives the same answer again."""
        ref = ref or secrets.token_hex(16)
        body["by_agent"] = bool(system_access.AGENT.get())
        future = asyncio.get_running_loop().create_future()
        self.waiting[ref] = future, owner
        try:
            await self.write(channel, owner, "asked" + kind if asked else kind, ref=ref, **{**body, **(asked or {})})
            reply = await asyncio.wait_for(future, WAIT)
        except asyncio.TimeoutError:
            name = self.who(channel)[2].get(owner, "The other member")
            if kind == "change":
                self.note_sent(ref, channel, body, owner, "waiting")
                await self.announce({"type": "workspace_access", "channel": channel})
                return ref, {"status": "sent", "paths": [f.get("path") for f in body["files"]], "said": f"{name}’s app is not open. Your change waits there and is handled when it opens."}
            raise HTTPException(504, f"{name}’s app did not answer. It may be closed" + (", or too old for requests of a shared agent." if asked else ".")) from None
        finally:
            self.waiting.pop(ref, None)
        data, short = reply.get("data"), lambda v: isinstance(v, str) and len(v) <= 1024
        if data is None:
            said = reply.get("error")
            if reply.get("none") is True:
                await self.ended(channel, body.get("workspace"), owner)
            status = reply.get("status")
            raise HTTPException(status if type(status) is int and status in (429, 503) else 409, said if short(said) and said else "Not possible now")
        # The other app is another person's computer: only the form that was asked for goes on to the page.
        if kind == "files" and body.get("what"):
            what = body["what"]
            if not isinstance(data, dict) or not isinstance(data.get(what), dict):
                raise HTTPException(409, OLDER)
            if what == "transfer":
                return ref, data[what]
            rows = data[what].get(what if what == "changes" else "files")
            good = isinstance(rows, list) and all(isinstance(f, dict) and short(f.get("path")) and (what != "changes" or short(f.get("status"))) for f in rows)
            data = data[what]
        elif kind == "read" and body.get("want") == "versions":
            if not isinstance(data, dict) or data.get("kept") is not True:
                raise HTTPException(409, OLDER)
            good = isinstance(data.get("text"), str) if body.get("key") else isinstance(data.get("versions"), list) and all(isinstance(v, dict) for v in data["versions"])
        elif kind == "files":
            rows = data.get("files") if body.get("deep") and isinstance(data, dict) else data
            good = isinstance(rows, list) and all(isinstance(f, dict) and short(f.get("path")) and (type(f.get("size")) is int or f.get("folder") is True)
                                                  for f in rows) if not body.get("deep") or isinstance(data, list) else \
                isinstance(rows, list) and all(isinstance(f, dict) and short(f.get("path")) for f in rows)
        elif kind == "read":
            good = isinstance(data, dict) and all(isinstance(data.get(k), str) for k in ("path", "text", "version"))
        else:
            good = isinstance(data, dict) and data.get("status") in ("applied", "pending") and isinstance(data.get("paths"), list) and all(map(short, data["paths"]))
        if not good:
            raise HTTPException(502, "The other app gave an answer that can’t be read.")
        return ref, data

    async def lost(self, channel, link, member):
        """What a refused member is told if nothing is allowed any more, although their app may still show it."""
        if await asyncio.to_thread(off_link, self.gate.data, link):
            return removed_text(channel)
        if (await asyncio.to_thread(self.gate.allowed, link, member))["read"]:
            return ""
        _, me, people = self.who(channel)
        return f"{people.get(me, 'The owner')} has to allow this workspace again. The folder may have changed."

    async def ended(self, channel, workspace, owner):
        """The owner's app says that nothing is allowed: a permission still shown here is out of date."""
        with self.db:
            changed = self.db.execute("UPDATE mine SET state='moved',rights='null' WHERE room=? AND workspace=? AND owner=? AND state='allowed'",
                                      (self.who(channel)[0], str(workspace), owner)).rowcount
        if changed:
            await self.announce({"type": "workspace_access", "channel": channel, "removed": True})

    async def ask(self, channel, workspace, owner, note="", want=""):
        room, me, people = self.who(channel)
        row = await self.row(channel, workspace)
        if owner == me or owner not in people or owner not in row.get("copies", []):
            raise HTTPException(404, "This member has no copy of the workspace")
        if want not in ("", "system"):
            raise HTTPException(422, "Unknown access")
        if (holds := self.system_mine(room, owner)) and holds["state"] == "given":
            return {"state": "allowed"}  # there is nothing more to ask for
        if want:
            if "owner" not in (me, owner):
                raise HTTPException(403, "Only available with the person who hosts this channel")
            # A letter of its own kind: an older app leaves it alone. "sent" becomes "waiting" when the other app has it.
            # Noted first: the answer can be here before the host has confirmed the letter, and must not be written over.
            note = text(note, NOTE, "note")
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO system_mine VALUES(?,?,'sent','',0)", (room, owner))
            try:
                await self.write(channel, owner, "system", step="ask", workspace=workspace, note=note)
            except BaseException:
                with self.db:
                    self.db.execute("DELETE FROM system_mine WHERE room=? AND owner=? AND state='sent'", (room, owner))
                raise
            await self.announce({"type": "workspace_access", "channel": channel})
            return {"state": "sent"}
        note, key = text(note, NOTE, "note"), (room, workspace, owner)
        before = self.db.execute("SELECT state FROM mine WHERE room=? AND workspace=? AND owner=?", key).fetchone()
        with self.db:
            self.db.execute("INSERT INTO mine VALUES(?,?,?,'waiting','null') ON CONFLICT DO UPDATE SET state=CASE state WHEN 'allowed' THEN state ELSE 'waiting' END", key)
        try:
            await self.write(channel, owner, "ask", workspace=workspace, note=note)
        except BaseException:  # not sent, as far as this app knows: what stood here before, unless an answer came
            with self.db:
                if before:
                    self.db.execute("UPDATE mine SET state=? WHERE room=? AND workspace=? AND owner=? AND state='waiting'", (before[0], *key))
                else:
                    self.db.execute("DELETE FROM mine WHERE room=? AND workspace=? AND owner=? AND state='waiting'", key)
            raise
        await self.announce({"type": "workspace_access", "channel": channel})  # an agent may have asked, or another window
        return {"state": "waiting"}

    def note_sent(self, ref, channel, body, owner, state, told=False):
        """`told`: another person's app says it (their agent did it, or they undid it). Its lines have room of their own: they
        never push out what this person sent, nor its text."""
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO sent VALUES(?,?,?,?,?,?,?,?,?)",
                            (ref, self.who(channel)[0], body["workspace"], owner, json.dumps([f.get("path") for f in body["files"]]),
                             body["note"], state, "", time.time()))
            if state == "waiting":
                self.db.execute("INSERT OR REPLACE INTO kept VALUES(?,?)", (ref, json.dumps(
                    [dict(path=f.get("path"), op=f.get("op"), text=f.get("text") or "") for f in body["files"]])))
            if told:
                self.db.execute("INSERT OR REPLACE INTO told VALUES(?)", (ref,))
                # Of each person the new line, then those that wait (their answer is still to come), then the last ones.
                old = [r[0] for r in self.db.execute("""SELECT ref FROM (SELECT ref,row_number() OVER best AS place,sum(length(paths)) OVER best AS size
                    FROM sent JOIN told USING(ref) WHERE room=? AND owner=? WINDOW best AS (ORDER BY ref=? DESC,state='waiting' DESC,at DESC,sent.rowid DESC))
                    WHERE place>1 AND (place>? OR size>?)""", (self.who(channel)[0], owner, ref, TOLD, TOLD_SIZE))]
                for table in ("sent", "answers", "told", "kept"):
                    self.db.executemany(f"DELETE FROM {table} WHERE ref=?", [(r,) for r in old])
                self.db.execute("""DELETE FROM kept WHERE ref IN (SELECT ref FROM (SELECT ref,row_number() OVER newest AS place,sum(length(files)) OVER newest AS size
                    FROM kept JOIN told USING(ref) JOIN sent USING(ref) WHERE room=? AND owner=? WINDOW newest AS (ORDER BY at DESC,sent.rowid DESC))
                    WHERE place>1 AND (place>? OR size>?))""", (self.who(channel)[0], owner, TOLD_TEXTS, TOLD_SIZE))
            # Long use: the last ones are enough. One that waits, or whose answer was not seen, stays.
            own = "SELECT ref FROM sent WHERE ref NOT IN (SELECT ref FROM told) ORDER BY at DESC LIMIT"
            self.db.execute(f"""DELETE FROM sent WHERE state!='waiting' AND ref NOT IN (SELECT ref FROM answers)
                AND ref NOT IN (SELECT ref FROM told) AND ref NOT IN ({own} 500)""")
            self.db.execute(f"DELETE FROM kept WHERE ref NOT IN (SELECT ref FROM told) AND ref NOT IN ({own} 100)")

    async def copy(self, channel, workspace, owner):
        """Said at once, without waiting for the other app: the workspace was removed, or this member has none."""
        if owner not in (await self.row(channel, workspace)).get("copies", []):
            raise HTTPException(404, "This member has no copy of the workspace")

    async def mine(self, channel, workspace, owner):
        """The folder's link if this is the own copy. Nothing has to travel then."""
        return await self.linked(channel, workspace) if owner in ("me", self.whose(channel)[1]) else None

    async def files(self, channel, workspace, owner, folder="", asked=None):
        if link := await self.mine(channel, workspace, owner):
            return await asyncio.to_thread(self.gate.files, link, None, text(folder, 1024, "folder"))
        await self.copy(channel, workspace, owner)
        return (await self.call(channel, owner, "files", asked, workspace=workspace, folder=folder))[1]

    async def deep(self, channel, workspace, owner):
        """The names of all files of a copy, as many as the owner's app reads in a few seconds."""
        if link := await self.mine(channel, workspace, owner):
            got = await self.gate.offload(self.gate.names, link, None)
        else:
            await self.copy(channel, workspace, owner)
            got = (await self.call(channel, owner, "files", None, workspace=workspace, folder="", deep=True))[1]
        rows = got.get("files", []) if isinstance(got, dict) else got  # an older app sends every file of the copy
        return [f["path"] for f in rows if isinstance(f, dict) and isinstance(f.get("path"), str) and f.get("status") != "deleted"]

    async def behalf(self, channel, workspace, member, files, note="", agent=""):
        """This person's own agent changes files here because a member asked it to. The member's rights decide, not the agent's:
        with "Suggest edits" the owner is asked first, as if the member had sent it."""
        if not isinstance(files, list) or not 0 < len(files) <= 20 or any(not isinstance(f, dict) for f in files):
            raise HTTPException(422, "Send 1 to 20 files")
        note, link, ref = text(note, NOTE, "note"), await self.linked(channel, workspace), secrets.token_urlsafe(16)
        _, me, people = self.who(channel)
        by = [f"{people[me]}/{agent}, asked by {people[member]}"] if agent and member in people else []
        done = await asyncio.to_thread(lambda: self.gate.submit(link, member, files, agent=agent, people=by))
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO received VALUES(?,?,?,?,?)", (link, done["id"], ref, member, note))
            self.db.execute("INSERT OR REPLACE INTO asked VALUES(?,?,?)", (link, done["id"], self.latest(channel)))
        await self.announce({"type": "workspace_access", "channel": channel})
        try:
            await self.write(channel, member, "behalf", workspace=workspace, ref=ref, note=note, status=done["status"],
                             files=[dict(path=f.get("path"), op=f.get("op"), text=f.get("text", "")) for f in files])
        except HTTPException:  # it is written or waits here all the same; only the member's own app does not know of it
            log.warning("A member was not told about a change made for them")
        return {"status": done["status"], "paths": done["paths"]}

    async def names(self, channel, workspace, owner):
        """The file names of another member's copy for the # list. Kept for a moment: the list asks again at every letter."""
        room, _, people = self.who(channel)
        key = (room, workspace, owner)

        def allowed():
            got = self.db.execute("SELECT state FROM mine WHERE room=? AND workspace=? AND owner=?", key).fetchone()
            holds = None if system_access.AGENT.get() else self.system_mine(room, owner)
            if holds and holds["state"] == "given":
                return
            if not got or got["state"] != "allowed":
                self.listed.pop(key, None)
                raise HTTPException(403, f"Ask {people.get(owner, 'the owner')} for permission first. Then the files are listed here.")
        allowed()
        async with self.locks.setdefault(key, asyncio.Lock()):
            at, names = self.listed.get(key, (0, []))
            if not at or time.monotonic() - at > LISTED:
                names = await self.deep(channel, workspace, owner)
                self.listed = {k: v for k, v in self.listed.items() if time.monotonic() - v[0] <= LISTED}
                self.listed[key] = (time.monotonic(), names)
        allowed()  # the owner may have taken it back meanwhile
        return names

    async def changes(self, channel, workspace, owner, folder="", asked=None):
        """Every changed file of a copy, with what is staged and what is not, as Source Control in VS Code lists them."""
        folder = text(folder, 1024, "folder")
        if link := await self.mine(channel, workspace, owner):
            return shaped("changes", await asyncio.to_thread(self.gate.changed_files, link, None, folder))
        await self.copy(channel, workspace, owner)
        return shaped("changes", (await self.call(channel, owner, "files", asked, workspace=workspace, folder=folder, what="changes"))[1])

    async def find(self, channel, workspace, owner, words, asked=None):
        """File names with these letters, as Go to file in VS Code finds them."""
        if link := await self.mine(channel, workspace, owner):
            return shaped("find", await self.gate.offload(self.gate.find, link, None, words))
        await self.copy(channel, workspace, owner)
        return shaped("find", (await self.call(channel, owner, "files", asked, workspace=workspace, words=words, what="find"))[1])

    async def search(self, channel, workspace, owner, words, options=None, asked=None):
        """Lines with these words in every file that may be read, as the Search view in VS Code finds them. `options`: case,
        word, regex (true or false), include and exclude (comma-separated globs)."""
        o = options if isinstance(options, dict) else {}
        args = (words, o.get("case") is True, o.get("word") is True, o.get("regex") is True, o.get("include") or "", o.get("exclude") or "")
        if link := await self.mine(channel, workspace, owner):
            return shaped("search", await self.gate.offload(self.gate.search, link, None, *args))
        await self.copy(channel, workspace, owner)
        return shaped("search", (await self.call(channel, owner, "files", asked, workspace=workspace, words=words, what="search",
                                                 options=dict(zip(("case", "word", "regex", "include", "exclude"), args[1:]))))[1])

    async def versions(self, channel, workspace, owner, path, key="", asked=None):
        """The versions of one file kept in WingsDesk, or with `key` the text of one of them."""
        path = text(path, 1024, "path", True)
        if link := await self.mine(channel, workspace, owner):
            return shaped("versions", await asyncio.to_thread(self.gate.kept, link, None, path, key or ""))
        await self.copy(channel, workspace, owner)
        return shaped("versions", (await self.call(channel, owner, "read", asked, workspace=workspace, path=path, want="versions", key=key or ""))[1])

    async def read(self, channel, workspace, owner, path, want="", asked=None, side="all"):
        """`want` "changes": the file's diff instead of its text; `side` staged, unstaged or all."""
        side = side or "all"
        if side not in ("all", "staged", "unstaged"):
            raise HTTPException(422, "side is staged, unstaged or all.")
        if link := await self.mine(channel, workspace, owner):
            path = text(path, 1024, "path", True)
            if want == "changes":
                return shaped("diff", await asyncio.to_thread(self.gate.compare, link, None, path, side))
            return await asyncio.to_thread(self.gate.read, link, None, path)
        await self.copy(channel, workspace, owner)
        data = (await self.call(channel, owner, "read", asked, workspace=workspace, path=text(path, 1024, "path", True),
                                **({"want": "changes", "side": side} if want == "changes" else {})))[1]
        # An older app reads the file instead, or compares only against the last commit: it doesn't say which side it showed.
        if want == "changes" and (not isinstance(data.get("diff"), str) or data.get("side", "all" if side == "all" else None) != side):
            raise HTTPException(409, OLDER)
        return shaped("diff", dict(data, side=side)) if want == "changes" else data

    async def change(self, channel, workspace, owner, files, note="", agent="", asked=None, key=None):
        """`key`: the id of the page's request (server/once.py). The same one again is the same suggestion."""
        if key is None:
            return await self._change(channel, workspace, owner, files, note, agent, asked)
        ref = once.digest("change", *self.whose(channel)[:2], key, workspace, owner, files, note)[:32]
        if not (work := self.changing.get(ref)):  # a repeat waits for the one that is on its way
            work = self.changing[ref] = asyncio.create_task(self._change(channel, workspace, owner, files, note, agent, asked, ref))
            work.add_done_callback(lambda _: self.changing.pop(ref, None))
        return await asyncio.shield(work)

    async def _change(self, channel, workspace, owner, files, note, agent, asked, ref=None):
        if not isinstance(files, list) or not 0 < len(files) <= 20 or any(not isinstance(f, dict) for f in files):
            raise HTTPException(422, "Send 1 to 20 files")
        note = text(note, NOTE, "note")
        if link := await self.mine(channel, workspace, owner):
            _, me, people = self.whose(channel)  # read here: the host's list of members belongs to this thread
            done = await asyncio.to_thread(lambda: self.gate.submit(link, None, files, people=[people[me]]))
            await self.announce({"type": "workspace_access", "channel": channel})
            return {"status": done["status"], "paths": done["paths"]}
        await self.copy(channel, workspace, owner)
        if ref and (sent := self.db.execute("SELECT state,paths FROM sent WHERE ref=?", (ref,)).fetchone()):
            return {"status": "applied" if sent["state"] == "applied" else "pending", "paths": json.loads(sent["paths"])}
        ref, data = await self.call(channel, owner, "change", asked, ref=ref, workspace=workspace, files=files, note=note, agent=agent)
        if data["status"] == "sent":
            return data
        if not data["paths"]:  # an answer that was kept for a repeat has no names
            data = dict(data, paths=[f.get("path") for f in files])
        self.note_sent(ref, channel, dict(workspace=workspace, files=files, note=note), owner, "applied" if data["status"] == "applied" else "waiting")
        await self.announce({"type": "workspace_access", "channel": channel})
        return data

    def answered(self, ref, paths):
        """The person who sent this change is told until they have seen it. What was not accepted keeps its text."""
        self.db.execute("INSERT OR REPLACE INTO answers VALUES(?,?)", (ref, json.dumps(paths)))
        row = self.db.execute("SELECT files FROM kept WHERE ref=?", (ref,)).fetchone()
        left = [f for f in json.loads(row[0]) if f["path"] not in paths] if row else []
        self.db.execute("UPDATE kept SET files=? WHERE ref=?" if left else "DELETE FROM kept WHERE files!=? AND ref=?", (json.dumps(left), ref))

    def own_answer(self, channel, ref):
        if not isinstance(ref, str) or not self.db.execute("SELECT 1 FROM sent WHERE ref=? AND room=?", (ref, self.who(channel)[0])).fetchone():
            raise HTTPException(404, "This change is no longer known")

    async def seen(self, channel, ref):
        self.own_answer(channel, ref)
        with self.db:
            self.db.execute("DELETE FROM answers WHERE ref=?", (ref,))
        await self.announce({"type": "workspace_access", "channel": channel})
        return {"ok": True}

    def again(self, channel, ref):
        """The files of a change that was not accepted, as they were sent."""
        self.own_answer(channel, ref)
        row = self.db.execute("SELECT files FROM kept WHERE ref=?", (ref,)).fetchone()
        if not row:
            raise HTTPException(404, "The text of this change is no longer kept")
        return {"files": json.loads(row[0])}

    # --- The owner of the copy ---

    async def answer(self, channel, workspace, member, rights, ack_full=False, by=None):
        """`rights` None: declined, or taken back. Either way Full system access ends: the owner has decided anew.
        `by`: the Full system access of the co-owner who answers. Looked at again when it is written, and it ends with that one."""
        room, _, people = self.who(channel)
        link = await self.linked(channel, workspace)
        if by:
            if rights is not None and member not in people:
                raise HTTPException(404, "This member left the channel")
            done = await asyncio.to_thread(self.gate.unlend, link, member) if rights is None else await asyncio.to_thread(
                self.gate.grant, link, member, rights, ack_full, by)
            rights = told_rights(done)
        elif rights is None:
            done = await asyncio.to_thread(self.gate.revoke, link, member)
        else:
            if member not in people:
                raise HTTPException(404, "This member left the channel")
            done = await asyncio.to_thread(self.gate.grant, link, member, rights, ack_full)
        unsaved = None
        try:
            if not by:
                await self.system_end(channel, member, "given")
        except HTTPException as error:
            if error.status_code != 507:
                raise
            unsaved = error  # the rest of the answer goes on; then the owner is told
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO changed VALUES(?,?,?,?)", (room, workspace, member, self.latest(channel)))
            self.db.execute("DELETE FROM asks WHERE room=? AND workspace=? AND member=?", (room, workspace, member))
        if rights is None:
            await self.pairings.revoke_member(channel, workspace, member)
        await self.announce({"type": "workspace_access", "channel": channel, TOLD_REMOVED if rights is None else TOLD_RIGHTS: True})
        if member in people:
            await self.write(channel, member, "answer", workspace=workspace, rights=rights)
            for request in done["dropped"]:  # nobody waits for an answer that can't come any more
                await self.result(channel, workspace, link, request, [], "The permission changed before this was answered. Please send it again."
                                  if rights else "The permission was taken back.")
        if unsaved:
            raise unsaved
        return {"ok": True}

    async def moved(self, channel, workspace, link, people):
        """The owner chose another folder. What was allowed for the old one ends: each person is told, and the owner is asked again.
        `people`: from the gate. The letter goes first. Without a connection everything stays, and the next look tries again."""
        room, me, here = self.who(channel)
        told = False
        for old in people:
            member, key = old["member"], (link, old["member"])
            if key in self.moving:
                continue
            self.moving.add(key)
            try:
                if member in here and not old["still"]:
                    if old.get("why") == "removed":  # untagged from this channel (and maybe tagged again): not a folder move
                        await self.write(channel, member, "answer", workspace=workspace, rights=None, removed=removed_text(channel))
                        note = removed_text(channel) + ". The access given there has ended. Allow it again?"
                    else:
                        await self.write(channel, member, "answer", workspace=workspace, rights=None, moved=True)
                        note = "You chose another folder. The access to the old folder has ended. Allow the new one too?"
                    with self.db:
                        self.db.execute("INSERT OR IGNORE INTO asks VALUES(?,?,?,?,?)", (room, workspace, member, note, time.time()))
                for request in await asyncio.to_thread(self.gate.leave, link, member):
                    await self.result(channel, workspace, link, request, [], "The owner chose another folder for this workspace before this was answered.")
                told = told or not old["still"]
            except Exception as error:
                log.warning("Could not tell about another folder: %s", type(error).__name__)
            finally:
                self.moving.discard(key)
        if told:
            await self.announce({"type": "workspace_access", "channel": channel, "removed": True})
        return told

    async def result(self, channel, workspace, link, request, paths, reason):
        row = self.db.execute("SELECT ref,member FROM received WHERE link=? AND request=?", (link, request)).fetchone()
        if row and row["member"] in self.who(channel)[2]:
            await self.write(channel, row["member"], "result", workspace=workspace, ref=row["ref"], applied=paths, reason=reason)

    def review(self, link, member):
        """Everything this member changed since the last look, each file with what was said about it."""
        result = self.gate.review(link, member)
        notes = {r["request"]: r["note"] for r in self.db.execute("SELECT request,note FROM received WHERE link=?", (link,))}
        for f in result["files"]:
            f["note"] = "\n".join(dict.fromkeys(filter(None, (notes.get(i) for i in f.pop("records")))))
        return result

    async def close(self, channel, workspace, member, keep, undo, revision, reason=""):
        """The owner looked at what a member changed. What was undone is told to the channel and to the member."""
        link, reason = await self.linked(channel, workspace), text(reason, NOTE, "reason")
        done = await asyncio.to_thread(self.gate.close_review, link, member, keep, undo, revision)
        await self.announce({"type": "workspace_access", "channel": channel})
        if undo and member in self.who(channel)[2]:
            try:
                await self.write(channel, member, "undone", workspace=workspace, ref=secrets.token_urlsafe(16), paths=undo, reason=reason)
            except HTTPException:  # it is undone all the same
                log.warning("A member was not told about an undone change")
                return done | {"told": False}
        return done

    async def decide(self, channel, workspace, request, paths, reason="", always=False, by=None):
        """`by`: the co-owner's access, see Gate.decide. `always`: from now on this member's changes are written at once. Deleting a file still asks."""
        link, reason = await self.linked(channel, workspace), text(reason, NOTE, "reason")
        result = await asyncio.to_thread(self.gate.decide, link, request, paths, reason, by)
        rights = result.pop("rights")
        await self.announce({"type": "workspace_access", "channel": channel})
        await self.result(channel, workspace, link, request, paths, reason)
        if always is True and paths and result["member"] in self.who(channel)[2]:
            await self.trust(channel, workspace, result["member"], rights)
        return result

    async def suggested(self, channel, scope):
        """For a co-owner: what members suggested for the workspaces here. The texts come with suggestion()."""
        found = (await self.summary({channel: scope}))["channels"].get(channel, {}).get("workspaces", [])
        return [dict(workspace=w["id"], workspace_name=w["name"], **r) for w in found for r in w["requests"]]

    async def suggestion(self, channel, workspace, request):
        """One suggestion with its files and their texts, as the owner's own window shows it."""
        link = await self.linked(channel, workspace)
        record = next((r for r in (await asyncio.to_thread(self.gate.view, link))["requests"] if r["id"] == request), None)
        if not record:
            raise HTTPException(404, "This is answered already.")
        return record

    async def trust(self, channel, workspace, member, rights):
        """From now on this member's changes are written at once, and reviewed later. Deleting a file still asks."""
        if rights["review"] == "before":
            await self.answer(channel, workspace, member, dict(read=True, create=True, modify=True, delete=False,
                                                               review="end", exceptions=rights["exceptions"]))

    async def told(self, channel, workspace, what, agent, number, named):
        """The owner answers their own agent in words, in message `number`. It counts only for what that agent handed in
        before it, and for a permission only when it was not changed since. `named`: the members the message is about."""
        room, me, people = self.who(channel)
        link = await self.linked(channel, workspace)
        asked = dict(self.db.execute("SELECT request,number FROM asked WHERE link=?", (link,)).fetchall())
        waits = [r for r in (await asyncio.to_thread(self.gate.view, link))["requests"]
                 if r["agent"] == agent and r["member"] in people and asked.get(r["id"], number) < number and (not named or r["member"] in named)]
        done = []
        if what == "once":
            if not waits:
                raise HTTPException(404, "No change of yours waits from before this message.")
            for r in waits:
                done += (await self.decide(channel, workspace, r["id"], [f["path"] for f in r["files"]]))["applied"]
            return {"applied": done}
        about = set(named) or {r["member"] for r in waits}
        if len(about) != 1:
            raise HTTPException(409, "It is not clear which member is meant. Ask your user to write the name.")
        member = about.pop()
        last = self.db.execute("SELECT number FROM changed WHERE room=? AND workspace=? AND member=?", (room, workspace, member)).fetchone()
        if last and number <= last["number"]:
            raise HTTPException(409, "The permission was changed after this message. Ask your user again.")
        if what == "always":
            for r in waits:
                done += (await self.decide(channel, workspace, r["id"], [f["path"] for f in r["files"]]))["applied"]
            await self.trust(channel, workspace, member, await asyncio.to_thread(self.gate.allowed, link, member))
            return {"applied": done, "from_now_on": f"What {people[member]} asks for in this workspace is written at once. Deleting still asks."}
        rights = await asyncio.to_thread(self.gate.allowed, link, member)
        if rights["review"] != "before":
            await self.answer(channel, workspace, member, {k: rights[k] for k in (*RIGHTS, "exceptions")} | {"review": "before"})
        return {"from_now_on": f"Every change for {people[member]} waits for your user."}

    async def summary(self, scopes, known=None):
        """What waits for this person in many channels, in one answer: for the marks of the channels that are not open.
        `scopes`: {channel: its scope in workspaces.sqlite3}. The same asks and requests as view() shows, with the same
        filter (asks only of members still in the channel, requests only in linked workspaces), but read only: one read of
        each database, no host, no letters. `known`: {channel: etag} the page has; those unchanged come back as `same`."""
        targets = {}
        for channel, scope in scopes.items():
            try:
                room, me, people = self.who(channel)
            except HTTPException:
                continue
            targets[channel] = room, scope, people
        found = await asyncio.to_thread(self.gate.waiting, {scope for _, scope, _ in targets.values()})  # this db only in its own connection
        rooms = {room for room, _, _ in targets.values()}
        asks = {}
        for r in self.db.execute("""SELECT room,workspace,member,note,at,'' AS want FROM asks UNION ALL
                SELECT room,workspace,member,note,at,'system' FROM system_asks ORDER BY at"""):
            if r["room"] in rooms:
                asks.setdefault((r["room"], r["workspace"]), []).append(r)
        links = {w["link"] for _, scope, _ in targets.values() for w in found[scope] if w["requests"]}
        notes = {(r["link"], r["request"]): r["note"] for r in self.db.execute("SELECT link,request,note FROM received")
                 if r["link"] in links} if links else {}
        result, known = {}, known or {}
        for channel, (room, scope, people) in targets.items():
            items = []
            for w in found[scope]:
                a = [dict(member=r["member"], name=people[r["member"]], note=r["note"], at=r["at"], want=r["want"]) for r in asks.get((room, w["id"]), [])
                     if r["member"] in people]
                q = [dict(r, name=people.get(r["member"], "Someone who left"), note=notes.get((w["link"], r["id"])) or "") for r in w["requests"]]
                if a or q:
                    items.append(dict(id=w["id"], name=w["name"], asks=a, requests=q))
            etag = hashlib.sha1(json.dumps(items, sort_keys=True).encode()).hexdigest()[:16]
            result[channel] = dict(etag=etag, same=True) if known.get(channel) == etag else dict(etag=etag, workspaces=items)
        return {"v": 1, "channels": result, "missing": sorted(set(scopes) - set(targets))}

    async def view(self, channel, *, listing=False):
        """What the Workspaces panel shows: every copy with its owner, and what waits for this person."""
        room, me, people = self.who(channel)
        mine = {(r["workspace"], r["owner"]): r for r in self.db.execute("SELECT * FROM mine WHERE room=?", (room,))}
        result = []
        rows = await self.entries(channel)
        await self.offer(channel, me, rows)
        if not self.watched:  # after a start of the app
            self.watch()
        with closing(workspaces.database(self.folder)) as db:
            stops = system_access.stops(db, room, me)
            logged = db.execute("SELECT 1 FROM system_log l JOIN system_grants g ON g.id=l.grant_id WHERE g.room=? AND g.me=? LIMIT 1", (room, me)).fetchone()
            holders = {g["member"]: g for g in system_access.running(db) if (g["room"], g["me"]) == (room, me) and not system_access.reason(db, g)[0]}
        for w in rows:
            copies = []
            waiting = dict(self.db.execute("SELECT owner,COUNT(*) FROM sent WHERE room=? AND workspace=? AND state='waiting' GROUP BY owner", (room, w["id"])))
            for member in w.get("copies", []):
                if member != me and member in people:
                    got = mine.get((w["id"], member))
                    holds = None if system_access.AGENT.get() else self.system_mine(room, member)
                    system = {"id": holds["id"], "until": int(holds["until"])} if holds and holds["state"] == "given" else None
                    if system:
                        got = dict(state="allowed", rights=json.dumps(system_access.FULL))
                    copies.append(dict(member=member, terminal_host="owner" in (me, member), name=people[member], state=got["state"] if got else "none", waiting=waiting.get(member, 0),
                                       rights=json.loads(got["rights"]) if got else None,
                                       system=system, system_ask=holds["state"] if holds and not system else ""))
            own = await asyncio.to_thread(self.gate.view, w["link_id"]) if w["linked"] else {"grants": [], "requests": [], "history": []}
            if moved := own.pop("moved", None):
                await self.moved(channel, w["id"], w["link_id"], moved)
            asks = [dict(member=r["member"], name=people[r["member"]], note=r["note"], at=r["at"], want=r["want"]) for r in self.db.execute(
                """SELECT member,note,at,'' AS want FROM asks WHERE room=:r AND workspace=:w UNION ALL
                SELECT member,note,at,'system' FROM system_asks WHERE room=:r AND workspace=:w ORDER BY at""", dict(r=room, w=w["id"])) if r["member"] in people]
            if w["linked"]:
                known = {g["member"] for g in own["grants"]}
                own["grants"] = [dict(g, system=system_access.shown(holders.get(g["member"]))) for g in own["grants"]] + [
                    dict(read=False, create=False, modify=False, delete=False, review="before", exceptions=[], revision="", member=m, open=0,
                         system=system_access.shown(g)) for m, g in holders.items() if m not in known]
            notes = {r["id"]: self.db.execute("SELECT note FROM received WHERE link=? AND request=?", (w["link_id"], r["id"])).fetchone() for r in own["requests"]}
            for group in ("grants", "requests", "history"):
                own[group] = [dict(r, name=people.get(r["member"], "Someone who left")) for r in own.get(group, [])]
            for r in own["requests"]:
                r["note"] = notes[r["id"]]["note"] if notes[r["id"]] else ""
            sent = [dict(ref=r["ref"], owner=people.get(r["owner"], ""), paths=json.loads(r["paths"]), note=r["note"], state=r["state"],
                         reason=r["reason"], at=r["at"]) for r in self.db.execute(
                """SELECT * FROM (SELECT sent.*,row_number() OVER (PARTITION BY told.ref IS NULL ORDER BY at DESC,sent.rowid DESC) AS place
                FROM sent LEFT JOIN told USING(ref) WHERE room=? AND workspace=?) WHERE place<=10 ORDER BY at DESC""", (room, w["id"]))]  # what this person sent has room of its own
            answers = [dict(ref=r["ref"], member=r["owner"], owner=people.get(r["owner"], "Someone who left"), paths=json.loads(r["paths"]), applied=json.loads(r["applied"]),
                            undone=r["state"] == "undone", reason=r["reason"], again=bool(r["kept"])) for r in self.db.execute(
                """SELECT * FROM (SELECT * FROM (SELECT sent.*,answers.applied,kept.ref AS kept,told.ref IS NULL AS own,
                        row_number() OVER (PARTITION BY owner,told.ref IS NULL ORDER BY at DESC,sent.rowid DESC) AS place
                    FROM answers JOIN sent USING(ref) LEFT JOIN kept ON kept.ref=sent.ref LEFT JOIN told ON told.ref=sent.ref
                    WHERE room=? AND workspace=?) WHERE place<=5 ORDER BY own DESC,at DESC LIMIT 20) ORDER BY at DESC""",
                (room, w["id"]))]  # the answers to what this person sent first; the others come when these are read
            result.append(dict(answers=answers, id=w["id"], name=w["name"], linked=w["linked"], link_id=w["link_id"], copies=copies, asks=asks, sent=sent,
                               system_stops=stops if w["linked"] else [],
                               system_log=bool(w["linked"] and logged), **own))
        with closing(workspaces.database(self.folder)) as db:
            for g in (g for w in result for g in w.get("grants", []) if g.get("by")):  # a co-owner gave it: who
                g["by"] = (db.execute("SELECT name FROM system_grants WHERE id=?", (g["by"],)).fetchone() or ("",))[0]
        view = {"me": people.get(me, ""), "workspaces": result}
        if listing:
            view["listing"] = rows
        return view
