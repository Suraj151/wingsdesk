"""Every role and every action of a team channel, once: what the owner's app and the host really allow, at their own door and
not in the page. One table for the files (roles by their access level) and one for what belongs to the channel.

WD_WALK=1 prints the tables."""
import asyncio
import os
import secrets
import subprocess
import time
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from tests import test_system_attack_grant as grant, test_workspace_access as base
from wingsdesk.server import system_access, workspace_access, workspace_status
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_live import Live
from wingsdesk.sharing.guest import Refused, SharedError

NO, ASKS, YES = "no", "owner is asked", "yes"
RIGHTS = {
    "read": dict(read=True, create=False, modify=False, delete=False, review="before"),
    "suggest": dict(read=True, create=True, modify=True, delete=False, review="before"),
    "edit": dict(read=True, create=True, modify=True, delete=False, review="end"),
    "full": dict(read=True, create=True, modify=True, delete=True, review="full"),
}
LEVELS = ("none", "read", "suggest", "edit", "full", "system", "system ended", "system, their agent", "system, then edit", "another holds it", "removed")
EDIT = LEVELS.index("edit")
LOOK = [NO, YES, YES, YES, YES, YES, NO, NO]
FILES = {  # one answer for each of the first eight LEVELS; "system, then edit" is as "edit", and the last two may nothing
    "list files": LOOK, "read a file": LOOK, "find a file": LOOK, "search in files": LOOK, "changed files": LOOK, "what changed in a file": LOOK,
    "versions of a file": LOOK, "open a file": LOOK, "start a discussion": LOOK,
    "create a file": [NO, NO, ASKS, YES, YES, YES, NO, NO],
    "change a file": [NO, NO, ASKS, YES, YES, YES, NO, NO],
    "delete a file": [NO, NO, ASKS, ASKS, YES, YES, NO, NO],
    "type in an open file": [NO, NO, NO, YES, YES, YES, NO, NO],
    "compare for a copy": [NO, NO, NO, NO, YES, YES, NO, NO],
    "stage": [NO, NO, NO, YES, YES, YES, NO, NO],
    "commit": [NO, NO, NO, NO, NO, YES, NO, NO],
    "close another person's discussion": [NO, NO, NO, NO, NO, YES, NO, NO],
    "read a hidden file (.env)": [NO] * 8,
    "read outside the folder": [NO] * 8,
}


def show(title, heads, rows):
    if os.environ.get("WD_WALK"):
        print("\n" + title + "\n| action | " + " | ".join(heads) + " |\n" + "|---" * (len(heads) + 1) + "|")
        for name, row in rows.items():
            print(f"| {name} | " + " | ".join(row) + " |")


class Files(unittest.TestCase):
    app, run_, settle = base.AccessTest.app, base.AccessTest.run_, base.AccessTest.settle
    maxDiff = None

    def setUp(self):
        self.enterContext(patch.dict(system_access._ends, clear=True))
        self.enterContext(patch.object(workspace_status, "WAIT", 20))  # Git answers at once here, however busy the computer is
        self.enterContext(patch.dict(os.environ, {"GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "maya", "GIT_AUTHOR_EMAIL": "m@example.org",
                                                  "GIT_COMMITTER_NAME": "maya", "GIT_COMMITTER_EMAIL": "m@example.org"}))
        base.AccessTest.setUp(self)
        for name in ("a.txt", "b.txt", "c.txt"):
            (self.shop / name).write_text("one\n")
        (self.shop / ".env").write_text("KEY=1\n")
        (self.shop.parent / "private.txt").write_text("private\n")
        for words in (["init", "-q"], ["add", "a.txt", "b.txt", "c.txt"], ["commit", "-qm", "first"]):
            subprocess.run(["git", *words], cwd=self.shop, check=True, capture_output=True)
        (self.shop / "b.txt").write_text("two\n")

    async def at(self, maya, level):
        """Ben has exactly this level now."""
        await maya.system_end("launch", "b", "given")
        await maya.answer("launch", self.id, "b", dict(RIGHTS[level], exceptions=[]) if level in RIGHTS else None, level == "full")
        if level.startswith("system") or level == "another holds it":
            await maya.system_give("launch", self.id, "b", {"minutes": 5})
        if level == "system, then edit":  # the owner chooses a lower level while it runs
            await maya.answer("launch", self.id, "b", dict(RIGHTS["edit"], exceptions=[]), False)
        if level == "removed":  # the letters that are still on their way come from nobody
            self.enterContext(patch.dict(base.PEOPLE))
            self.enterContext(patch.object(workspace_access, "WAIT", 2))  # the owner's app stays silent: no need to wait longer
            del base.PEOPLE["b"]
        if level == "system ended":
            await maya.system_end("launch", "b")
        await self.settle()

    async def say(self, work):
        try:
            done = await work()
        except (HTTPException, ChangesError, AssertionError):
            return NO
        status = done.get("status") if isinstance(done, dict) else None
        return {"pending": ASKS, "sent": NO}.get(status, YES)  # sent: the owner's app gave no answer at all

    async def write(self, work, path):
        """The answer, and what the disk says: a file changes exactly when the answer is yes."""
        look = lambda: (self.shop / path).read_bytes() if (self.shop / path).exists() else None  # noqa: E731
        before = look()
        answer = await self.say(work)
        self.assertEqual(look() != before, answer == YES, (path, answer))
        return answer

    def test_every_level_and_every_action(self):
        async def work(maya, ben, carol):
            async def nothing(*a, **k):
                return None

            async def linked(channel, workspace):
                return self.link
            live = Live(maya.gate, maya.who, linked, nothing, nothing)
            found, n = {name: [] for name in FILES}, 0
            opened = lambda member, client: live.do("launch", member, "open", dict(workspace=self.id, path="a.txt", client=client))
            hers = await opened("owner", "ownerown")
            for level in LEVELS:
                await self.at(maya, level)
                live.known.clear()
                who, app = ("c", carol) if level == "another holds it" else ("b", ben)
                n += 1
                args = ("launch", self.id, "owner")
                version = lambda path: maya.gate.read(self.link, None, path)["version"]
                change = lambda path, op, text="": app.change(*args, [dict(path=path, op=op, version="" if op == "create" else version(path), text=text)], "why")
                note = (await live.do("launch", "owner", "feedback", dict(doc=hers["doc"], client="ownerown", do="add", text="look")))["id"]
                (self.shop / f"gone{n}.txt").write_text("x\n")
                client = f"client{n:02}"

                async def window():
                    return await opened(who, client)

                async def in_file(op, **data):
                    got = await window()
                    return await live.do("launch", who, op, dict(doc=got["doc"], client=client, **data))

                async def types():
                    got = await window()
                    return await live.do("launch", who, "push", dict(doc=got["doc"], client=client, version=got["version"], updates=[
                        dict(id=secrets.token_hex(4), changes=[[0, "x"], len(got["text"])])]))

                def state(**more):
                    try:
                        return maya.gate.changed(self.link, who, **more)["tag"]
                    except ChangesError:  # who may not look gets the owner's, so that the action itself has to refuse
                        return maya.gate.changed(self.link, None, **more)["tag"]

                async def index(action, message=""):
                    (self.shop / "b.txt").write_text(f"{level} {action}\n")
                    maya.gate.marks.forget(self.shop)
                    tag = state(force=True)
                    if action == "commit":
                        subprocess.run(["git", "add", "b.txt"], cwd=self.shop, check=True)
                        maya.gate.marks.forget(self.shop)
                        tag = state(force=True, verify=True)
                    else:
                        subprocess.run(["git", "reset", "-q"], cwd=self.shop, check=True)
                        maya.gate.marks.forget(self.shop)
                        tag = state(force=True, verify=True)
                    return await live.do("launch", who, "index", dict(workspace=self.id, action=action, paths=["b.txt"], repo="", state=tag, message=message))
                from wingsdesk.server.workspace_transfer import snapshot
                todo = {
                    "list files": lambda: app.files(*args), "read a file": lambda: app.read(*args, "a.txt"), "find a file": lambda: app.find(*args, "a"),
                    "search in files": lambda: app.search(*args, "one"), "changed files": lambda: app.changes(*args),
                    "what changed in a file": lambda: app.read(*args, "b.txt", "changes"), "versions of a file": lambda: app.versions(*args, "a.txt"),
                    "open a file": window, "start a discussion": lambda: in_file("feedback", do="add", text="hello"),
                    "create a file": lambda: change(f"new{n}.txt", "create", "x\n"), "change a file": lambda: change("c.txt", "modify", f"{level}\n"),
                    "delete a file": lambda: change(f"gone{n}.txt", "delete"), "type in an open file": types,
                    "compare for a copy": lambda: asyncio.to_thread(snapshot, maya.gate, self.link, who, "a.txt"),
                    "stage": lambda: index("stage"), "commit": lambda: index("commit", "by ben"),
                    "close another person's discussion": lambda: in_file("feedback", do="done", id=note),
                    "read a hidden file (.env)": lambda: app.read(*args, ".env"), "read outside the folder": lambda: app.read(*args, "../private.txt"),
                }
                self.assertEqual(list(todo), list(FILES))
                token = system_access.AGENT.set(level.endswith("agent"))
                try:
                    for name, act in todo.items():
                        path = {"create a file": f"new{n}.txt", "change a file": "c.txt", "delete a file": f"gone{n}.txt"}.get(name)
                        found[name].append(await (self.write(act, path) if path else self.say(act)))
                finally:
                    system_access.AGENT.reset(token)
            await live.stop() if hasattr(live, "stop") else None
            return found
        found = self.run_(work)
        show("Files of a teammate's copy, at the owner's app", LEVELS, found)
        self.assertEqual(found, {name: row + [row[EDIT], NO, NO] for name, row in FILES.items()})

    def test_what_only_full_system_access_opens_closes_with_it(self):
        """Commit and closing another's discussion, each from a window that was ready while the access lasted."""
        async def work(maya, ben, carol):
            async def nothing(*a, **k):
                return None

            async def linked(channel, workspace):
                return self.link
            live = Live(maya.gate, maya.who, linked, nothing, nothing)
            head = lambda: subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.shop, check=True, capture_output=True).stdout
            hers = await live.do("launch", "owner", "open", dict(workspace=self.id, path="a.txt", client="ownerown"))
            note = (await live.do("launch", "owner", "feedback", dict(doc=hers["doc"], client="ownerown", do="add", text="look")))["id"]

            def ready():
                (self.shop / "b.txt").write_text(secrets.token_hex(4))
                subprocess.run(["git", "add", "b.txt"], cwd=self.shop, check=True)
                maya.gate.marks.forget(self.shop)
                return maya.gate.changed(self.link, "b", force=True, verify=True)["tag"]

            async def tries(member, doc, client, tag):
                seen = head()
                done = [await self.say(lambda: live.do("launch", member, "feedback", dict(doc=doc, client=client, do=do, id=note))) for do in ("done", "open")]
                done.append(await self.say(lambda: live.do("launch", member, "index", dict(
                    workspace=self.id, action="commit", paths=["b.txt"], repo="", state=tag, message="by " + member))))
                self.assertEqual(head() != seen, done[-1] == YES)
                return done

            async def system():
                await maya.answer("launch", self.id, "b", dict(RIGHTS["full"], exceptions=[]), True)
                await maya.answer("launch", self.id, "c", dict(RIGHTS["full"], exceptions=[]), True)
                await maya.system_give("launch", self.id, "b", {"minutes": 5})
                await self.settle()
                live.known.clear()
            await system()
            mine = await live.do("launch", "b", "open", dict(workspace=self.id, path="a.txt", client="windowofb"))
            other = await live.do("launch", "c", "open", dict(workspace=self.id, path="a.txt", client="windowofc"))
            b, c = ("b", mine["doc"], "windowofb"), ("c", other["doc"], "windowofc")
            self.assertEqual(await tries(*b, ready()), [YES] * 3, "control: the holder may")
            self.assertEqual(await tries(*c, ready()), [NO] * 3, "another member with Full access while ben holds it")
            token = system_access.AGENT.set(True)
            try:
                self.assertEqual(await tries(*b, ready()), [NO] * 3, "the holder's own agent")
            finally:
                system_access.AGENT.reset(token)
            tag = ready()
            await maya.system_end("launch", "b")
            self.assertEqual(await tries(*b, tag), [NO] * 3, "ended, with Full access left or not")
            await system()
            tag = ready()
            await maya.answer("launch", self.id, "b", dict(RIGHTS["full"], exceptions=[]), True)
            self.assertEqual(await tries(*b, tag), [NO] * 3, "lowered to Full access")
            await system()
            tag, clock = ready(), time.time
            with patch("time.time", lambda: clock() + 301):
                self.assertEqual(await tries(*b, tag), [NO] * 3, "the time is over")
            await system()
            tag = ready()
            with patch.dict(base.PEOPLE):
                del base.PEOPLE["b"]
                self.assertEqual(await tries(*b, tag), [NO] * 3, "removed from the channel")
        self.run_(work)


WHO = ("member", "member's agent", "removed member")
CHANNEL = {
    "read the channel": [YES, None, NO], "write a message": [YES, YES, NO], "delete an own message": [YES, None, NO], "delete another's message": [NO, None, NO],
    "react": [YES, None, NO], "search the channel": [YES, None, NO], "see who belongs here": [YES, None, NO],
    "see jobs and rules": [YES, YES, NO], "add a job": [YES, YES, NO], "rename or close a job": [YES, YES, NO], "write in a job": [YES, YES, NO], "delete another's job message": [NO, NO, NO],
    "delete a job for good": [NO, NO, NO], "sort the jobs": [YES, NO, NO], "propose a rule": [YES, YES, NO], "add an active rule": [YES, NO, NO], "approve a rule": [YES, NO, NO],
    "add a workspace name": [YES, NO, NO], "rename a workspace another member has": [NO, NO, NO], "remove a workspace another member has": [NO, NO, NO],
    "hide another's copy": [NO, NO, NO], "send a letter about a workspace": [YES, NO, NO], "report a commit": [YES, NO, NO],
    "see or make invites": [NO, None, NO], "remove a member": [NO, None, NO], "ask for an agent": [YES, None, NO],
}


class Channel(grant.SystemFixture):
    maxDiff = None

    async def test_every_action_of_the_channel(self):
        host, m = self.fx.host, self.fx.m
        host.rate = lambda *a, **k: None
        jobs = host.work(host.rooms["alpha"]).jobs
        offer = host.db.execute("SELECT id FROM offers WHERE member=?", (self.member,)).fetchone()[0]
        key = host.policy.key_for("codex")
        found = {name: [] for name in CHANNEL}
        for who in WHO:
            agent = offer if who == "member's agent" else ""
            if who == "removed member":
                link = m.link
                host.revoke("alpha", self.member)
                self.fx.m = type("Gone", (), {"link": link})()

            async def work(method, path, **data):
                return await self.web("POST", "/work", dict(method=method, path=path, data=data, agent=agent))
            mine = host.store.add("Alice", "from the host", channel="alpha", sharing=dict(shared_channel_id=host.rooms["alpha"], member_id="owner"))
            host.record(mine)
            theirs = host.one("SELECT id FROM feed WHERE uid=?", mine["uid"])[0]
            own = host.one("SELECT max(id) FROM feed WHERE member=?", self.member)[0] or 1
            job = jobs.create("Plan", "job", host.rooms["alpha"], "Alice", status="open")["id"]
            jobs.add_message(job, "Alice", "from the host", [], "chat", member_id="owner")
            rule = host.work(host.rooms["alpha"]).rules.propose("be kind " + who, "Alice", creator_id="owner")["id"]
            if who == "member":
                await self.say("mine")
                own = host.one("SELECT max(id) FROM feed WHERE member=?", self.member)[0]
            web = self.web
            todo = {
                "read the channel": lambda: web("GET", "/sync", params=dict(since=0)),
                "write a message": lambda: web("POST", "/messages", dict(text="hello", client_id=secrets.token_hex(8), **({"agent_id": agent} if agent else {}))),
                "delete an own message": lambda: web("POST", f"/messages/{own}/remove", {}), "delete another's message": lambda: web("POST", f"/messages/{theirs}/remove", {}),
                "react": lambda: web("POST", "/react", dict(id=theirs, emoji="👍")), "search the channel": lambda: web("POST", "/find", dict(probe=True)),
                "see who belongs here": lambda: web("GET", "/sync", params=dict(since=0)),
                "see jobs and rules": lambda: work("GET", ""), "add a job": lambda: work("POST", "jobs", title="x"), "rename or close a job": lambda: work("PATCH", f"jobs/{job}", title="y"),
                "write in a job": lambda: work("POST", f"jobs/{job}/messages", text="hi"), "delete another's job message": lambda: work("DELETE", f"jobs/{job}/messages/0"),
                "delete a job for good": lambda: work("DELETE", f"jobs/{job}", permanent=True), "sort the jobs": lambda: work("POST", "jobs/reorder", status="open", ordered_ids=[job]),
                "propose a rule": lambda: work("POST", "rules", action="propose", text="a " + who), "add an active rule": lambda: work("POST", "rules", action="add", text="b " + who),
                "approve a rule": lambda: work("POST", "rules", action="activate", id=rule),
                "add a workspace name": lambda: work("POST", "workspaces", name="depot-" + who.replace(" ", "-").replace("'", "")),
                "rename a workspace another member has": lambda: work("PATCH", "workspaces/" + self.id, name="mine"),
                "remove a workspace another member has": lambda: work("DELETE", "workspaces/" + self.id), "hide another's copy": lambda: work("POST", f"workspaces/{self.id}/off", off=True),
                "send a letter about a workspace": lambda: work("POST", "letters", to="owner", kind="ask", body=dict(workspace=self.id, mark=secrets.token_hex(8))),
                "report a commit": lambda: work("POST", "team/commit", workspace=self.id, commit="a" * 40, subject="Fix"),
                "see or make invites": lambda: web("POST", "/invites", {}), "remove a member": lambda: web("POST", "/revoke", dict(member_id="owner")),
                "ask for an agent": lambda: web("POST", f"/agents/{key}/request", {}),
            }
            self.assertEqual(list(todo), list(CHANNEL))
            host.letters.offer(host.rooms["alpha"], "owner", {"ids": [self.id]})
            for name, act in todo.items():
                found[name].append(None if CHANNEL[name][len(found[name])] is None else await act())
        show("What belongs to the channel, at the host", WHO, {k: [str(x or "-") for x in v] for k, v in found.items()})
        self.assertEqual(found, CHANNEL)

    async def say(self, text):
        await self.fx.m.link.call("POST", "/messages", dict(text=text, client_id=secrets.token_hex(8)))

    async def web(self, method, path, data=None, params=None):
        try:
            await (self.fx.m.link.call(method, path, data) if data is not None else self.fx.m.link.call(method, path, params=params))
            return YES
        except (Refused, SharedError) as error:
            return NO if error.status in (401, 403, 404, 405, 409, 410) else f"error {error.status}"


if __name__ == "__main__":
    unittest.main()
