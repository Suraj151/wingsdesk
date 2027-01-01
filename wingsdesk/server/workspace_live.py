"""Editing one file together, live.

The app of the folder's owner holds the one valid text (live_text.py) and saves it. The other members' apps send changes to
it and get everything back in order, over quick messages (sharing/quick.py). A page talks only to its own app, which does
the same for a file of this computer and for one of another member. The member ID is always the verified one of the sender.

One folder can be shared in several channels, each through its own link. A file is kept once per folder and path (its real
place on the disk), so that windows in #a and #b type into ONE text. What may be done, what was said about the file and its
mark stay per link: each link has its own document ID, its own discussion and its own people.
"""
import asyncio
from .workspace_errors import public_error
import contextlib
import hashlib
import json
import logging
import os
import secrets
import time
import weakref
from collections import deque
from contextlib import closing

from fastapi import HTTPException

from .changes import ChangesError
from .live_text import ID, WIDE, LiveText, apply, check, moved, shaped, units
from .workspace_files import MAX
from . import system_access, workspaces
from wingsdesk.sharing import tags

log = logging.getLogger(__name__)
WAIT = 10                        # seconds for another member's app to answer
FLUSH, PAUSE, LONGEST = .04, .8, 3  # send what is new; save after a pause in the typing, or at the latest then
LOOK, AGAIN = 1, 2               # how often the file on the disk and the permissions are looked at
FULL, TROUBLE = 10, 15           # how often it is asked whether the file itself may be shared; trouble that passes closes nothing
QUIET = 45                       # a window that says nothing for so long is gone
FILES, ITEMS, WORDS = 200, 500, 2000
# Windows on one file (mc19, measured with tests/test_live_crowd_mc19.py): a reader costs ~3 KB of Python heap and ~2-12 KB
# of RSS; the text, the history and each event payload are kept once per file. What limits the count is CPU: every window
# is checked again every FULL seconds (Gate.live_still runs git check-ignore), ~7 % idle at 300 windows, ~50 % at 2000.
# 500 until that check is shared per (link, path). Above it: refused, clearly.
WINDOWS = 500
# Who has the file open and where: told at most this often per file, as changes since the last time. With many windows
# less often (up to 2 s at 500), and edits are gathered a little longer (up to 0.2 s): every message is a request of each
# window's long poll, so W windows x messages per second is the owner's load (large-channel presence, as Slack does it).
CROWD = .25
OPENING = 16  # opens of one file at the same time; one more gets a quick 503 to try again (admission control), never a hang
PEOPLE = 64  # people in the answer to an open, for a window that takes "crowd" deltas
FULL_FILE = "Too many people have this file open."
BUSY = "Many people are opening this file right now. Trying again…"
DISK = "disk0000"
QUEUE, BATCH = 512 * 1024, 256 * 1024  # bytes that may wait for one connection; bytes in one message
COMBINE = ("people", "feedback", "saved", "write", "problem")  # a newer one says all that an older one said
SLOW = "Your connection was slow: the newest text was loaded."
MOVED = "The folder of this workspace moved. Open the file again from the new folder."
MOVED_REFUSED = "Not saved: this workspace now uses another folder"  # the Gate's answer (workspace_gate.MOVED)
OPS = ("open", "push", "pull", "cursor", "leave", "feedback", "versions", "version", "files", "search", "talk", "say", "askedtalk", "askedsay", "index")
WHOLE = ("open", "files", "search", "talk", "say", "askedtalk", "askedsay", "index")  # about a copy, not about an open file
_lives = weakref.WeakSet()  # every Live of this app, for access_removed()
_loop = None  # the loop the files are open in, for a hook that is called from another thread


REMOVED = "Access removed from #"  # workspace_gate.REMOVED: the one wording, + the channel's name


def removed_text(channel):
    return REMOVED + str(label(channel))


def worded(channel, text):
    """An access-removed sentence, made by whichever app, with the name THIS app shows for the channel: the owner's app
    and the Gate know a joined team channel only by its key (shared-…), a member sees its name (#two)."""
    return removed_text(channel) if isinstance(text, str) and text.startswith(REMOVED) else text


def reworded(channel, events):
    return [dict(e, why=worded(channel, e["why"])) if isinstance(e, dict) and e.get("t") in ("closed", "problem") else e for e in events]


def label(channel):
    """The name a person sees for a channel. A joined team channel is known here by its key (shared-…): its name is
    the one in this app's own list of channels."""
    try:
        if isinstance(channel, str) and channel.startswith("shared-"):
            from .routes import shared
            return shared.guest.get(channel).channel or channel
    except Exception:  # not joined here (any more): the key itself
        pass
    return channel


def mark(link, path):
    """Stands for a file where its name must not be told."""
    return hashlib.sha256(f"{link}\0{path}".encode()).hexdigest()[:24]


class Window:
    def __init__(self, channel, room, member, name, client):
        self.channel, self.room, self.member, self.name, self.client = channel, room, member, name, client
        self.seen = self.checked = time.monotonic()
        self.write, self.place, self.typed, self.workspace = False, None, 0, None
        self.full, self.bad = self.seen, 0
        self.link = None  # the link of the channel this window opened the file through
        self.mine = False  # a window of this app's own person (the owner of the folder)
        self.ended, self.ticket = False, None  # access of its link ended (stop_sending); the Gate's ticket of its last check
        self.deltas = False  # it takes "crowd" changes instead of the whole "people" list (mc19)

    @property
    def key(self):
        return self.room, self.member, self.client, self.link


class Outbox:
    """What waits for one connection: one app, one channel's link, one file. Bounded by bytes."""

    def __init__(self):
        self.events, self.size, self.behind, self.task = deque(), 0, False, None
        self.everyone = False  # "crowd" changes were dropped: the whole list follows


class Notes:
    """What was said about a file through one link, with places that move along with the text."""

    def __init__(self):
        self.items, self.moved = {}, False


class File:
    def __init__(self, link, path, text, where=None):
        """`link`: the one it is read and saved through, a link with an open window; `where`: the folder's real place."""
        self.id, self.link, self.path = secrets.token_hex(12), link, path
        self.where = where or link
        self.docs, self.by_doc = {link: self.id}, {self.id: link}  # one document ID per link
        self.notes = {}  # link -> Notes
        self.windows_ends = "\r\n" in text
        self.text = LiveText(text.replace("\r\n", "\n"), MAX)
        self.disk, self.saved = text, 0  # what the file has, and the version that is
        self.stamp = None  # (where it is, its identity) when it was last read
        self.open, self.writers, self.events = {}, {}, []
        self.lock, self.first, self.last, self.problem, self.bad = asyncio.Lock(), 0, 0, "", 0
        self.looked = time.monotonic()
        self.crowd = {}  # link -> {client: person} last told
        self.crowd_due = False  # a "crowd" message is planned

    @property
    def items(self):
        """The feedback of the link it is saved through."""
        return self.notes.setdefault(self.link, Notes()).items

    def doc(self, link):
        if link not in self.docs:
            self.docs[link] = secrets.token_hex(12)
            self.by_doc[self.docs[link]] = link
        return self.docs[link]

    def place(self, link, items):
        """Feedback as it was kept. The file may have been changed while nobody had it open: its words are looked for again."""
        text = self.text.raw
        notes = self.notes[link] = Notes()
        notes.items = {i["id"]: i for i in items}
        for item in items:
            if item["from"] is None:
                continue  # about the whole file
            quote, start = item["quote"].encode(WIDE), 2 * item["from"]
            if text[start:start + len(quote)] == quote and 2 * item["to"] <= len(text):
                continue
            found, at = [], text.find(quote) if quote.strip(b"\0\n \t") else -1
            while at >= 0 and len(found) < 1000:
                if at % 2 == 0:
                    found.append(at)
                at = text.find(quote, at + 1)
            size = len(text) // 2
            start = min(found, key=lambda f: abs(f - start)) // 2 if found else min(item["from"], size)
            item.update({"from": start, "to": min(start + len(quote) // 2, size) if found else start})

    def shift(self, updates):
        for u in updates:
            for notes in self.notes.values():
                for item in notes.items.values():
                    if item["from"] is None:
                        continue
                    a, b = moved(u["changes"], [(item["from"], 1), (item["to"], -1)])
                    if (a, b) != (item["from"], item["to"]):
                        item.update({"from": min(a, max(a, b)), "to": max(a, b)})
                        notes.moved = True

    def on_disk(self):
        text = self.text.text
        return text.replace("\n", "\r\n") if self.windows_ends else text


class Live:
    def __init__(self, gate, who, linked, send, announce, edited=None, talked=None, allowed=None, lost=None, ended=None):
        """`who(channel)` -> (room, own member ID, {member ID: name}); `linked(channel, workspace)`: the folder's link;
        `send(channel, member, body)`: a quick message; `announce(event)`: to the own pages; `edited(file, windows)`: told when
        somebody's typing was saved; `talked(channel, room, workspace, file mark, member, done)`: after a message in a discussion."""
        self.gate, self.who, self.linked, self.send, self.announce = gate, who, linked, send, announce
        self.edited = edited or (lambda file, windows: None)
        self.talked = talked or (lambda *what: None)
        self.allowed_agent = allowed  # (channel, link, member, message, agent): raises when the agent may not work here
        self.lost, self.ended = lost, ended  # workspace_access.py: nothing is allowed any more, said by the owner's app and heard by the other
        self.files, self.by_path, self.away, self.waiting, self.opening = {}, {}, {}, {}, {}
        self.admitted = {}  # (folder, path) -> opens under way (OPENING)
        self.known = {}  # (link, member) -> (when, rights, Gate ticket or None): read once for all files of a person
        self.task, self.closing = None, False
        self.removed = set()  # links whose access was removed (close_access): nothing more goes through them
        self.outboxes = {}  # (file ID, channel, member, link) -> Outbox
        self.going, self.tasks = set(), set()  # deleted channels being closed, and those tasks
        self.draining = set()  # the outboxes' tasks, also of an outbox that was replaced (see stop_tasks)
        self.timers = set()  # flushes that are due shortly
        _lives.add(self)

    def where(self, link):
        """The real place of a link's folder: links of one folder in several channels share their open files.
        The place is only where the text is kept: it never allows anything. What a window may do is asked of its own link."""
        return self.place(link)[0]

    def place(self, link):
        """(the real place of the folder, whether the link was untagged from its channel)"""
        row, off = None, False
        try:
            with closing(workspaces.database(self.gate.data)) as db:
                row = db.execute("SELECT folder FROM links WHERE token=?", (link,)).fetchone()
                with contextlib.suppress(Exception):
                    off = workspaces.is_off(link, db=db)  # the one check for an untagged link
        except Exception as error:  # a job copy, or a gate without a folder list: the link alone
            log.debug("The folder of a link was not looked up: %s", type(error).__name__)
        return (os.path.realpath(row[0]) if row and row[0] else "link:" + str(link)), off

    async def receives(self, channel, member, link):
        """Whether a window of this member, through this link, may still get what happens in the file. Asked before every
        message, of THAT link: once a second at most (recheck() and close_access() forget what was read)."""
        if link in self.removed:
            return False
        me = self.me_in(channel)
        if me is None:  # the channel was deleted: no access, and its windows close
            self.channel_gone(channel)
            return False
        if member == me:
            return True
        at, rights = self.known.get((link, member), (0, None))[:2]
        if not rights or time.monotonic() - at > LOOK:
            try:
                rights = await asyncio.to_thread(self.gate.may, link, member)
            except Exception:
                return False
            self.known[link, member] = time.monotonic(), rights, None
        return bool(rights["read"]) and link not in self.removed

    def me_in(self, channel):
        """This app's member ID in the channel, None when the channel is gone. Background work asks this, never who()."""
        try:
            return self.who(channel)[1]
        except Exception:
            return None

    def channel_gone(self, channel):
        """A deleted channel: its windows close with the access-removed message, typing saved first (close_access)."""
        if channel in self.going:
            return
        self.going.add(channel)

        async def close():
            try:
                for link in {w.link for f in list(self.by_path.values()) for w in f.open.values() if w.channel == channel}:
                    await self.close_access(channel, link)
            except Exception as error:
                log.warning("Windows of a deleted channel were not closed: %s", type(error).__name__)
            finally:
                self.going.discard(channel)
        self.track(close())

    def views(self, where, link):
        """(path, file) of the files of this folder that a window of this link has open."""
        return [(path, f) for (at, path), f in self.by_path.items() if at == where and any(w.link == link for w in f.open.values())]

    # --- From the own page ---

    async def page(self, channel, op, body):
        check(op in OPS, "Invalid request")
        _, me, people = self.who(channel)
        if op in WHOLE:
            owner = me if body.get("owner") == "me" else body.get("owner")
            check(isinstance(owner, str) and owner in people, "Unknown member", 404)
        else:
            check(isinstance(body.get("doc"), str))
            owner = me if body["doc"] in self.files else self.away.get(body["doc"], (None, None))[1]
            if owner is None:
                return {"gone": True}  # this app or the owner's was started again: the page opens the file once more
        if owner == me:
            # The own agent, asked by a member: that member's rights count. Only from this app, never from a letter.
            return await self.do(channel, me, op, body, body.get("for") if op in ("talk", "say") else None)
        got = await self.call(channel, owner, op, body)
        if op == "open":
            good = all(isinstance(got.get(k), t) for k, t in (("doc", str), ("version", int), ("text", str), ("people", list), ("feedback", list)))
            check(good and ID.fullmatch(got["doc"]), "The other app gave an answer that can’t be read.", 502)
            while len(self.away) >= 500:
                self.away.pop(next(iter(self.away)))
            self.away[got["doc"]] = channel, owner
        elif op == "index":
            check(isinstance(got, dict) and got.get("ok") is True, "Invalid index response", 502)
        elif op in WHOLE:
            check(isinstance(got, dict) and (op == "files" and (got.get("same") is True or isinstance(got.get("folders"), list) and all(isinstance(f, dict) and isinstance(f.get("folder"), str) for f in got["folders"]))
                                             or isinstance(got.get("files"), list) and all(isinstance(f, dict) and isinstance(f.get("path"), str) for f in got["files"])),
                  "The other app gave an answer that can’t be read.", 502)
        return got

    async def call(self, channel, owner, op, body):
        ref, future = secrets.token_hex(12), asyncio.get_running_loop().create_future()
        body = dict(body, by_agent=bool(system_access.AGENT.get()))
        self.waiting[ref] = future, channel, owner
        try:
            await self.send(channel, owner, {"live": op, "ref": ref, "data": body})
            reply = await asyncio.wait_for(future, WAIT)
        except asyncio.TimeoutError:
            raise HTTPException(504, "The owner’s app did not answer. Your text stays here and is sent again.") from None
        finally:
            self.waiting.pop(ref, None)
        if isinstance(reply.get("error"), str):
            if reply.get("none") is True and self.ended and body.get("workspace"):
                await self.ended(channel, body["workspace"], owner)
            raise ChangesError(reply["status"] if reply.get("status") in (403, 404, 409, 413, 422, 429, 503) else 409, worded(channel, reply["error"][:1000]))
        check(isinstance(reply.get("data"), (dict, list)), "The other app gave an answer that can’t be read.", 502)
        return reply["data"]

    # --- From other members' apps ---

    async def came(self, channel, sender, body):
        kind, data = body.get("live"), body.get("data")
        if kind == "reply":
            future, at, owner = self.waiting.get(body.get("ref"), (None, None, None))
            if future and (at, owner) == (channel, sender) and not future.done():
                future.set_result(body)
        elif kind == "events":
            if self.away.get(body.get("doc")) == (channel, sender) and isinstance(body.get("events"), list):
                await self.announce({"type": "live_file", "doc": body["doc"], "events": reworded(channel, body["events"])})
        elif kind == "removed":  # from the owner of a file this app has open: shown as for the owner's own pages
            if isinstance(body.get("workspace"), str) and len(body["workspace"]) <= 200 and (channel, sender) in self.away.values():
                await self.announce({"type": "workspace-access-removed", "channel": channel, "workspace": body["workspace"],
                                     "own_id": None, "message": removed_text(channel)})
        elif kind in OPS and isinstance(data, dict):
            reply = {"live": "reply", "ref": body.get("ref")}
            of_agent = system_access.AGENT.set(bool(kind.startswith("asked") or data.get("by_agent") is not False))
            try:
                reply["data"] = await self.do(channel, sender, kind, data)
            except Exception as error:  # the gate's sentences are meant for people; anything else stays here
                status, message = public_error(error)
                reply.update(error=message, status=status)
                if status == 403 and self.lost and data.get("workspace"):
                    try:
                        if said := await self.lost(channel, await self.linked(channel, data["workspace"]), sender):
                            reply.update(none=True, error=said)
                    except Exception as error:  # then the first sentence stays
                        log.debug("Access was not looked up: %s", type(error).__name__)
            finally:
                system_access.AGENT.reset(of_agent)
            await self.send(channel, sender, reply)

    # --- The owner's side ---

    async def do(self, channel, member, op, data, behalf=None):
        room, me, people = self.who(channel)
        check(member in people, "Unknown member", 403)
        own = None if member == me else member
        if behalf is not None:
            check(member == me and behalf in people and behalf != me, "Unknown member", 403)
            own = behalf
        if op == "open":
            return await self.start(channel, room, member, people[member], own, data)
        if op in WHOLE:
            link = await self.linked(channel, data.get("workspace"))
            if op == "index":
                from .workspace_git import apply
                check(own is not None, "Member required", 403)
                return await asyncio.to_thread(apply, self.gate, link, data, own)
            where = await asyncio.to_thread(self.where, link)
            if op == "search":
                return await self.gate.offload(self.gate.search, link, own, data.get("words"), data.get("case") is True,
                                               data.get("word") is True, data.get("regex") is True, data.get("include") or "", data.get("exclude") or "")
            if op.startswith("asked"):  # an agent that several people may ask; an older app doesn't know these words
                check(own, "Invalid request")
                op = op.removeprefix("asked")
                _, limit = await self.allowed_agent(channel, link, member, data.get("message"), data.get("agent"))
            else:
                limit = (), ()
            if op in ("talk", "say"):
                rights = await asyncio.to_thread(self.gate.may, link, own, limit)
                check(rights["read"], "You no longer have access to this workspace.", 403)
                return await (self.talk(link, where, own, limit, data) if op == "talk" else self.say(channel, room, link, own, limit, people[member], member, data))
            if data.get("mark"):  # which file a grey line is about: one with a discussion, earlier texts, or open now
                about = [p for p in await asyncio.to_thread(self.gate.known_paths, link) | {p for p, _ in self.views(where, link)}
                         if mark(link, p) == data["mark"]]
                shared = await asyncio.to_thread(self.gate.shared, link, own, about, ((), ()), True) if about else set()
                return {"files": [{"path": p} for p in sorted(shared)]}
            if isinstance(data.get("path"), str):  # for a tag of its discussion
                path = data["path"]
                ok = path in await asyncio.to_thread(self.gate.shared, link, own, [path], ((), ()), True)
                if ok:
                    await asyncio.to_thread(self.gate.tagged, link, path)
                return {"files": [{"path": path, "mark": mark(link, path)}] if ok else []}
            if isinstance(data.get("find"), str):  # Go to file: names with these letters
                return await self.gate.offload(self.gate.find, link, own, data["find"])
            rights = await asyncio.to_thread(self.gate.may, link, own)
            may = await asyncio.to_thread(lambda: [people[m] for m in people if m == me or self.gate.may(link, m)["read"]])
            open_now = self.views(where, link)
            inside = await asyncio.to_thread(self.gate.shared, link, own, [p for p, _ in open_now]) if open_now else set()
            about = {"members": may, "rights": {k: rights[k] for k in ("read", "create", "modify", "delete", "review")},
                     "people": {path: self.people(f, link) for path, f in open_now if path in inside}}
            if isinstance(data.get("folders"), list):  # one folder at a time: what the tree has open
                folders = await asyncio.to_thread(self.gate.folders, link, own, data["folders"][:200])
                size, kept = 0, []
                for f in folders:  # one answer has to fit into one message
                    size += sum(len(r["path"]) + 40 for r in f.get("rows", ()))
                    kept.append(f if size <= 2 * self.gate.PAGE_BYTES or not kept else {"folder": f["folder"], "later": True})
                changed = await asyncio.to_thread(self.gate.changed, link, own, data.get("changes") or "", repo=data.get("repo") or "",
                                                  force=data.get("force") is True and rights["modify"] and rights["review"] != "before")
                return {"folders": kept, "changed": changed, **about}
            # An app from before folders were asked one by one: the names of the files, as many as Go to file finds.
            names = await self.gate.offload(self.gate.names, link, own)
            tag = hashlib.sha256(json.dumps(names).encode()).hexdigest()
            return {**({"same": True} if data.get("known") == tag else {"files": names["files"], "tag": tag}), **about}
        file = self.files.get(data.get("doc"))
        window = file and file.open.get((room, member, data.get("client"), file.by_doc.get(data["doc"])))
        if op == "leave":
            if window:
                self.leave(file, window)
            return {"ok": True}
        if not window:
            return {"gone": True}
        window.seen, window.name = time.monotonic(), people[member]
        # Where a cursor stands gives nothing away: the check of every AGAIN seconds is enough for it.
        rights = await self.allowed(file, window, own) if op != "cursor" or window.seen - window.checked > AGAIN else None
        return await getattr(self, op)(file, window, rights, data)

    async def allowed(self, file, window, own, again=False):
        """`again`: the look of every AGAIN seconds, for which what was just read for another file is good enough."""
        shared, full = True, own and (not window.checked or time.monotonic() - window.full > FULL)
        at, rights, ticket = self.known.get((window.link, own), (0, None, None)) if again and not full else (0, None, None)
        if not rights or ticket is None or time.monotonic() - at > LOOK:
            at = time.monotonic()
            if full:  # an exception taken back, or the file is ignored by Git now
                _, still = await asyncio.to_thread(self.gate.live_still, window.link, own, file.path)
                shared = bool(still)
            ticket, rights = await asyncio.to_thread(self.gate.ticket, window.link, own)
            self.known[window.link, own] = at, rights, ticket
        window.ticket = ticket
        window.checked, window.bad = at, 0
        if full:
            window.full = at
        if why := "You no longer have access to this workspace." if not rights["read"] else "" if shared else "This file is no longer shared.":
            await self.close(file, window, why)
            raise ChangesError(403, why)
        window.secrets = not own or file.path in rights["exceptions"]
        write = self.may_write(file, rights)
        if write != window.write:
            window.write = write
            await self.tell(file, [window], [{"t": "write", "write": write}])
        return rights

    async def still(self, file, secret):
        """Another program wrote into the file. Who may not read that gets none of it: a key in it, or Git ignores the file now."""
        for window in list(file.open.values()):
            own = None if window.mine else window.member
            window.checked = 0
            try:
                await self.allowed(file, window, own)
                if secret and not window.secrets:
                    await self.close(file, window, "This file is no longer shared.")
            except ChangesError:
                await self.close(file, window, "This file is no longer shared.")

    @staticmethod
    def may_write(file, rights):
        mixed = not file.windows_ends and "\r" in file.disk or file.windows_ends and file.disk != file.disk.replace("\r\n", "\n").replace("\n", "\r\n")
        return bool(rights["modify"] and rights["review"] in ("end", "full") and not mixed)

    @contextlib.asynccontextmanager
    async def turn(self, key):
        """One after the other, for as long as anybody opens this file."""
        turn = self.opening.setdefault(key, [asyncio.Lock(), 0])
        turn[1] += 1
        try:
            async with turn[0]:
                yield
        finally:
            turn[1] -= 1
            if not turn[1]:
                self.opening.pop(key, None)

    async def start(self, channel, room, member, name, own, data):
        path, client = data.get("path"), data.get("client")
        check(isinstance(path, str) and isinstance(client, str) and ID.fullmatch(client) and client != DISK)
        link = await self.linked(channel, data.get("workspace"))
        check((await asyncio.to_thread(self.gate.may, link, own))["read"], "Read access required", 403)
        global _loop
        _loop = asyncio.get_running_loop()
        for _ in range(3):  # the file was forgotten while this open waited (look, a moved folder): opened again
            where, off = await asyncio.to_thread(self.place, link)
            check(not off, removed_text(channel), 403)
            self.removed.discard(link)  # tagged again: it opens as before
            key = (where, path)
            known = self.by_path.get(key)
            again = (room, member, client, link)  # Window.key: a window opened again (reconnect) takes its own place
            check(not known or len(known.open) < WINDOWS or again in known.open, FULL_FILE, 429)  # at once, before any work
            check(self.admitted.get(key, 0) < OPENING, BUSY, 503)
            self.admitted[key] = self.admitted.get(key, 0) + 1
            try:
                if known and link in known.notes:  # open already through this link: only this person's check, in parallel
                    text, rights, ticket = await asyncio.to_thread(self.gate.live_open, link, own, path, ticket=True)
                    file = self.by_path.get(key)
                else:
                    file = None
                if file is None or file is not known:
                    async with self.turn(key):  # the first window of the file or of this link: one after the other
                        text, rights, ticket = await asyncio.to_thread(self.gate.live_open, link, own, path, ticket=True)
                        file = self.by_path.get(key)
                        if not file:
                            check(len(self.by_path) < FILES, "Too many files are open.", 429)
                            file = File(link, path, text, where)
                            self.files[file.id] = self.by_path[key] = file
                        if link not in file.notes:  # the first window of this link: its own discussion
                            file.place(link, await asyncio.to_thread(self.gate.feedback, link, path))
                            self.files[file.doc(link)] = file
            finally:
                self.admitted[key] -= 1
                if not self.admitted[key]:
                    del self.admitted[key]
            if self.by_path.get(key) is file:
                break  # from here to the window being in place nothing waits: the watch can not forget it in between
            self.forget(file)  # also the document ID this open gave it: nothing may type into a forgotten file
        else:
            raise ChangesError(503, BUSY)
        check(len(file.open) < WINDOWS or again in file.open, FULL_FILE, 429)
        window = Window(channel, room, member, name, client)
        window.workspace, window.link, window.mine = data.get("workspace"), link, own is None
        window.deltas, window.ticket = data.get("deltas") is True, ticket
        window.write, window.secrets = self.may_write(file, rights), not own or path in rights["exceptions"]
        file.open[window.key] = window
        # Access may have ended while this open waited (a revoke, an untag): stop_sending did not see this window yet.
        # Asked again now that it is in place, so a later change finds it and an earlier one closes it here at once.
        # Cancelled or failed meanwhile: this window leaves again, and only this one (a newer open of the same client
        # keeps its place); the watch closes a file nobody has open.
        try:
            still = await asyncio.to_thread(self.gate.still, ticket)
        except BaseException:
            if file.open.get(window.key) is window:
                self.leave(file, window)
            self.run()
            raise
        if not still:
            self.known.pop((link, None if own is None else member), None)  # the next look asks again
            self.run()  # first: telling the window may be cancelled, and the watch must still close an empty file
            if file.open.get(window.key) is window:
                await self.close(file, window, self.gate.CHANGED)
            raise ChangesError(403, self.gate.CHANGED)
        self.run()
        self.crowd(file)
        return {"doc": file.doc(link), "version": file.text.version, "text": file.text.text, "write": window.write,
                "people": self.people(file, link, PEOPLE if window.deltas else None), "feedback": list(file.notes[link].items.values()), "me": member, "own": own is None, "problem": file.problem, "saved": file.saved, "mark": mark(link, path)}

    async def push(self, file, window, rights, data):
        check(window.write, "You may only read this file.", 403)
        async with file.lock:
            # It may have waited here for another writer while its access ended. Checked at the moment of the change:
            # stop_sending ended the window synchronously (untag, removal); the Gate's ticket of the check that allowed
            # this push (folder, epoch, this member's grant revisions) catches a revoke, revoke + the same grant, a re-tag.
            ok = window.ticket is not None and await asyncio.to_thread(self.gate.still, window.ticket)
            if not ok:
                self.known.pop((window.link, None if window.mine else window.member), None)  # the next look asks again
                if file.open.get(window.key) is window:  # only this window closes; what it sent goes back as a draft
                    await self.close(file, window, self.gate.CHANGED, self.draft(file, data))
                raise ChangesError(403, self.gate.CHANGED)
            check(file.open.get(window.key) is window and not window.ended and window.write,
                  "You no longer have access to this workspace.", 403)
            new = file.text.push(window.client, data.get("version"), data.get("updates"))
            if new is None:
                return {"stale": True}
            now = window.typed = time.monotonic()
            file.first, file.last, file.problem = file.first or now, now, ""
            file.writers[window.link, window.member] = window  # one person can type in #a and in #b
            file.shift(new)
            self.add(file, [{"t": "update", **u} for u in new])
        self.crowd(file)
        return {"ok": True}

    async def pull(self, file, window, rights, data):
        updates = file.text.since(data.get("since"))
        if updates is None:
            return {"reset": {"text": file.text.text, "version": file.text.version}}
        return {"updates": updates, "version": file.text.version, "people": self.people(file, window.link),
                "feedback": list(file.notes[window.link].items.values()), "write": window.write, "saved": file.saved, "problem": file.problem}

    async def cursor(self, file, window, rights, data):
        place = [data.get(k) for k in ("anchor", "head", "version")]
        check(all(type(p) is int and 0 <= p < 2**31 for p in place))
        if window.place != place:
            window.place = place
            self.crowd(file)
        return {"ok": True}

    async def versions(self, file, window, rights, data):
        return {"versions": await asyncio.to_thread(self.gate.versions, window.link, file.path)}

    async def version(self, file, window, rights, data):
        text = await asyncio.to_thread(self.gate.version_text, window.link, file.path, data.get("id"), window.secrets)
        return {"text": text.replace("\r\n", "\n")}

    @staticmethod
    def speak(items, name, member, data, text=None, own=False):
        """The message or the mark that `data` adds to what was said about a file: {id: item}. `text`: the open file's.
        `own`: from the owner of the workspace. Only they and who started a discussion may close it and open it again."""
        do, key, words, agent = data.get("do"), data.get("id"), data.get("text", ""), data.get("agent", "")
        if do == "react":
            from .store import reaction_emoji
            check(isinstance(key, str) and key in items, "This message is gone.", 404)
            emoji = reaction_emoji(data.get("emoji"))
            check(emoji is not None, "Choose one emoji.")
            item = dict(items[key])
            target = item
            if "answer" in data:  # answers are append-only in the owner's original order
                index = data["answer"]
                answers = item["answers"] = list(item["answers"])
                check(type(index) is int and 0 <= index < len(answers), "This reply is gone.", 404)
                target = answers[index] = dict(answers[index])
            reactions = dict(target.get("reactions", {}))
            if not emoji or reactions.get(name) == emoji:
                reactions.pop(name, None)
            else:
                reactions[name] = emoji
            if reactions:
                target["reactions"] = reactions
            else:
                target.pop("reactions", None)
            return {key: item}
        check(do in ("add", "reply", "done", "open") and isinstance(words, str) and len(words) <= WORDS and isinstance(agent, str) and len(agent) <= 64)
        check(do in ("done", "open") or words.strip(), "Write what you want to say.")
        said = dict(who=name, member=member, agent=agent, text=words.strip(), at=time.time())
        if refs := [{k: v for k, v in r.items() if k != "start"} for r in tags.shape(data.get("refs")) if "#" + r["label"] in words]:
            said["refs"] = refs
        if do == "add":
            check(len(items) < ITEMS, "This file has too many messages already.", 409)
            start, end, quote, new = data.get("from"), data.get("to"), "", secrets.token_hex(12)
            if start is not None or end is not None:  # otherwise it is about the whole file
                check(text is not None and type(start) is int and type(end) is int and 0 <= start <= end and 2 * end <= len(text.raw))
                if start == end:  # nothing selected: the line where the cursor stands
                    whole, at = text.text, len(text.raw[:2 * start].decode(WIDE, "ignore"))
                    first, last = whole.rfind("\n", 0, at) + 1, whole.find("\n", at)
                    line = whole[first:last if last >= 0 else None]
                    left = first + len(line) - len(line.lstrip())
                    start, end = units(whole[:left]), units(whole[:left] + line.strip())
                quote = text.raw[2 * start:2 * min(end, start + 200)].decode(WIDE, "ignore")
            return {new: dict(said, id=new, quote=quote, done=False, answers=[], **{"from": start, "to": end})}
        check(isinstance(key, str) and key in items, "This message is gone.", 404)
        item = items[key]
        if do == "reply":
            check(len(item["answers"]) < 100, "Start a new one: this has too many answers.", 409)
            item["answers"].append(said)
        else:
            # A member's ID counts in one channel only, and a folder can be in several: the name belongs to it.
            check(own or (item["member"], item["who"]) == (member, name), "Only the person who started this discussion and the owner of the workspace can do that.", 403)
            if item["done"] != (do == "done"):  # the first one stays, when two do it at once
                item["done"] = do == "done"
                item["by"] = name if item["done"] else ""
        return {key: item}

    async def said(self, file, link, name, member, data, own=False):
        async with file.lock:
            notes = file.notes[link]
            new = self.speak(notes.items, name, member, data, file.text, own)
            await asyncio.to_thread(self.gate.feedback, link, file.path, lambda _: new)
            notes.items.update(new)
            self.add(file, [{"t": "feedback", "items": list(notes.items.values()), "version": file.text.version, "for": link}])
        return next(iter(new))

    async def feedback(self, file, window, rights, data):
        if data.get("do") == "add" and data.get("from") is not None and data.get("version") != file.text.version:
            return {"stale": True}  # the text changed meanwhile: the editor has it in a moment, and sends the right place
        key = await self.said(file, window.link, window.name, window.member, data, window.mine or system_access.whole(rights))
        if data["do"] != "react":
            self.talked(window.channel, window.room, window.workspace, mark(window.link, file.path), window.member, data["do"])
        return {"ok": True, "id": key}

    async def remark(self, link, path, name, member, words):
        """The reason of a declined suggestion, kept with the file."""
        data = dict(do="add", text=words)
        file = self.by_path.get((await asyncio.to_thread(self.where, link), path))
        if file and link in file.notes:
            await self.said(file, link, name, member, data)
        else:
            await asyncio.to_thread(self.gate.feedback, link, path, lambda items: self.speak(items, name, member, data))

    async def talk(self, link, where, own, limit, data):
        """What is still open in the discussions of the files this person may read, for an agent that was asked there."""
        kept = await asyncio.to_thread(self.gate.discussions, link)
        kept.update({path: list(f.notes[link].items.values()) for (at, path), f in self.by_path.items() if at == where and link in f.notes})
        paths = await asyncio.to_thread(self.gate.shared, link, own, list(kept), limit) if kept else set()
        return {"files": [{"path": path, "items": [dict(i, line=self.line(where, path, i)) for i in items if not i["done"]]}
                          for path, items in sorted(kept.items())
                          if path in paths and data.get("mark") in (None, mark(link, path)) and any(not i["done"] for i in items)]}

    def line(self, where, path, item):
        file = self.by_path.get((where, path))
        return file.text.raw[:2 * item["from"]].decode(WIDE, "ignore").count("\n") + 1 if file and item["from"] is not None else None

    async def say(self, channel, room, link, own, limit, name, member, data):
        """A message in a discussion without a window of the file: from an agent."""
        path = data.get("path")
        check(data.get("do") == "reply" and isinstance(path, str), "No such discussion.", 404)
        check(path in await asyncio.to_thread(self.gate.shared, link, own, [path], limit, True), "No such discussion.", 404)
        file = self.by_path.get((await asyncio.to_thread(self.where, link), path))
        if file and link in file.notes:
            await self.said(file, link, name, member, data)
        else:
            await asyncio.to_thread(self.gate.feedback, link, path, lambda items: self.speak(items, name, member, data))
        self.talked(channel, room, data.get("workspace"), mark(link, path), member, data["do"])
        return {"files": [{"path": path}]}

    # --- Telling the windows ---

    @staticmethod
    def person(w, now):
        return dict(client=w.client, member=w.member, name=w.name, writing=now - w.typed < 3 if w.typed else False,
                    **dict(zip(("anchor", "head", "version"), w.place or (None, None, None))))

    def people(self, file, link, most=None):
        """Who has the file open through this link: the people of one channel are not shown in another. `most`: for a
        window that opens among very many, those who write first and at most that many: each open would otherwise
        carry the whole list (W opens x W people); later changes come as "crowd" deltas."""
        now = time.monotonic()
        here = [w for w in file.open.values() if w.link == link]
        if most is not None and len(here) > most:
            here = sorted(here, key=lambda w: -w.typed)[:most]
        return [self.person(w, now) for w in here]

    def crowd(self, file):
        """Somebody came, went, moved the cursor or typed. Told once per CROWD for all of it, and only what changed
        (Slack/Discord presence style): with W windows that is O(changes x W) bytes, not O(W x W) per keystroke."""
        if not file.crowd_due:
            file.crowd_due = True
            timer = asyncio.get_running_loop().call_later(min(2, CROWD * max(1, len(file.open) / 50)), lambda: (self.timers.discard(timer), self.crowd_now(file)))
            self.timers.add(timer)

    def crowd_now(self, file):
        file.crowd_due = False
        now, links = time.monotonic(), {}
        for w in file.open.values():
            links.setdefault(w.link, {})[w.client] = self.person(w, now)
        for link in set(links) | set(file.crowd):
            people, before = links.get(link, {}), file.crowd.get(link, {})
            came = [p for c, p in people.items() if before.get(c) != p]
            gone = [c for c in before if c not in people]
            if not came and not gone:
                continue
            if people:
                file.crowd[link] = people
            else:
                file.crowd.pop(link, None)
            file.events = [e for e in file.events if e["t"] != "people" or e.get("for") != link]
            # The whole list only for windows of an older app; "crowd" changes are never combined or dropped quietly.
            self.add(file, [{"t": "people", "people": list(people.values()), "for": link, "only": "full"},
                            {"t": "crowd", "set": came, "gone": gone, "for": link, "only": "delta"}])

    def add(self, file, events):
        file.events += events
        if len(file.events) == len(events):
            timer = asyncio.get_running_loop().call_later(min(.2, FLUSH * max(1, len(file.open) / 80)), lambda: (self.timers.discard(timer), self.track(self.flush(file))))
            self.timers.add(timer)

    def track(self, work):
        task = asyncio.ensure_future(work)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def flush(self, file):
        events, file.events = file.events, []
        if events:
            await self.tell(file, list(file.open.values()), events)

    async def tell(self, file, windows, events, checked=True):
        """Each app once per link, also if it has the file open in several windows. An event `for` one link goes only there.
        Events wait in the connection's outbox and are checked against the rights of THAT link before every message.
        `checked` False, only for `closed`: past the outbox, at once and first."""
        groups = {}
        for w in windows:
            group = groups.setdefault((w.channel, w.member, w.link), [True])
            group[0] = group[0] and w.deltas
        shared = {}  # (link, deltas) -> the events and their sizes: made once, sent to many
        for (channel, member, link), (deltas,) in groups.items():
            if (link, deltas) not in shared:
                kind = "delta" if deltas else "full"
                told = [e if "for" not in e and "only" not in e else {k: v for k, v in e.items() if k not in ("for", "only")}
                        for e in events if e.get("for", link) == link and e.get("only", kind) == kind]
                shared[link, deltas] = told, [len(json.dumps(e, ensure_ascii=False).encode()) for e in told] if checked else None
            told, sizes = shared[link, deltas]
            if not told:
                continue
            if checked:
                self.enqueue(file, (file.id, channel, member, link), told, sizes)
            else:  # whose window it is was noted when it opened: also known when the channel is gone
                mine = any(w.mine for w in windows if (w.channel, w.member, w.link) == (channel, member, link))
                await self.deliver(channel, member, file.doc(link), told, mine)

    async def deliver(self, channel, member, doc, told, mine=None):
        try:
            if mine if mine is not None else member == self.me_in(channel):
                await self.announce({"type": "live_file", "doc": doc, "events": reworded(channel, told)})
            else:
                await self.send(channel, member, {"live": "events", "doc": doc, "events": told})
        except Exception as error:  # away for a moment: it sees the gap and asks for what it missed
            log.debug("A window was not told: %s", type(error).__name__)

    def enqueue(self, file, key, told, sizes=None):
        """Edits are never combined. Refresh notices (COMBINE) keep only the newest. More than QUEUE bytes waiting: a slow
        connection. Its edits are dropped from the outbox (the file keeps every one), and once it is free one snapshot follows."""
        box = self.outboxes.get(key)
        if box is None:
            box = self.outboxes[key] = Outbox()
        for i, e in enumerate(told):
            if e["t"] in COMBINE:
                for old in [o for o in box.events if o[0]["t"] == e["t"]]:
                    box.events.remove(old)
                    box.size -= old[1]
            if e["t"] == "update" and box.behind:
                continue  # the snapshot has it
            if e["t"] == "crowd" and box.everyone:
                continue  # the whole list follows
            size = sizes[i] if sizes else len(json.dumps(e, ensure_ascii=False).encode())
            box.events.append((e, size))
            box.size += size
        if box.size > QUEUE:
            box.everyone = box.everyone or any(o[0]["t"] == "crowd" for o in box.events)
            box.events = deque(o for o in box.events if o[0]["t"] not in ("update", "crowd"))
            box.size, box.behind = sum(o[1] for o in box.events), True
        if not box.task or box.task.done():
            box.task = asyncio.create_task(self.drain(file, key, box))
            self.draining.add(box.task)
            box.task.add_done_callback(self.draining.discard)

    async def drain(self, file, key, box):
        _, channel, member, link = key
        try:
            while self.outboxes.get(key) is box and (box.events or box.behind or box.everyone):
                if not await self.receives(channel, member, link):
                    return  # look() closes its windows with the reason
                if self.outboxes.get(key) is not box:
                    return  # its access was removed meanwhile
                if box.events:
                    told, size = [], 0
                    while box.events and (not told or size + box.events[0][1] <= BATCH):
                        e, n = box.events.popleft()
                        box.size -= n
                        size += n
                        told.append(e)
                elif box.behind:
                    box.behind = False
                    # The newest update only: the editor sees the gap and pulls what it missed, and its own unsent
                    # edits are rebased on it (live_text push/since). The whole text only if the history lost it.
                    told = [{"t": "update", **file.text.updates[-1]}] if file.text.updates else [
                        {"t": "reset", "text": file.text.text, "version": file.text.version, "why": SLOW}]
                else:
                    box.everyone = False
                    told = [{"t": "people", "people": self.people(file, link)}]
                await self.deliver(channel, member, file.doc(link), told)
        finally:
            if self.outboxes.get(key) is box:
                self.outboxes.pop(key)

    def leave(self, file, window):
        file.open.pop(window.key, None)
        if not any((w.channel, w.member, w.link) == (window.channel, window.member, window.link) for w in file.open.values()):
            self.drop_outbox((file.id, window.channel, window.member, window.link))  # nobody there any more to send to
        self.crowd(file)

    def drop_outbox(self, key):
        box = self.outboxes.pop(key, None)
        if box and box.task and not box.task.done() and box.task is not asyncio.current_task():
            box.task.cancel()

    async def stop_tasks(self):
        """Every outbox and every closing of a deleted channel: cancelled and awaited, nothing is left pending."""
        for key in list(self.outboxes):
            self.drop_outbox(key)
        for timer in list(self.timers):
            timer.cancel()
        self.timers.clear()
        pending = [t for t in [*self.tasks, *self.draining] if not t.done() and t is not asyncio.current_task()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

    async def close(self, file, window, why, draft=None):
        """`draft`: typed text that could not be saved, for the window to keep."""
        self.leave(file, window)
        await self.tell(file, [window], [{"t": "closed", "why": why, "client": window.client, **({"draft": draft} if draft is not None else {})}], False)

    # --- Every second, while a file is open ---

    def run(self):
        if self.task is None or self.task.done():
            self.closing, self.task = False, asyncio.create_task(self.watch())

    async def watch(self):
        try:
            while self.files and not self.closing:
                await asyncio.sleep(.2)
                for file in list(self.by_path.values()):
                    if self.closing:
                        return
                    try:
                        await self.look(file)
                    except Exception as error:
                        log.warning("An open file was skipped once: %s", type(error).__name__)
            self.known.clear()
        except asyncio.CancelledError:  # the app is taken down: no outbox stays behind
            await asyncio.shield(self.stop_tasks())
            raise

    async def look(self, file):
        now = time.monotonic()
        for window in list(file.open.values()):
            if now - window.seen > QUIET:
                self.leave(file, window)
            elif self.me_in(window.channel) is None:
                self.channel_gone(window.channel)
            elif now - window.checked > AGAIN:
                try:
                    _, me, people = self.who(window.channel)
                    check(window.member in people, "You are no longer in this channel.", 403)
                    await self.allowed(file, window, None if window.member == me else window.member, again=True)
                except (ChangesError, HTTPException) as error:
                    window.checked, window.bad = now, window.bad or now
                    refused = getattr(error, "status", getattr(error, "status_code", 0)) in (403, 404)
                    if (refused or now - window.bad > TROUBLE) and window.key in file.open:
                        await self.close(file, window, str(getattr(error, "detail", error)))
        waits = file.first and (now - file.last > PAUSE or now - file.first > LONGEST or not file.open)
        if waits or now - file.looked > LOOK:
            file.looked = now
            if waits or file.bad or not await asyncio.to_thread(self.gate.untouched, file.stamp):
                await self.save(file)
        self.crowd(file)
        # An open of this file may be waiting between putting it here and adding its window (start: feedback is read in a
        # thread): forgotten now, that window and what is typed in it would belong to a file nobody looks at or saves.
        if not file.open and (not file.first or file.problem) and (file.where, file.path) not in self.admitted:
            self.forget(file)

    def forget(self, file):
        for doc in file.docs.values():
            self.files.pop(doc, None)
        if self.by_path.get((file.where, file.path)) is file:
            self.by_path.pop((file.where, file.path), None)

    async def stays(self, file):
        """A text belongs to one folder. Windows whose link was moved to another folder (Choose folder…) close; their typing
        goes on through a link that is still there, or back to them as a draft. Never into the new folder's file.
        False: no link of the old folder is left."""
        links = {w.link for w in file.open.values()} | {file.link}
        places = dict(zip(links, await asyncio.gather(*(asyncio.to_thread(self.where, link) for link in links))))
        if places[file.link] != file.where:
            file.link = next((link for link in links if places[link] == file.where), None) \
                or await asyncio.to_thread(self.sibling, file.where, file.link) or file.link
            places.setdefault(file.link, await asyncio.to_thread(self.where, file.link))
        left = places[file.link] == file.where
        draft = file.on_disk() if file.first and not left else None
        for window in [w for w in file.open.values() if places[w.link] != file.where]:
            self.leave(file, window)
            await self.tell(file, [window], [{"t": "closed", "why": MOVED, "client": window.client,
                                              **({"draft": draft} if draft is not None and window.write else {})}], False)
        if not left:
            file.first, file.writers = 0, {}
            for window in list(file.open.values()):
                self.leave(file, window)
            self.forget(file)
        return left

    async def save(self, file):
        """Takes over what another program wrote into the file, then writes what was typed."""
        async with file.lock:
            for _ in range(3):
                try:
                    if not await self.stays(file):
                        return
                    disk, stamp = await asyncio.to_thread(self.gate.live_text, file.link, file.path)
                    if stamp and str(stamp[0]) != os.path.join(file.where, file.path):
                        continue  # moved just now: looked at again
                    check(disk is not None, "The file is gone.", 404)
                    if disk != file.disk:
                        await self.still(file, self.gate.secret(disk))
                        ends = "\r\n" in disk
                        if update := file.text.merge(file.disk.replace("\r\n", "\n"), disk.replace("\r\n", "\n"), DISK, secrets.token_hex(8)):
                            file.shift([update])
                            self.add(file, [{"t": "update", **update}])
                        file.disk, file.windows_ends = disk, ends
                    file.stamp = stamp  # only now: what was not taken over is read again
                    new, version = file.on_disk(), file.text.version
                    if new == file.disk:
                        break
                    if not file.first:
                        return  # nobody typed: line ends of a file that mixes them stay as they are
                    writers = list(file.writers.values())
                    if await asyncio.to_thread(self.gate.live_save, file.link, file.path, file.disk, new, sorted({w.name for w in writers}), self.root(file)):
                        file.disk = new
                        for link in {w.link for w in writers}:  # each channel hears of its own people, with its own mark
                            self.edited(View(file, link), [w for w in writers if w.link == link])
                        break
                except ChangesError as error:
                    if str(error).startswith(MOVED_REFUSED):  # the folder changed between the look and the write
                        if await self.stays(file):
                            continue  # through a link that still points at the old folder
                        return
                    return await self.trouble(file, error)
            else:
                return  # another program keeps writing: next time
            file.problem, file.bad = "", 0
            file.first, file.writers = 0, {}
            for link, notes in list(file.notes.items()):
                if notes.moved:
                    notes.moved = False
                    await asyncio.to_thread(self.gate.feedback, link, file.path, lambda _, notes=notes: dict(notes.items))
            if file.saved != version:
                file.saved = version
                self.add(file, [{"t": "saved", "version": version}])

    async def trouble(self, file, error):
        """Not saved. The text stays in the windows, and everyone reads why."""
        if error.status in (403, 404, 409) and (error.status == 404 or not file.first):
            file.bad = file.bad or time.monotonic()
            if time.monotonic() - file.bad < (5 if error.status == 404 else TROUBLE) and file.open:
                return  # a program that replaces the file, or a busy disk
            for window in list(file.open.values()):
                await self.close(file, window, str(error))
            file.first = 0
        elif file.problem != str(error):
            file.problem = str(error)
            self.add(file, [{"t": "problem", "why": file.problem}])

    async def recheck(self):
        """Permissions changed: whoever may no longer read or write learns it now."""
        self.known.clear()
        for file in list(self.by_path.values()):
            for window in file.open.values():
                window.checked = 0
            await self.look(file)

    async def end(self):
        """WingsDesk closes: what was typed is saved first."""
        self.closing = True
        if self.task:
            await asyncio.wait({self.task}, timeout=10)  # a save that has begun is finished, never done twice
        for file in list(self.by_path.values()):
            if file.first:
                await self.save(file)
        await self.stop_tasks()

    @staticmethod
    def root(file):
        """The folder the text belongs to, for the Gate's check inside its write lock (None: a link without a folder list)."""
        return None if file.where.startswith("link:") else file.where

    def touched(self, token):
        return [f for f in self.by_path.values() if f.first and (f.link == token or any(w.link == token for w in f.open.values()))]

    async def save_link(self, token):
        """Saves what was typed in the open files of this link (from another thread: see before_folder_move)."""
        for file in self.touched(token):
            await self.save(file)

    def flush_now(self, token):
        """The same, synchronously, for a caller on the loop that can not wait (link() before it writes a new folder)."""
        for file in self.touched(token):
            if file.lock.locked():
                log.info("A save is under way while the folder moves: it finishes through the old folder or keeps a draft")
                continue
            new, version, writers = file.on_disk(), file.text.version, list(file.writers.values())
            try:
                disk, _ = self.gate.live_text(file.link, file.path)
                if disk != new:
                    if disk != file.disk or not self.gate.live_save(file.link, file.path, file.disk, new, sorted({w.name for w in writers}), self.root(file)):
                        continue  # another program wrote meanwhile: the windows keep the text as a draft
                    for link in {w.link for w in writers}:
                        self.edited(View(file, link), [w for w in writers if w.link == link])
            except Exception as error:
                log.warning("Typing was not saved before a folder move: %s", type(error).__name__)
                continue
            file.disk, file.stamp, file.problem, file.bad, file.first, file.writers = new, None, "", 0, 0, {}
            if file.saved != version:
                file.saved = version
                self.add(file, [{"t": "saved", "version": version}])

    async def folder_moved(self, token):
        """The link `token` points to another folder now: its files are saved (into the old folder) and its windows close."""
        for file in list(self.by_path.values()):
            if file.link == token or any(w.link == token for w in file.open.values()):
                await self.save(file)  # it looks where each link points first (stays)

    def sibling(self, where, but):
        """Another active link of this person to the same folder, also one with no window open: the text typed while the
        access still counted is saved through it. Untag never takes away a workspace's last channel, so there is one."""
        try:
            with closing(workspaces.database(self.gate.data)) as db:
                for token, folder in db.execute("SELECT token,folder FROM links WHERE folder=? AND token!=?", (where, but)):
                    if os.path.realpath(folder) == where and not workspaces.is_off(token, db=db):
                        return token
        except Exception as error:
            log.debug("No other link was looked up: %s", type(error).__name__)
        return None

    def stop_sending(self, token):
        """Not one more message through this link, from now on; its windows are closed by close_access."""
        self.removed.add(token)
        self.known = {k: v for k, v in self.known.items() if k[0] != token}
        for file in self.by_path.values():  # synchronously, before any await: an edit waiting for the file finds it ended
            for window in file.open.values():
                if window.link == token:
                    window.ended = True  # write stays: close_access still gives its typing back as a draft
        for key in [k for k in self.outboxes if k[3] == token]:
            self.outboxes.pop(key).events.clear()

    @staticmethod
    def draft(file, data):
        """The text with a refused push in it, for its window to keep; None when it was made on an older version."""
        try:
            if data.get("version") != file.text.version:
                return None
            raw = file.text.raw
            for u in data.get("updates") or ():
                raw = apply(raw, shaped(u.get("changes")), file.text.most)
            return raw.decode(WIDE)
        except Exception:
            return None

    def ids(self, token):
        """(the workspace's ID as the page knows it: row.id, its own group) of a link."""
        try:
            with closing(workspaces.database(self.gate.data)) as db:
                row = db.execute("SELECT workspace FROM links WHERE token=?", (token,)).fetchone()
                return (row[0] if row else None), workspaces.group_of(db, token)
        except Exception:  # an app without own groups
            return None, None

    async def removal(self, channel, token, why):
        """Before any window closes, past every outbox: the own pages, and each member's app with a window of this link.
        `workspace` is always the ID that page has for it (row.id), never the link."""
        key, own = await asyncio.to_thread(self.ids, token)
        with contextlib.suppress(Exception):
            await self.announce({"type": "workspace-access-removed", "channel": channel, "workspace": key, "own_id": own,
                                 "message": why, "link_id": token})
        for at, member, theirs in {(w.channel, w.member, w.workspace) for f in self.by_path.values() for w in f.open.values()
                                   if w.link == token and not w.mine}:
            try:
                await self.send(at, member, {"live": "removed", "workspace": theirs})
            except Exception as error:
                log.debug("A member's app was not told of a removed access: %s", type(error).__name__)

    async def close_access(self, channel, token):
        """The link `token` of #channel lost its access to the folder (untagged or removed). Its windows close and say so.
        What was typed is saved first; what cannot be saved goes back to the windows that typed it, as a draft. Windows of
        the same folder in other channels go on with the same text."""
        why = removed_text(channel)
        self.stop_sending(token)
        await self.removal(channel, token, why)
        for file in list(self.by_path.values()):
            gone = [w for w in file.open.values() if w.link == token]
            if not gone and token not in file.notes and file.link != token:
                continue
            others = [w.link for w in file.open.values() if w.link != token]
            for window in gone:  # no more typing through this link: what comes now finds no window
                self.leave(file, window)
            if file.link == token:  # an untagged link opens nothing any more: saved through one that is active
                file.link = others[0] if others else await asyncio.to_thread(self.sibling, file.where, token) or token
            if file.first:
                await self.save(file)
            draft = file.on_disk() if file.first else None
            notes = file.notes.pop(token, None)
            if notes and notes.moved:
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(self.gate.feedback, token, file.path, lambda _: dict(notes.items))
            for window in gone:
                await self.tell(file, [window], [{"t": "closed", "why": why, "client": window.client,
                                                  **({"draft": draft} if draft is not None and window.write else {})}], False)


class View:
    """A file as one link sees it: for the note in the channel that somebody worked on it."""

    def __init__(self, file, link):
        self.id, self.link, self.path = file.doc(link), link, file.path


def access_removed(channel, token):
    """For workspaces.access_removed_hooks, called right away by workspaces.on_access_removed. At once, before it returns:
    nothing more is sent through this link. Then, on the loop: typing is saved and the windows close with the reason.
    Returns something to await, if wanted."""
    for live in list(_lives):
        live.stop_sending(token)

    async def every():
        for live in list(_lives):
            if live.gate is not None and live.by_path:
                try:
                    await live.close_access(channel, token)
                except Exception as error:
                    log.warning("Open files were not closed for a removed access: %s", type(error).__name__)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # called from a thread: on the loop the files are open in
        if _loop and not _loop.is_closed():
            return asyncio.run_coroutine_threadsafe(every(), _loop)
        return None  # nothing was ever opened
    return loop.create_task(every())


def folder_moved(channel, token, old, new):
    """For workspaces.folder_moved_hooks: the open files of this link stay with the old folder. Saved there through another
    link, or kept as a draft; the windows of this link close at once. No timer looks for this."""
    async def every():
        for live in list(_lives):
            if live.gate is not None and live.by_path:
                try:
                    await live.folder_moved(token)
                except Exception as error:
                    log.warning("Open files were not closed for a moved folder: %s", type(error).__name__)
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # relink_own moves the folder in a thread
        if _loop and not _loop.is_closed():
            return asyncio.run_coroutine_threadsafe(every(), _loop)
        return None
    return loop.create_task(every())


def before_folder_move(channel, token, old):
    """For workspaces.before_folder_move_hooks: link() calls it before the new folder is written. Everything typed through
    this link and accepted is saved now, into the folder it was typed in (`old`), while the link still points there."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:  # relink_own moves the folder from a thread: the save runs on the loop, and this waits for it
        if _loop and not _loop.is_closed() and _loop.is_running():
            async def every():
                for live in list(_lives):
                    if live.gate is not None:
                        await live.save_link(token)
            try:
                asyncio.run_coroutine_threadsafe(every(), _loop).result(30)
            except Exception as error:
                log.warning("Typing was not saved before a folder move: %s", type(error).__name__)
        return
    for live in list(_lives):  # on the loop itself: at once, without waiting for anything
        if live.gate is not None:
            live.flush_now(token)


if access_removed not in workspaces.access_removed_hooks:
    workspaces.access_removed_hooks.append(access_removed)
if folder_moved not in workspaces.folder_moved_hooks:
    workspaces.folder_moved_hooks.append(folder_moved)
if before_folder_move not in workspaces.before_folder_move_hooks:
    workspaces.before_folder_move_hooks.append(before_folder_move)
