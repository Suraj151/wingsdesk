"""Editing one file together, live.

The app of the folder's owner holds the one valid text (live_text.py) and saves it. The other members' apps send changes to
it and get everything back in order, over quick messages (sharing/quick.py). A page talks only to its own app, which does
the same for a file of this computer and for one of another member. The member ID is always the verified one of the sender.
"""
import asyncio
import contextlib
import hashlib
import json
import logging
import secrets
import time

from fastapi import HTTPException

from .changes import ChangesError
from .live_text import ID, WIDE, LiveText, check, moved, units
from .workspace_files import MAX
from wingsdesk.sharing import tags

log = logging.getLogger(__name__)
WAIT = 10                        # seconds for another member's app to answer
FLUSH, PAUSE, LONGEST = .04, .8, 3  # send what is new; save after a pause in the typing, or at the latest then
LOOK, AGAIN = 1, 2               # how often the file on the disk and the permissions are looked at
FULL, TROUBLE = 10, 15           # how often it is asked whether the file itself may be shared; trouble that passes closes nothing
QUIET = 45                       # a window that says nothing for so long is gone
FILES, WINDOWS, ITEMS, WORDS = 200, 60, 500, 2000
DISK = "disk0000"
OPS = ("open", "push", "pull", "cursor", "leave", "feedback", "versions", "version", "files", "search", "talk", "say", "askedtalk", "askedsay")
WHOLE = ("open", "files", "search", "talk", "say", "askedtalk", "askedsay")  # about a copy, not about an open file


def mark(link, path):
    """Stands for a file where its name must not be told."""
    return hashlib.sha256(f"{link}\0{path}".encode()).hexdigest()[:24]


class Window:
    def __init__(self, channel, room, member, name, client):
        self.channel, self.room, self.member, self.name, self.client = channel, room, member, name, client
        self.seen = self.checked = time.monotonic()
        self.write, self.place, self.typed, self.workspace = False, None, 0, None
        self.full, self.bad = self.seen, 0


class File:
    def __init__(self, link, path, text):
        self.id, self.link, self.path = secrets.token_hex(12), link, path
        self.windows_ends = "\r\n" in text
        self.text = LiveText(text.replace("\r\n", "\n"), MAX)
        self.disk, self.saved = text, 0  # what the file has, and the version that is
        self.stamp = None  # (where it is, its identity) when it was last read
        self.open, self.writers, self.events = {}, {}, []
        self.lock, self.first, self.last, self.problem, self.bad = asyncio.Lock(), 0, 0, "", 0
        self.looked = time.monotonic()
        self.crowd = ""
        self.items, self.moved = {}, False  # the feedback, with places that move along with the text

    def place(self, items):
        """Feedback as it was kept. The file may have been changed while nobody had it open: its words are looked for again."""
        text = self.text.raw
        self.items = {i["id"]: i for i in items}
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
            for item in self.items.values():
                if item["from"] is None:
                    continue
                a, b = moved(u["changes"], [(item["from"], 1), (item["to"], -1)])
                if (a, b) != (item["from"], item["to"]):
                    item.update({"from": min(a, max(a, b)), "to": max(a, b)})
                    self.moved = True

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
        self.known = {}  # (link, member) -> (when, rights): read once for all files of a person
        self.task, self.closing = None, False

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
            return await self.do(channel, me, op, body)
        got = await self.call(channel, owner, op, body)
        if op == "open":
            good = all(isinstance(got.get(k), t) for k, t in (("doc", str), ("version", int), ("text", str), ("people", list), ("feedback", list)))
            check(good and ID.fullmatch(got["doc"]), "The other app gave an answer that can’t be read.", 502)
            while len(self.away) >= 500:
                self.away.pop(next(iter(self.away)))
            self.away[got["doc"]] = channel, owner
        elif op in WHOLE:
            check(isinstance(got, dict) and (op == "files" and (got.get("same") is True or isinstance(got.get("folders"), list) and all(isinstance(f, dict) and isinstance(f.get("folder"), str) for f in got["folders"]))
                                             or isinstance(got.get("files"), list) and all(isinstance(f, dict) and isinstance(f.get("path"), str) for f in got["files"])),
                  "The other app gave an answer that can’t be read.", 502)
        return got

    async def call(self, channel, owner, op, body):
        ref, future = secrets.token_hex(12), asyncio.get_running_loop().create_future()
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
            raise ChangesError(reply["status"] if reply.get("status") in (403, 404, 409, 413, 422, 429) else 409, reply["error"][:1000])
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
                await self.announce({"type": "live_file", "doc": body["doc"], "events": body["events"]})
        elif kind in OPS and isinstance(data, dict):
            reply = {"live": "reply", "ref": body.get("ref")}
            try:
                reply["data"] = await self.do(channel, sender, kind, data)
            except Exception as error:  # the gate's sentences are meant for people; anything else stays here
                status = getattr(error, "status", None)
                reply.update(error=str(error) if status else "The other app could not do this.", status=status or 409)
                if status == 403 and self.lost and data.get("workspace"):
                    try:
                        if said := await self.lost(channel, await self.linked(channel, data["workspace"]), sender):
                            reply.update(none=True, error=said)
                    except Exception as error:  # then the first sentence stays
                        log.debug("Access was not looked up: %s", type(error).__name__)
                if not status:
                    log.warning("Editing together failed: %s", type(error).__name__)
            await self.send(channel, sender, reply)

    # --- The owner's side ---

    async def do(self, channel, member, op, data):
        room, me, people = self.who(channel)
        check(member in people, "Unknown member", 403)
        own = None if member == me else member
        if op == "open":
            return await self.start(channel, room, member, people[member], own, data)
        if op in WHOLE:
            link = await self.linked(channel, data.get("workspace"))
            if op == "search":
                return await asyncio.to_thread(self.gate.search, link, own, data.get("words"), data.get("case") is True,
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
                return await (self.talk(link, own, limit, data) if op == "talk" else self.say(channel, room, link, own, limit, people[member], member, data))
            if data.get("mark"):  # which file a grey line is about: one with a discussion, earlier texts, or open now
                about = [p for p in await asyncio.to_thread(self.gate.known_paths, link) | {p for at, p in self.by_path if at == link}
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
                return await asyncio.to_thread(self.gate.find, link, own, data["find"])
            rights = await asyncio.to_thread(self.gate.may, link, own)
            may = await asyncio.to_thread(lambda: [people[m] for m in people if m == me or self.gate.may(link, m)["read"]])
            open_now = [p for (at, p), f in self.by_path.items() if at == link and f.open]
            inside = await asyncio.to_thread(self.gate.shared, link, own, open_now) if open_now else set()
            about = {"members": may, "rights": {k: rights[k] for k in ("read", "create", "modify", "delete", "review")},
                     "people": {f.path: self.people(f) for (at, path), f in self.by_path.items() if at == link and path in inside and f.open}}
            if isinstance(data.get("folders"), list):  # one folder at a time: what the tree has open
                folders = await asyncio.to_thread(self.gate.folders, link, own, data["folders"][:200])
                size, kept = 0, []
                for f in folders:  # one answer has to fit into one message
                    size += sum(len(r["path"]) + 40 for r in f.get("rows", ()))
                    kept.append(f if size <= 2 * self.gate.PAGE_BYTES or not kept else {"folder": f["folder"], "later": True})
                changed = await asyncio.to_thread(self.gate.changed, link, own, data.get("changes") or "", repo=data.get("repo") or "",
                                                  force=own is None and data.get("force") is True)
                return {"folders": kept, "changed": changed, **about}
            # An app from before folders were asked one by one: the names of the files, as many as Go to file finds.
            names = await asyncio.to_thread(self.gate.names, link, own)
            tag = hashlib.sha256(json.dumps(names).encode()).hexdigest()
            return {**({"same": True} if data.get("known") == tag else {"files": names["files"], "tag": tag}), **about}
        file = self.files.get(data.get("doc"))
        window = file and file.open.get((room, member, data.get("client")))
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
        at, rights = self.known.get((file.link, own), (0, None)) if again and not full else (0, None)
        if not rights or time.monotonic() - at > LOOK:
            at = time.monotonic()
            if full:  # an exception taken back, or the file is ignored by Git now
                rights, shared = await asyncio.to_thread(self.gate.live_still, file.link, own, file.path)
            else:
                rights = await asyncio.to_thread(self.gate.may, file.link, own)
            self.known[file.link, own] = at, rights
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
            own = None if window.member == self.who(window.channel)[1] else window.member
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
        async with self.turn((link, path)):
            text, rights = await asyncio.to_thread(self.gate.live_open, link, own, path)
            file = self.by_path.get((link, path))
            if not file:
                check(len(self.files) < FILES, "Too many files are open.", 429)
                file = File(link, path, text)
                file.place(await asyncio.to_thread(self.gate.feedback, link, path))
                self.files[file.id] = self.by_path[link, path] = file
        check(len(file.open) < WINDOWS, "Too many windows have this file open.", 429)
        window = Window(channel, room, member, name, client)
        window.workspace = data.get("workspace")
        window.write, window.secrets = self.may_write(file, rights), not own or path in rights["exceptions"]
        file.open[room, member, client] = window
        self.run()
        self.crowd(file)
        return {"doc": file.id, "version": file.text.version, "text": file.text.text, "write": window.write,
                "people": self.people(file), "feedback": list(file.items.values()), "me": member, "own": own is None, "problem": file.problem, "saved": file.saved, "mark": mark(link, path)}

    async def push(self, file, window, rights, data):
        check(window.write, "You may only read this file.", 403)
        async with file.lock:
            new = file.text.push(window.client, data.get("version"), data.get("updates"))
            if new is None:
                return {"stale": True}
            now = window.typed = time.monotonic()
            file.first, file.last, file.problem = file.first or now, now, ""
            file.writers[window.member] = window
            file.shift(new)
            self.add(file, [{"t": "update", **u} for u in new])
        self.crowd(file)
        return {"ok": True}

    async def pull(self, file, window, rights, data):
        updates = file.text.since(data.get("since"))
        if updates is None:
            return {"reset": {"text": file.text.text, "version": file.text.version}}
        return {"updates": updates, "version": file.text.version, "people": self.people(file),
                "feedback": list(file.items.values()), "write": window.write, "saved": file.saved, "problem": file.problem}

    async def cursor(self, file, window, rights, data):
        place = [data.get(k) for k in ("anchor", "head", "version")]
        check(all(type(p) is int and 0 <= p < 2**31 for p in place))
        if window.place != place:
            window.place = place
            self.crowd(file)
        return {"ok": True}

    async def versions(self, file, window, rights, data):
        return {"versions": await asyncio.to_thread(self.gate.versions, file.link, file.path)}

    async def version(self, file, window, rights, data):
        text = await asyncio.to_thread(self.gate.version_text, file.link, file.path, data.get("id"), window.secrets)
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

    async def said(self, file, name, member, data, own=False):
        async with file.lock:
            new = self.speak(file.items, name, member, data, file.text, own)
            await asyncio.to_thread(self.gate.feedback, file.link, file.path, lambda _: new)
            file.items.update(new)
            self.add(file, [{"t": "feedback", "items": list(file.items.values()), "version": file.text.version}])
        return next(iter(new))

    async def feedback(self, file, window, rights, data):
        if data.get("do") == "add" and data.get("from") is not None and data.get("version") != file.text.version:
            return {"stale": True}  # the text changed meanwhile: the editor has it in a moment, and sends the right place
        key = await self.said(file, window.name, window.member, data, window.member == self.who(window.channel)[1])
        if data["do"] != "react":
            self.talked(window.channel, window.room, window.workspace, mark(file.link, file.path), window.member, data["do"])
        return {"ok": True, "id": key}

    async def remark(self, link, path, name, member, words):
        """The reason of a declined suggestion, kept with the file."""
        data = dict(do="add", text=words)
        if file := self.by_path.get((link, path)):
            await self.said(file, name, member, data)
        else:
            await asyncio.to_thread(self.gate.feedback, link, path, lambda items: self.speak(items, name, member, data))

    async def talk(self, link, own, limit, data):
        """What is still open in the discussions of the files this person may read, for an agent that was asked there."""
        kept = await asyncio.to_thread(self.gate.discussions, link)
        kept.update({path: list(f.items.values()) for (at, path), f in self.by_path.items() if at == link})
        paths = await asyncio.to_thread(self.gate.shared, link, own, list(kept), limit) if kept else set()
        return {"files": [{"path": path, "items": [dict(i, line=self.line(link, path, i)) for i in items if not i["done"]]}
                          for path, items in sorted(kept.items())
                          if path in paths and data.get("mark") in (None, mark(link, path)) and any(not i["done"] for i in items)]}

    def line(self, link, path, item):
        file = self.by_path.get((link, path))
        return file.text.raw[:2 * item["from"]].decode(WIDE, "ignore").count("\n") + 1 if file and item["from"] is not None else None

    async def say(self, channel, room, link, own, limit, name, member, data):
        """A message in a discussion without a window of the file: from an agent."""
        path = data.get("path")
        check(data.get("do") == "reply" and isinstance(path, str), "No such discussion.", 404)
        check(path in await asyncio.to_thread(self.gate.shared, link, own, [path], limit, True), "No such discussion.", 404)
        if file := self.by_path.get((link, path)):
            await self.said(file, name, member, data)
        else:
            await asyncio.to_thread(self.gate.feedback, link, path, lambda items: self.speak(items, name, member, data))
        self.talked(channel, room, data.get("workspace"), mark(link, path), member, data["do"])
        return {"files": [{"path": path}]}

    # --- Telling the windows ---

    def people(self, file):
        now = time.monotonic()
        return [dict(client=w.client, member=w.member, name=w.name, writing=now - w.typed < 3 if w.typed else False,
                     **dict(zip(("anchor", "head", "version"), w.place or (None, None, None)))) for w in file.open.values()]

    def crowd(self, file):
        people = self.people(file)
        if people != file.crowd:
            file.crowd = people
            file.events = [e for e in file.events if e["t"] != "people"]
            self.add(file, [{"t": "people", "people": people}])

    def add(self, file, events):
        file.events += events
        if len(file.events) == len(events):
            asyncio.get_running_loop().call_later(FLUSH, lambda: asyncio.ensure_future(self.flush(file)))

    async def flush(self, file):
        events, file.events = file.events, []
        if events:
            await self.tell(file, list(file.open.values()), events)

    async def tell(self, file, windows, events):
        """Each app once, also if it has the file open in several windows."""
        async def one(channel, member):
            try:
                if member == self.who(channel)[1]:
                    await self.announce({"type": "live_file", "doc": file.id, "events": events})
                else:
                    await self.send(channel, member, {"live": "events", "doc": file.id, "events": events})
            except Exception as error:  # away for a moment: it sees the gap and asks for what it missed
                log.debug("A window was not told: %s", type(error).__name__)
        await asyncio.gather(*(one(*to) for to in {(w.channel, w.member) for w in windows}))

    def leave(self, file, window):
        file.open.pop((window.room, window.member, window.client), None)
        self.crowd(file)

    async def close(self, file, window, why):
        self.leave(file, window)
        await self.tell(file, [window], [{"t": "closed", "why": why, "client": window.client}])

    # --- Every second, while a file is open ---

    def run(self):
        if self.task is None or self.task.done():
            self.closing, self.task = False, asyncio.create_task(self.watch())

    async def watch(self):
        while self.files and not self.closing:
            await asyncio.sleep(.2)
            for file in list(self.files.values()):
                if self.closing:
                    return
                try:
                    await self.look(file)
                except Exception as error:
                    log.warning("An open file was skipped once: %s", type(error).__name__)
        self.known.clear()

    async def look(self, file):
        now = time.monotonic()
        for window in list(file.open.values()):
            if now - window.seen > QUIET:
                self.leave(file, window)
            elif now - window.checked > AGAIN:
                try:
                    _, me, people = self.who(window.channel)
                    check(window.member in people, "You are no longer in this channel.", 403)
                    await self.allowed(file, window, None if window.member == me else window.member, again=True)
                except (ChangesError, HTTPException) as error:
                    window.checked, window.bad = now, window.bad or now
                    refused = getattr(error, "status", getattr(error, "status_code", 0)) in (403, 404)
                    if (refused or now - window.bad > TROUBLE) and (window.room, window.member, window.client) in file.open:
                        await self.close(file, window, str(getattr(error, "detail", error)))
        waits = file.first and (now - file.last > PAUSE or now - file.first > LONGEST or not file.open)
        if waits or now - file.looked > LOOK:
            file.looked = now
            if waits or file.bad or not await asyncio.to_thread(self.gate.untouched, file.stamp):
                await self.save(file)
        self.crowd(file)
        if not file.open and (not file.first or file.problem):
            self.files.pop(file.id, None)
            self.by_path.pop((file.link, file.path), None)

    async def save(self, file):
        """Takes over what another program wrote into the file, then writes what was typed."""
        async with file.lock:
            for _ in range(3):
                try:
                    disk, stamp = await asyncio.to_thread(self.gate.live_text, file.link, file.path)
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
                    if await asyncio.to_thread(self.gate.live_save, file.link, file.path, file.disk, new, sorted({w.name for w in writers})):
                        file.disk = new
                        self.edited(file, writers)
                        break
                except ChangesError as error:
                    return await self.trouble(file, error)
            else:
                return  # another program keeps writing: next time
            file.problem, file.bad = "", 0
            file.first, file.writers = 0, {}
            if file.moved:
                file.moved = False
                await asyncio.to_thread(self.gate.feedback, file.link, file.path, lambda _: dict(file.items))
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
        for file in list(self.files.values()):
            for window in file.open.values():
                window.checked = 0
            await self.look(file)

    async def end(self):
        """WingsDesk closes: what was typed is saved first."""
        self.closing = True
        if self.task:
            await asyncio.wait({self.task}, timeout=10)  # a save that has begun is finished, never done twice
        for file in list(self.files.values()):
            if file.first:
                await self.save(file)
