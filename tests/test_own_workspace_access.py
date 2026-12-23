"""One own workspace in several channels (own_links): every consumer outside workspaces.py.

Each channel keeps its own link (token) to the same folder. Rights belong to a link, so what is allowed in #a never
counts in #b. An untagged link (workspaces.is_off) gives nobody anything, the owner included; untagging ends the grants
of that link (history stays) and tagging again brings back the history, not the grants.
"""
import asyncio
import json
import time
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from wingsdesk.server import find, find_lists, job_copies, mcp_bridge, refs, state, workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_access import Access
from wingsdesk.server.workspace_gate import REMOVED, Gate, off_link, off_workspace
from wingsdesk.sharing.letters import Letters

RIGHTS = dict(read=True, create=True, modify=True, delete=False, review="end", exceptions=[])


class Folder(unittest.TestCase):
    """One folder of the owner, tagged in the private channels a and b (workspaces.create and tag); c has none."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.data = self.base / "data"
        self.data.mkdir()
        self.config = {"server": {"data_dir": str(self.data)}}
        self.settings = {"channels": ["a", "b", "c"]}
        for where, key, value in ((state, "config", self.config), (state, "room_settings", self.settings), (state, "sharing", None),
                                  (mcp_bridge, "config", self.config)):
            change = patch.object(where, key, value, create=True)
            change.start()
            self.addCleanup(change.stop)
        self.shop = self.base / "shop"
        (self.shop / "src").mkdir(parents=True)
        (self.shop / "a.txt").write_text("one\n")
        (self.shop / "src" / "b.txt").write_text("two\n")
        self.gate = Gate(self.data)
        asyncio.run(workspaces.create("a", "shop", workspaces.pick(self.data, self.shop)["pick"]))
        self.own = workspaces.local(self.config, "a")[0]["own_id"]
        asyncio.run(workspaces.tag(self.own, "b"))
        self.rows = {c: workspaces.local(self.config, c)[0] for c in ("a", "b")}
        self.a, self.b = self.rows["a"]["link_id"], self.rows["b"]["link_id"]
        self.assertNotEqual(self.a, self.b)

    def off(self, channel, value=1):
        """Untag (1) or tag again (0), as the owner's window does."""
        if value:
            workspaces.untag(self.own, channel)
        else:
            asyncio.run(workspaces.tag(self.own, channel))

    def refused(self, act, words="Access removed from #", status=403):
        with self.assertRaises(ChangesError) as caught:
            act()
        self.assertIn(words, str(caught.exception))
        self.assertEqual(caught.exception.status, status)


ChannelState = Folder


class GateRights(Folder):
    """workspace_gate.py: the one shared check (Transaction.rights) for every grant lookup."""

    def test_rights_belong_to_the_channel_link_not_to_the_folder(self):
        self.gate.grant(self.a, "ben", RIGHTS)
        self.assertTrue(self.gate.may(self.a, "ben")["read"])
        self.assertFalse(self.gate.may(self.b, "ben")["read"])
        self.refused(lambda: self.gate.read(self.b, "ben", "a.txt"), "Read access required")
        self.refused(lambda: self.gate.files(self.b, "ben", ""), "Read access required")
        self.refused(lambda: self.gate.find(self.b, "ben", "b"), "Read access required")
        self.refused(lambda: self.gate.search(self.b, "ben", "two"), "Read access required")
        self.assertEqual(self.gate.read(self.a, "ben", "a.txt")["text"], "one\n")

    def test_every_member_path_through_an_off_link_is_refused_with_the_clear_sentence(self):
        self.gate.grant(self.b, "ben", RIGHTS)
        self.off("b")
        for act in (lambda: self.gate.read(self.b, "ben", "a.txt"), lambda: self.gate.files(self.b, "ben", ""),
                    lambda: self.gate.names(self.b, "ben"), lambda: self.gate.find(self.b, "ben", "b"),
                    lambda: self.gate.search(self.b, "ben", "two"), lambda: self.gate.compare(self.b, "ben", "a.txt"),
                    lambda: self.gate.live_open(self.b, "ben", "a.txt"),
                    lambda: self.gate.submit(self.b, "ben", [dict(path="c.txt", op="create", version="", text="x")])):
            self.refused(act, "Access removed from #b")
        self.assertFalse((self.shop / "c.txt").exists())

    def test_nothing_goes_through_an_off_link_for_anybody_the_owner_included(self):
        """#4047: the owner's and the owner's agents' default rights hold only where the workspace is tagged."""
        self.gate.grant(self.b, "ben", RIGHTS)
        self.off("b")
        for who in ("ben", None):
            # Lookups of what is allowed answer "nothing", for the owner too; they don't fail inside lists.
            for got in (self.gate.may(self.b, who), self.gate.allowed(self.b, who), self.gate.live_still(self.b, who, "a.txt")[0]):
                self.assertFalse(any(got[k] for k in ("read", "create", "modify", "delete")), who)
            self.assertEqual((self.gate.live_still(self.b, who, "a.txt")[1], self.gate.shared(self.b, who, ["a.txt"])), (set(), set()))
            for name, act in dict(read=lambda: self.gate.read(self.b, who, "a.txt"), files=lambda: self.gate.files(self.b, who, ""),
                                  search=lambda: self.gate.search(self.b, who, "one"), find=lambda: self.gate.find(self.b, who, "a"),
                                  live_open=lambda: self.gate.live_open(self.b, who, "a.txt"),
                                  kept=lambda: self.gate.kept(self.b, who, "a.txt"),
                                  changed=lambda: self.gate.changed(self.b, who)).items():
                with self.subTest(who=who, name=name):
                    self.refused(act)
        for name, act in dict(live_text=lambda: self.gate.live_text(self.b, "a.txt"),
                              live_save=lambda: self.gate.live_save(self.b, "a.txt", "one\n", "x\n", ["maya"]),
                              versions=lambda: self.gate.versions(self.b, "a.txt"), view=lambda: self.gate.view(self.b),
                              feedback=lambda: self.gate.feedback(self.b, "a.txt"), discussions=lambda: self.gate.discussions(self.b),
                              decide=lambda: self.gate.decide(self.b, "x", []), undo=lambda: self.gate.undo(self.b, "x"),
                              grant=lambda: self.gate.grant(self.b, "ben", RIGHTS), revoke=lambda: self.gate.revoke(self.b, "ben")).items():
            with self.subTest(name=name):
                self.refused(act)
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
        self.assertEqual(self.gate.read(self.a, None, "a.txt")["text"], "one\n")  # tagged in a: as before

    def test_mc6_grant_on_an_untagged_first_link_is_refused_and_gives_nothing(self):
        """MC6: create in a (L0), tag b (L1), untag a, grant carol on the L0 token."""
        self.off("a")
        self.refused(lambda: self.gate.grant(self.a, "carol", RIGHTS))
        self.refused(lambda: self.gate.read(self.a, "carol", "a.txt"))
        self.assertFalse(self.gate.may(self.a, "carol")["read"])
        with closing(workspaces.database(self.data)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM gate_records WHERE link=?", (self.a,)).fetchone()[0], 0)
        self.off("a", 0)
        self.assertFalse(self.gate.may(self.a, "carol")["read"])
        self.assertFalse(self.gate.may(self.b, "carol")["read"])

    def test_no_grant_while_off(self):
        self.off("b")
        self.refused(lambda: self.gate.grant(self.b, "ben", RIGHTS))
        self.gate.grant(self.a, "ben", RIGHTS)  # the other channel is untouched
        self.assertTrue(self.gate.may(self.a, "ben")["read"])

    def test_untag_ends_grants_and_waiting_changes_retag_keeps_history_not_grants(self):
        self.gate.grant(self.b, "ben", dict(RIGHTS, review="before"))
        self.gate.grant(self.b, "carol", RIGHTS)
        self.gate.grant(self.a, "ben", RIGHTS)
        old = self.gate.read(self.b, "carol", "a.txt")
        self.gate.submit(self.b, "carol", [dict(path="a.txt", op="modify", version=old["version"], text="three\n")])  # written: history
        waiting = self.gate.submit(self.b, "ben", [dict(path="d.txt", op="create", version="", text="d\n")])
        self.assertEqual(waiting["status"], "pending")
        self.gate.feedback(self.b, "a.txt", lambda items: {"f1": dict(at=1, text="look here")})
        self.gate.tagged(self.b, "a.txt")
        self.off("b")
        self.off("b")  # twice is the same
        self.refused(lambda: self.gate.read(self.b, "ben", "a.txt"))
        self.off("b", 0)  # tagged again
        # Nobody has anything through b until the owner allows it again; a is as it was.
        for member in ("ben", "carol"):
            self.assertFalse(self.gate.may(self.b, member)["read"])
            self.refused(lambda: self.gate.read(self.b, member, "a.txt"), "Read access required")
        self.assertTrue(self.gate.may(self.a, "ben")["read"])
        view = self.gate.view(self.b)
        self.assertEqual((view["grants"], view["requests"]), ([], []))
        self.assertEqual(sorted(m["member"] for m in view["moved"]), ["ben", "carol"])  # told, and the owner is asked again
        self.assertEqual([h["member"] for h in view["history"]], ["carol"])  # history kept
        self.assertTrue(self.gate.versions(self.b, "a.txt"))
        self.assertEqual(self.gate.feedback(self.b, "a.txt")[0]["text"], "look here")
        self.assertIn("a.txt", self.gate.known_paths(self.b))
        self.assertEqual(self.gate.leave(self.b, "ben"), [waiting["id"]])  # the waiting change ended with the untag
        self.refused(lambda: self.gate.decide(self.b, waiting["id"], ["d.txt"]), "Request no longer available", 409)
        self.assertFalse((self.shop / "d.txt").exists())
        self.gate.grant(self.b, "ben", RIGHTS)  # granted again: now it works
        self.assertEqual(self.gate.read(self.b, "ben", "a.txt")["text"], "three\n")

    def test_helpers(self):
        self.off("b")
        self.assertTrue(off_link(self.data, self.b))
        self.assertFalse(off_link(self.data, self.a))
        self.assertFalse(off_link(self.data, None))
        self.assertTrue(off_workspace(self.data, self.rows["b"]["id"]))
        self.assertFalse(off_workspace(self.data, self.rows["a"]["id"]))


class Tags(ChannelState):
    """refs.py: # tags and #workspace/path resolve to the link of the channel they are used in."""

    def tags(self, channel, name="shop"):
        raw = [dict(type="workspace", id=self.rows.get(channel, self.rows["a"])["id"], label=name)]
        return refs.check(raw, f"see #{name} now", channel, lambda: refs.workspaces(channel))

    def test_workspace_tag_only_in_channels_where_it_is_on(self):
        self.assertEqual([t["name"] for t in self.tags("a")], ["shop"])
        self.assertEqual([t["name"] for t in self.tags("b")], ["shop"])
        self.assertEqual(self.tags("c"), [])  # the ID of #a means nothing in #c
        self.off("b")
        self.assertEqual(self.tags("b"), [])
        self.assertEqual([t["name"] for t in self.tags("a")], ["shop"])
        self.off("b", 0)
        self.assertEqual([t["name"] for t in self.tags("b")], ["shop"])

    def test_tag_of_one_channel_does_not_resolve_in_another(self):
        raw = [dict(type="workspace", id=self.rows["a"]["id"], label="shop")]
        self.assertEqual(refs.check(raw, "#shop", "b", lambda: refs.workspaces("b")), [])

    def test_paths_resolve_through_the_channel_link(self):
        rows, exact = refs.paths("b", "src/b.txt", self.rows["b"]["id"])
        self.assertEqual(exact["id"], f"{self.rows['b']['id']}:src/b.txt")
        self.assertEqual(refs.paths("b", "src/", self.rows["a"]["id"]), ([], None))  # #a's workspace ID in #b: nothing
        self.assertEqual(dict(refs._linked("a")), {self.rows["a"]["id"]: str(self.shop)})

    def test_path_in_an_off_channel_says_no_access(self):
        self.off("b")
        with self.assertRaises(HTTPException) as caught:
            refs.paths("b", "src/", self.rows["b"]["id"])
        self.assertEqual((caught.exception.status_code, caught.exception.detail), (403, "Access removed from #b"))
        self.assertEqual(dict(refs._linked("b")), {})
        self.assertTrue(refs.paths("a", "src/", self.rows["a"]["id"])[0])
        file_tag = [dict(type="file", id=f"{self.rows['b']['id']}:a.txt", label="shop/a.txt")]
        self.assertEqual(refs.check(file_tag, "#shop/a.txt", "b", lambda: refs.workspaces("b")), [])

    def test_shared_paths_of_an_off_link(self):
        async def entries(channel):
            return []  # workspaces.entries leaves off rows out
        with patch.object(workspaces, "entries", entries):
            self.off("b")
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(refs.shared_paths("b", "", self.rows["b"]["id"]))
            self.assertEqual(caught.exception.status_code, 403)

        async def listed(channel):
            return [dict(self.rows["b"], linked=True)]  # an older list that still has it
        with patch.object(workspaces, "entries", listed):
            with self.assertRaises(HTTPException) as caught:
                asyncio.run(refs.shared_paths("b", "", self.rows["b"]["id"]))
            self.assertEqual(caught.exception.status_code, 403)

    def test_review_workspaces_of_the_agent_tools_skip_off_links(self):
        self.assertEqual([r["name"] for r in mcp_bridge._workspaces("b")], ["shop"])
        self.off("b")
        self.assertEqual(mcp_bridge._workspaces("b"), [])
        self.assertEqual([r["link_id"] for r in mcp_bridge._workspaces("a")], [self.a])


class Search(ChannelState):
    """find_lists.py: "All workspaces" search lists each own workspace once, before pages are cut."""

    def query(self, **more):
        return find.execute("workspaces", {"text": "", **more})

    def setUp(self):
        super().setUp()
        find_lists.install()
        for n in range(5):
            workspaces.local(self.config, "c", f"other{n}")

    def test_one_row_for_an_own_workspace_with_every_channel(self):
        found = self.query(limit=200)["items"]
        shops = [h for h in found if h["name"] == "shop"]
        self.assertEqual(len(shops), 1)
        self.assertEqual((shops[0]["own_id"], shops[0]["channels"]), (self.own, ["a", "b"]))
        self.assertEqual(len(found), 6)

    def test_deduplicated_before_pages(self):
        seen, cursor = [], None
        for _ in range(10):
            page = self.query(limit=2, **({"cursor": cursor} if cursor else {}))
            seen += [h["key"] for h in page["items"]]
            cursor = page["next_cursor"]
            if not cursor:
                break
        self.assertEqual(len(seen), 6)
        self.assertEqual(len(set(seen)), 6)
        self.assertEqual(sum(k == f"workspace:own:{self.own}" for k in seen), 1)

    def test_one_channel_opens_its_own_row_and_off_channels_are_left_out(self):
        got, = [h for h in self.query(context={"channel": "b"})["items"]]
        self.assertEqual((got["channel"], got["id"]), ("b", self.rows["b"]["id"]))
        self.off("b")
        self.assertEqual(self.query(context={"channel": "b"})["items"], [])
        shop, = [h for h in self.query(limit=200)["items"] if h["name"] == "shop"]
        self.assertEqual((shop["channels"], shop["channel"], shop["id"]), (["a"], "a", self.rows["a"]["id"]))

    def test_facets_count_the_own_workspace_in_each_channel(self):
        facets = {f["value"]: f["count"] for f in self.query()["facets"]["channel"]}
        self.assertEqual(facets, {"a": 1, "b": 1, "c": 5})

    def test_text_search_finds_it_once(self):
        self.assertEqual(len(self.query(text="shop")["items"]), 1)
        self.off("b")
        found = self.query(text="shop")
        self.assertEqual([(h["channel"], h["channels"]) for h in found["items"]], [("a", ["a"])])
        self.assertNotIn("b", {f["value"] for f in found["facets"]["channel"]})
        self.assertEqual(self.query(text="shop", context={"channel": "b"})["items"], [])
        self.assertEqual(refs.workspaces("b"), [])  # the # tag picker's list


class Copies(ChannelState):
    """job_copies.py: jobs of two channels on the same project."""

    def setUp(self):
        super().setUp()
        from wingsdesk.server.jobs import JobStore
        import subprocess
        self.jobs = JobStore(str(self.data / "jobs.json"))
        for where, key in ((state, "jobs"), (mcp_bridge, "jobs")):
            change = patch.object(where, key, self.jobs, create=True)
            change.start()
            self.addCleanup(change.stop)
        git = lambda *args: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.shop, check=True, capture_output=True)
        git("init", "-q", "-b", "main")
        git("add", ".")
        git("commit", "-qm", "first")
        self.git = git
        self.addCleanup(job_copies.bases.clear)

    def test_two_channels_same_title_no_clash(self):
        one = self.jobs.create("Fix the cart", "job", "a", "asha")
        two = self.jobs.create("Fix the cart", "job", "b", "asha")
        first = job_copies.create(self.config, one, self.rows["a"])
        second = job_copies.create(self.config, two, self.rows["b"])
        self.assertNotEqual(first["branch"], second["branch"])
        self.assertNotEqual(first["name"], second["name"])
        self.assertEqual(first["project"], second["project"])
        branches = self.git("branch", "--format=%(refname:short)").stdout.decode().split()
        self.assertIn(first["branch"], branches)
        self.assertIn(second["branch"], branches)

    def test_a_recorded_branch_counts_as_taken(self):
        job = self.jobs.create("Fix the cart", "job", "a", "asha")
        wish = f"wingsdesk/job-{job['id']}-fix-the-cart"
        job_copies._save(self.config, dict(job="other", number=99, name="job-99-" + "0" * 12, state="making", workspace="shop",
                                           project=str(self.shop), sub="", base="", branch=wish, link="", brought={}))
        self.assertEqual(job_copies.create(self.config, job, self.rows["b"])["branch"], wish + "-2")

    def test_no_copy_through_an_off_channel(self):
        job = self.jobs.create("Fix", "job", "b", "asha")
        self.off("b")
        with self.assertRaises(ChangesError) as caught:
            job_copies.create(self.config, job, self.rows["b"])
        self.assertEqual(caught.exception.status, 409)  # workspaces.root refuses an untagged link, for every user of it
        self.assertIn("taken out of this channel", str(caught.exception))
        self.assertFalse((self.data / "job-copies").exists() and any((self.data / "job-copies").iterdir()))
        self.assertTrue(job_copies.examine(self.config, self.rows["a"]))


def mailbox():
    db = sqlite3.connect(":memory:", check_same_thread=False)
    db.execute("CREATE TABLE members(id TEXT PRIMARY KEY, room TEXT)")
    db.execute("INSERT INTO members VALUES('b','r')")
    return Letters(db)


class Letters2(Folder):
    """workspace_access.py: a member's app asks maya's app in channel b; maya's folder is also in channel a."""

    PEOPLE = {"owner": "maya", "b": "ben"}

    def setUp(self):
        super().setUp()
        self.box, self.deliveries, self.listed = mailbox(), [], True
        ben = self.base / "ben"
        ben.mkdir()
        self.box.db.execute("INSERT INTO workspace_names VALUES(?,'r','shop')", (self.rows["b"]["id"],))
        self.maya, self.ben = self.app("owner", self.data, self.gate), self.app("b", ben, Gate(ben))

    def app(self, me, data, gate):
        key = self.rows["b"]["id"]

        async def entries(channel):
            if me == "owner" and not self.listed:
                return []  # workspaces.entries leaves the off link out
            return [{"id": key, "name": "shop", "linked": me == "owner", "link_id": self.b if me == "owner" else None,
                     "copies": self.box.copies("r").get(key, [])}]

        async def execute(channel, method, path, data=None, **_):
            if path == "copies":
                return self.box.offer("r", me, data)
            if method == "GET":
                return self.box.fetch("r", me, data)
            sent = self.box.send("r", me, data)
            self.deliveries.append(asyncio.create_task((self.maya if data["to"] == "owner" else self.ben).collect("b")))
            return sent

        async def announce(event):
            pass
        return Access(data, gate, entries, execute, lambda channel: ("r", me, self.PEOPLE), announce, lambda channel: 0)

    async def settle(self):
        while self.deliveries:
            batch, self.deliveries = self.deliveries, []
            await asyncio.wait_for(asyncio.gather(*batch), 5)

    def run_(self, work):
        async def go():
            for app in (self.maya, self.ben):
                await app.view("b")
            await work()
            await self.settle()
        asyncio.run(go())

    def test_rights_of_channel_a_do_not_open_channel_b(self):
        self.gate.grant(self.a, "b", RIGHTS)

        async def work():
            with self.assertRaises(HTTPException) as caught:
                await self.ben.read("b", self.rows["b"]["id"], "owner", "a.txt")
            self.assertIn("has to allow this workspace", caught.exception.detail)
            self.assertNotIn("one", caught.exception.detail)
        self.run_(work)

    def test_off_link_still_listed_says_access_removed(self):
        async def work():
            await self.maya.answer("b", self.rows["b"]["id"], "b", RIGHTS)
            await self.settle()
            self.assertEqual((await self.ben.read("b", self.rows["b"]["id"], "owner", "a.txt"))["text"], "one\n")
            self.off("b")
            with self.assertRaises(HTTPException) as caught:
                await self.ben.read("b", self.rows["b"]["id"], "owner", "a.txt")
            self.assertEqual(caught.exception.detail, "Access removed from #b")
        self.run_(work)

    def test_off_link_left_out_answers_at_once_and_retag_needs_a_new_grant(self):
        async def work():
            await self.maya.answer("b", self.rows["b"]["id"], "b", RIGHTS)
            await self.settle()
            self.off("b")
            self.listed = False
            with self.assertRaises(HTTPException) as caught:
                await asyncio.wait_for(self.ben.read("b", self.rows["b"]["id"], "owner", "a.txt"), 5)  # no 25 s wait
            self.assertEqual(caught.exception.detail, "Access removed from #b")
            state_ = self.ben.db.execute("SELECT state FROM mine WHERE workspace=?", (self.rows["b"]["id"],)).fetchone()[0]
            self.assertEqual(state_, "moved")  # ben's page shows that the owner has to allow it again
            with self.assertRaises(HTTPException):
                await asyncio.wait_for(self.ben.change("b", self.rows["b"]["id"], "owner", [dict(path="z.txt", op="create", version="", text="z")]), 5)
            self.assertFalse((self.shop / "z.txt").exists())
            await workspaces.tag(self.own, "b")
            self.listed = True
            with self.assertRaises(HTTPException) as caught:
                await self.ben.read("b", self.rows["b"]["id"], "owner", "a.txt")
            self.assertFalse(caught.exception.detail.startswith(REMOVED))
            await self.maya.answer("b", self.rows["b"]["id"], "b", RIGHTS)
            await self.settle()
            self.assertEqual((await self.ben.read("b", self.rows["b"]["id"], "owner", "a.txt"))["text"], "one\n")
        self.run_(work)

    def test_lost_says_removed_for_an_off_link(self):
        self.off("b")
        self.assertEqual(asyncio.run(self.maya.lost("b", self.b, "b")), "Access removed from #b")
        self.assertFalse(asyncio.run(self.maya.lost("b", self.a, "b")).startswith(REMOVED))


class AgentToolCalls(ChannelState):
    """chat_workspace itself in a hosted channel b, for the user's own copy, asked by member ben (for_message)."""

    def call(self, action, listed=True, path="", rows=None):
        from wingsdesk.server.routes import workspace_use as use

        class Me:
            gate = self.gate

            async def entries(me, channel):
                if rows is not None:
                    return rows
                return [dict(self.rows["b"], linked=True, copies=[])] if listed else []

            async def told(me, *args):
                return {"told": True}

        async def go():
            with patch.object(state, "sharing", type("S", (), {"rooms": {"b": "room", "a": "room-a"}})()), \
                    patch.object(state, "_event_loop", asyncio.get_running_loop()), \
                    patch.object(mcp_bridge, "_authenticated_instance", return_value={"name": "claude"}), \
                    patch.object(mcp_bridge, "member_agent", return_value=False), \
                    patch.object(mcp_bridge, "_work_context", {}), \
                    patch.object(use, "access", return_value=Me()), \
                    patch.object(use, "in_channel", return_value=True), \
                    patch.object(use, "who", return_value=("room", "owner", {"owner": "maya", "b": "ben"})), \
                    patch.object(use, "writer", return_value="b"), \
                    patch.object(use, "asking_member", return_value="b"), \
                    patch.object(use, "may_ask", return_value=True), \
                    patch.object(use, "own_words", return_value=(True, [])):
                return await mcp_bridge.chat_workspace(action, "b", "maya/shop", path=path, for_message=5)
        return asyncio.run(go())

    def test_rights_of_a_never_count_in_b(self):
        self.gate.grant(self.a, "b", RIGHTS)  # ben may read in #a
        said = self.call("read", path="a.txt")
        self.assertIn("Read access required", said)
        self.assertNotIn("one\n", said)
        self.gate.grant(self.b, "b", RIGHTS)
        self.assertIn("one\\n", self.call("read", path="a.txt"))

    def test_off_link_refused_clearly_for_every_action(self):
        self.gate.grant(self.b, "b", RIGHTS)
        self.off("b")
        for action in ("files", "read", "change", "once", "always"):  # the list leaves it out: nothing to work in
            said = self.call(action, listed=False, path="a.txt")
            self.assertTrue(said.startswith("Error"), (action, said))
            self.assertNotIn("one", said)
        for action in ("files", "read"):  # an older list that still has it: Gate.session says it
            self.assertIn("Access removed from #b", self.call(action, listed=True, path="a.txt"), action)
        self.assertFalse((self.shop / "z.txt").exists())

    def test_off_link_after_retag_needs_a_new_grant(self):
        self.gate.grant(self.b, "b", RIGHTS)
        self.off("b")
        self.off("b", 0)
        self.assertIn("Read access required", self.call("read", path="a.txt"))
        self.gate.grant(self.b, "b", RIGHTS)
        self.assertIn("one", self.call("read", path="a.txt"))

    def test_discussion_of_an_off_copy(self):
        self.off("b")
        said = self.call("discussion", listed=False)
        self.assertTrue(said.startswith("Error"), said)


class SharedSearch(Folder):
    """Gate.once: identical searches share one run; each person's answer equals what they get alone."""

    def setUp(self):
        super().setUp()
        hidden = self.shop / ".hidden"
        hidden.mkdir()
        self.opened = []
        for i in range(10):  # 10 x 50 lines = 500 hits only ben may read: the cap is reached in them
            (hidden / f"h{i}.txt").write_text("".join(f"needle {i} {n}\n" for n in range(60)))
            self.opened.append(f".hidden/h{i}.txt")
        for i in range(3):
            (self.shop / f"z{i}.txt").write_text(f"a needle here {i}\n")
        self.gate.grant(self.a, "ben", dict(RIGHTS, exceptions=self.opened))
        self.gate.grant(self.a, "carol", dict(RIGHTS, exceptions=[]))
        self.runs = 0
        real = self.gate._search

        def counted(*args):
            self.runs += 1
            time.sleep(.3)  # long enough for everybody who asks at once to join
            return real(*args)
        self.gate._search = counted

    def alone(self, who, **options):
        self.gate.changed_folder(self.shop)
        return self.gate.search(self.a, who, "needle", **options)

    def test_shared_answers_equal_standalone_ones_with_counts_and_cut(self):
        import threading
        alone = {who: self.alone(who) for who in ("ben", "carol", None)}
        ben, carol = alone["ben"], alone["carol"]
        self.assertGreaterEqual(sum(len(f["lines"]) for f in ben["files"]), 500)  # the cap counts whole files
        self.assertTrue(ben["cut"])
        self.assertEqual(sorted(f["path"] for f in carol["files"]), ["z0.txt", "z1.txt", "z2.txt"])
        self.assertFalse(carol["cut"])
        self.assertEqual(alone[None]["files"], carol["files"])  # the owner sees what carol sees here: no file opened by name
        self.gate.changed_folder(self.shop)
        self.runs, got, start = 0, {}, threading.Barrier(9)

        def ask(n, who):
            start.wait()
            got[n] = (who, self.gate.search(self.a, who, "needle"))
        threads = [threading.Thread(target=ask, args=(n, who)) for n, who in enumerate(["ben", "carol", None] * 3)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        for who, result in got.values():
            self.assertEqual(result, alone[who], who)
        self.assertEqual(self.runs, 2)  # one for ben, one for everybody who sees the same files as carol
        self.assertEqual(len({id(r["files"]) for _, r in got.values()}), 9)  # each has its own copy
        (self.shop / "z9.txt").write_text("needle from another program\n")  # nothing is kept after a run
        self.assertIn("z9.txt", [f["path"] for f in self.gate.search(self.a, "carol", "needle")["files"]])

    def test_rights_are_checked_for_each_person_after_a_shared_run(self):
        self.gate.search(self.a, "carol", "needle")
        self.gate.revoke(self.a, "carol")
        self.refused(lambda: self.gate.search(self.a, "carol", "needle"), "Read access required")
        self.refused(lambda: self.gate.find(self.a, "carol", "z"), "Read access required")
        self.refused(lambda: self.gate.names(self.a, "carol"), "Read access required")
        self.assertTrue(self.gate.search(self.a, "ben", "needle")["files"])  # ben still may

    def test_untag_during_a_shared_run_gives_nothing(self):
        real = self.gate._search

        def untag_meanwhile(*args):
            self.off("a")  # the owner takes the tag off while the shared run reads
            return real(*args)
        self.gate._search = untag_meanwhile
        self.refused(lambda: self.gate.search(self.a, "ben", "needle"), "Access removed from #a")  # rechecked at delivery, with the reason
        self.gate._search = real
        for who in ("ben", None):
            self.refused(lambda: self.gate.search(self.a, who, "needle"))

    def test_a_write_through_the_gate_starts_again(self):
        first = self.gate.search(self.a, None, "needle")
        old = self.gate.read(self.a, None, "z0.txt")
        self.gate.submit(self.a, None, [dict(path="z0.txt", op="modify", version=old["version"], text="no match\n")])
        again = self.gate.search(self.a, None, "needle")
        self.assertNotEqual(first, again)
        self.assertNotIn("z0.txt", [f["path"] for f in again["files"]])

    def test_options_and_find_and_names_are_kept_apart(self):
        self.assertNotEqual(self.gate.search(self.a, "carol", "needle", case=True), self.gate.search(self.a, "carol", "NEEDLE", case=True))
        self.assertEqual([f["path"] for f in self.gate.find(self.a, "carol", "z1")["files"]], ["z1.txt"])
        ben_names = {f["path"] for f in self.gate.names(self.a, "ben")["files"]}
        carol_names = {f["path"] for f in self.gate.names(self.a, "carol")["files"]}
        self.assertIn(".hidden/h0.txt", ben_names)
        self.assertNotIn(".hidden/h0.txt", carol_names)

    def test_an_error_reaches_everybody_who_waited_and_is_not_kept(self):
        def broken(*args):
            raise ChangesError(409, "Workspace or file unavailable. Refresh and try again.")
        self.gate._search = broken
        self.refused(lambda: self.gate.search(self.a, "carol", "needle"), "unavailable", 409)
        self.gate._search = lambda *args: dict(files=[], cut=False, regex=False)
        self.assertEqual(self.gate.search(self.a, "carol", "needle")["files"], [])


class Reviews(Folder):
    """reviews.still_open: every way to open a review or explanation of a deleted channel or an untagged link is refused."""

    def save(self, channel, kind=None):
        from wingsdesk.server import reviews
        key = ((channel + ("f" if kind else "c")) * 16)[:32]
        report = dict(id=key, channel=channel, agent="claude", source="claude", created=1, title="t", problem="", fix="",
                      tests=[], questions=[], steps=[], root=str(self.shop), link_token=self.rows[channel]["link_id"],
                      versions={}, branch="", head="", truncated=False, **({"kind": kind} if kind else {}))
        with closing(reviews._database(self.config)) as db, db:
            db.execute("INSERT INTO reviews VALUES (?,?,?)", (key, channel, json.dumps(report)))
        return key

    def every_way(self, key):
        from wingsdesk.server import explain, review_share, reviews
        return dict(window=lambda: reviews.get(self.config, [], key), file=lambda: reviews.get(self.config, [], key, "a.txt", full=True),
                    export=lambda: review_share.export(self.config, [], key, []), explain=lambda: explain.get(self.config, key),
                    save=lambda: explain.save(self.config, key, "a.txt", "x", "y"))

    def test_untagged_link_refuses_every_way(self):
        review, explained, other = self.save("b"), self.save("b", "file"), self.save("a", "file")
        self.off("b")
        ways = self.every_way(review)
        for name in ("window", "file", "export"):
            with self.subTest(name):
                self.refused(ways[name], "Access removed from #b")
        ways = self.every_way(explained)
        for name in ("window", "file", "explain", "save"):
            with self.subTest("explained " + name):
                self.refused(ways[name], "Access removed from #b")
        self.assertEqual((self.shop / "a.txt").read_text(), "one\n")
        for name, act in self.every_way(other).items():  # tagged in a: never this refusal
            with self.subTest("a " + name):
                try:
                    act()
                except ChangesError as error:
                    self.assertNotIn("Access removed", str(error))
                    self.assertNotIn("Channel deleted", str(error))

    def test_deleted_channel_refuses_every_way(self):
        review, explained = self.save("b"), self.save("b", "file")
        self.settings["channels"].remove("b")
        for key, names in ((review, ("window", "file", "export")), (explained, ("window", "file", "explain", "save"))):
            ways = self.every_way(key)
            for name in names:
                with self.subTest(name):
                    self.refused(ways[name], "Channel deleted: #b", 404)

    def test_joined_channel_counts_while_it_is_joined(self):
        from wingsdesk.server import reviews
        from wingsdesk.server.routes import shared
        report = dict(channel="j")
        member = type("M", (), {"ended": None})()
        with patch.object(shared, "guest", type("G", (), {"all": {"j": member}})()):
            reviews.still_open(self.config, report)
            member.ended = "deleted"  # the host deleted #j: it stays listed until the person leaves it
            self.refused(lambda: reviews.still_open(self.config, report), "Channel deleted: #j", 404)
            member.ended = "removed"
            self.refused(lambda: reviews.still_open(self.config, report), "Access removed from #j")
        with patch.object(shared, "guest", type("G", (), {"all": {}})()):
            self.refused(lambda: reviews.still_open(self.config, report), "Channel deleted: #j", 404)
        with patch.object(shared, "guest", None):
            self.refused(lambda: reviews.still_open(self.config, report), "Channel deleted: #j", 404)


if __name__ == "__main__":
    unittest.main()
