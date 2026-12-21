"""This computer's part of "who is working on what" (the host's part is sharing/teamwork.py).

Nothing is shared until the person has seen what others will see and said yes. From then on the card follows the
folder by itself: file names and line numbers, never code. It pauses when the branch or the folder changes, because
that was not what the person agreed to. Git is only read; nothing here commits, merges, pulls or pushes.
"""
import asyncio
import json
import logging
import time
from contextlib import closing

from fastapi import HTTPException

from wingsdesk.server import team_git, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.sharing.teamwork import clean

log = logging.getLogger(__name__)
STOPPED, MOST = "stopped", 100_000
EVERY, ALIVE = 20, 600   # Seconds between two looks at a folder; a card without news says this often that it is current


class Team:
    def __init__(self, config, execute, who, announce):
        """`execute(channel, method, path, data, expected=room)`: the verified way to the host; `who(channel)` -> (room,
        own member ID, {member ID: name}); `announce(event)`: to the open pages."""
        self.config, self.execute, self.who, self.announce = config, execute, who, announce
        self.folder = workspaces.directory(config)
        self.sent, self.locks, self.loop, self.soon = {}, {}, None, {}
        with closing(self.db()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS team_shared(channel TEXT, room TEXT, workspace TEXT, link TEXT, folder TEXT,
                task TEXT, team TEXT, branch TEXT, paused TEXT DEFAULT '', PRIMARY KEY(channel,workspace))""")

    def db(self):
        return workspaces.database(self.folder)

    def rows(self, channel=None, workspace=None):
        keys = ("channel", "room", "workspace", "link", "folder", "task", "team", "branch", "paused")
        with closing(self.db()) as db:
            return [dict(zip(keys, r)) for r in db.execute(f"""SELECT {','.join(keys)} FROM team_shared
                WHERE (?1 IS NULL OR channel=?1) AND (?2 IS NULL OR workspace=?2)""", (channel, workspace))]

    def set(self, channel, workspace, **values):
        with closing(self.db()) as db, db:
            db.execute(f"UPDATE team_shared SET {','.join(k + '=?' for k in values)} WHERE channel=? AND workspace=?",
                       (*values.values(), channel, workspace))

    async def linked(self, channel, workspace):
        """(this computer's link, its folder) of a workspace in this channel."""
        row = next((w for w in await workspaces.entries(channel) if w["id"] == workspace), None)
        if not row:
            raise HTTPException(404, "Unknown workspace")
        return row["link_id"], workspaces.root(self.config, row["link_id"])

    # --- What the person does ---

    async def preview(self, channel, workspace, team=""):
        room, _, _ = self.who(channel)
        _, root = await self.linked(channel, workspace)
        found = await asyncio.to_thread(team_git.summary, root, team, room)
        return dict(branch=found["branch"], team=found["team"], teams=found["teams"], more=found["more"],
                    files=[dict(path=f["path"], new=f["new"], lines=sum(max(1, hi - lo) for lo, hi in f["ranges"])) for f in found["files"]])

    async def share(self, channel, workspace, task, team=""):
        if not isinstance(task, str) or not task.strip() or len(task) > 160:
            raise HTTPException(422, "Say in a few words what you are working on")
        room, _, _ = self.who(channel)
        link, root = await self.linked(channel, workspace)
        found = await asyncio.to_thread(team_git.summary, root, team, room)
        with closing(self.db()) as db, db:
            db.execute("INSERT OR REPLACE INTO team_shared VALUES(?,?,?,?,?,?,?,?,'')",
                       (channel, room, workspace, link, str(root), " ".join(task.split()), team, found["branch"]))
        self.sent.pop((channel, workspace), None)
        try:
            await self.look(channel, workspace, strict=True)
        except (HTTPException, ChangesError, OSError):
            self.forget(channel, workspace)  # said as not shared, so it must not start by itself later
            raise
        self.start()

    async def pause(self, channel, workspace, on):
        row = self.one(channel, workspace)
        if on:
            self.set(channel, workspace, paused="You paused it.")
            await self.look(channel, workspace, strict=True)
        else:  # agreed to again, so with the branch and folder of now
            await self.share(channel, workspace, row["task"], row["team"])

    async def stop(self, channel, workspace):
        """Works without the host too: nothing more is sent from now on, and the card is taken back when it answers."""
        self.one(channel, workspace)
        self.set(channel, workspace, paused=STOPPED)
        await self.look(channel, workspace)
        self.start()

    def one(self, channel, workspace):
        rows = self.rows(channel, workspace)
        if not rows or rows[0]["paused"] == STOPPED:
            raise HTTPException(409, "You don't show your work in this workspace")
        return rows[0]

    def forget(self, channel, workspace):
        self.sent.pop((channel, workspace), None)
        with closing(self.db()) as db, db:
            db.execute("DELETE FROM team_shared WHERE channel=? AND workspace=?", (channel, workspace))

    async def quiet(self, channel, workspace, member):
        await self.execute(channel, "POST", "team/quiet", dict(workspace=workspace, member=member), expected=self.who(channel)[0])

    async def commits(self, channel, workspace):
        _, root = await self.linked(channel, workspace)
        return await asyncio.to_thread(team_git.commits, root)

    async def show_commit(self, channel, workspace, commit, note=""):
        """Everything but the note is read from Git here, so the card can't say something else than the commit."""
        room, _, _ = self.who(channel)
        _, root = await self.linked(channel, workspace)

        def read():
            row = next((c for c in team_git.commits(root) if c["id"] == commit), None)
            return row, team_git.summary(root, "", room)["branch"]
        row, branch = await asyncio.to_thread(read)
        if not row:
            raise HTTPException(409, "This commit is not among the newest of your branch")
        await self.execute(channel, "POST", "team/commit", dict(workspace=workspace, commit=commit, branch=branch, subject=row["subject"][:200] or "(no text)",
                           files=row["files"], pushed=row["pushed"], note=note), expected=room)

    async def attempt(self, channel, workspace, commit):
        """Would this commit go together with the own files? Nothing in the folder changes."""
        _, root = await self.linked(channel, workspace)
        found = await asyncio.to_thread(team_git.try_merge, root, commit)
        if found["state"] == "missing":
            await asyncio.to_thread(team_git.fetch, root)
            found = await asyncio.to_thread(team_git.try_merge, root, commit)
        return found

    # --- The card follows the folder ---

    def lock(self, channel, workspace):
        return self.locks.setdefault((channel, workspace), asyncio.Lock())

    async def look(self, channel, workspace, strict=False):
        """Sends this workspace's card when something in it is new. -> seconds it took."""
        async with self.lock(channel, workspace):
            began = time.monotonic()
            rows = self.rows(channel, workspace)
            if not rows:
                return 0
            try:
                await self.send(rows[0])
            except (HTTPException, ChangesError, OSError) as error:
                if strict:
                    raise
                if getattr(error, "status_code", 0) == 404:  # the channel or workspace is gone
                    self.forget(channel, workspace)
                log.debug("Work not shown: %s", type(error).__name__)
            return time.monotonic() - began

    async def send(self, row):
        channel, workspace = row["channel"], row["workspace"]
        room, me, _ = self.who(channel)
        if room != row["room"]:
            raise HTTPException(404, "Another channel")
        if row["paused"] == STOPPED:
            await self.execute(channel, "POST", "team", dict(workspace=workspace, work=None), expected=room)
            return self.forget(channel, workspace)
        work = dict(task=row["task"], branch=row["branch"], base="", files=[], more=0, paused=True, clashes={})
        if not row["paused"]:
            try:
                root = workspaces.root(self.config, row["link"])
                found = await asyncio.to_thread(team_git.summary, root, row["team"], room) if str(root) == row["folder"] else None
            except (ChangesError, OSError):
                found = None
            why = ("The folder of this workspace changed." if not found else
                   f"You switched to branch {found['branch'] or 'without a name'}." if found["branch"] != row["branch"] else "")
            if why:
                self.set(channel, workspace, paused=why)
                await self.announce({"type": "team_work", "channel": channel})
            else:
                board = await self.execute(channel, "GET", "team", {}, expected=room)
                others = {}
                for card in board["work"]:
                    if card["workspace"] == workspace and card["member"] != me and not card["paused"]:
                        try:
                            others[card["member"]] = clean(card)
                        except HTTPException:
                            log.debug("A member's card is not well formed")

                def meet():
                    met = {}
                    for member, card in others.items():
                        for c in team_git.clashes(root, found, card, room) or []:
                            if len(files := met.setdefault(member, {})) < 100:
                                files.setdefault(c["path"], c)
                    return {m: list(files.values()) for m, files in met.items()}
                clashes = await asyncio.to_thread(meet)
                while len(json.dumps(found["files"])) > MOST:  # a huge change: the rest is only counted
                    half = len(found["files"]) // 2
                    found["more"] += len(found["files"]) - half
                    del found["files"][half:]
                work.update(base=found["base"], files=found["files"], more=found["more"], paused=False, clashes=clashes)
        raw, last = json.dumps(work, sort_keys=True), self.sent.get((channel, workspace))
        if last and last[0] == raw and time.monotonic() - last[1] < ALIVE:
            return
        await self.execute(channel, "POST", "team", dict(workspace=workspace, work=work), expected=room)
        self.sent[channel, workspace] = raw, time.monotonic()

    def retire(self):
        """Showing one's work by hand is gone: the open files show who works where. What was still shown is taken back."""
        for row in self.rows():
            self.set(row["channel"], row["workspace"], paused=STOPPED)

    def start(self):
        if (not self.loop or self.loop.done()) and self.rows():
            self.loop = asyncio.create_task(self.follow())

    async def follow(self):
        """Runs only while something is shared, and rests longer where Git needs longer."""
        while rows := self.rows():
            took = 0
            for row in rows:
                try:
                    took += await self.look(row["channel"], row["workspace"])
                except Exception:
                    log.exception("Could not look at a shared folder")
            await asyncio.sleep(max(EVERY, took * 30))

    def came(self, channel):
        """Someone's card changed: compare again, once for several changes."""
        if channel in self.soon and not self.soon[channel].done():
            return

        async def later():
            await asyncio.sleep(1)
            await self.announce({"type": "team_work", "channel": channel})
            del self.soon[channel]
            for row in self.rows(channel):
                await self.look(channel, row["workspace"])
        self.soon[channel] = asyncio.create_task(later())

    async def view(self, channel):
        room, me, people = self.who(channel)
        board = await self.execute(channel, "GET", "team", {}, expected=room)
        mine = [dict(workspace=r["workspace"], task=r["task"], team=r["team"], paused=r["paused"]) for r in self.rows(channel) if r["room"] == room]
        return dict(me=me, people=people, mine=mine, now=time.time(), **{k: board[k] for k in ("work", "met", "commits")})
