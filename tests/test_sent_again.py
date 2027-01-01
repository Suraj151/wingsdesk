"""The same request sent again is done once (wingsdesk/server/once.py): the answer was lost, and the person clicks again.

Two real apps: Maya hosts #three, Ben is a member there. Every kind of thing a page can make goes through the ways a repeat
happens: both requests at once, one after the other, and after a restart of the WingsDesk that made it.
"""
import asyncio
import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from fastapi import HTTPException

from tests.own_channels import RIGHTS, TMP, App, wait
from wingsdesk.server import once
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.sharing.guest import Offline
from wingsdesk.sharing.host import Host, InviteOptions
from wingsdesk.sharing.network import Destination
from wingsdesk.sharing.work import Actor, JoinedChannel

def inside(code):
    """The secret in an invite code. Its cover is encrypted with a new key each time, so the letters of the code differ."""
    return Destination.decode(code)[1]


KEY = "0123456789abcdef0123456789abcde"  # and one more digit for each request


def upload(app, path, name, data, key):
    """A file as the page sends it."""
    parts = "".join(f'--x\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n' for k, v in (("display_name", name), ("client_id", key)))
    body = f'--x\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n\r\n'.encode() + data + b"\r\n" + parts.encode() + b"--x--\r\n"
    request = Request(f"http://127.0.0.1:{app.port}{path}", body, {**app.desktop, "Content-Type": "multipart/form-data; boundary=x"}, method="POST")
    try:
        with urlopen(request, timeout=30) as reply:
            return reply.status, json.load(reply)
    except HTTPError as error:
        return error.code, json.loads(error.read())


class TwoApps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="again-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.maya = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.maya.stop)
        cls.ben = App(cls.tmp / "ben", "Ben", channels=("general",))
        cls.addClassCleanup(cls.ben.stop)
        code = cls.maya.ok("POST", "/api/sharing/three/invites", {"uses": 1})["invite"]
        cls.key = cls.ben.ok("POST", "/api/shared/join", {"invite": code, "name": "Ben"})["channel"]["key"]
        cls.turn = 0
        cls.live()

    @classmethod
    def live(cls):
        wait(lambda: next(c for c in cls.ben.ok("GET", "/api/shared")["channels"] if c["key"] == cls.key)["status"] == "live"
             and cls.ben.call("GET", f"/api/channel-work/{cls.key}")[0] == 200, "Ben is connected", 60)

    @classmethod
    def fresh(cls):
        cls.turn += 1
        return KEY[:-1] + f"{cls.turn:02x}"

    def lines(self, words, channel="three"):
        return [m for m in self.maya.ok("GET", f"/api/messages?channel={channel}&limit=500") if words in m["text"]]

    def every_way(self, count, send, same=lambda answer: answer["id"], restart=None):
        """`send(id, n)` makes the thing number n. -> the numbers made."""
        def step(what, act, more):
            before = count()
            answers = act()
            self.assertEqual([a[0] for a in answers], [200] * len(answers), (what, answers))
            self.assertEqual(count() - before, more, (what, answers))
            return [same(a[1]) for a in answers]
        # One after the other, as after a lost answer. Another id with the same words is a wish of its own.
        a, b = self.fresh(), self.fresh()
        first = step("sent again", lambda: [send(a, 1), send(a, 1)], 1)
        self.assertEqual(first[0], first[1], "the first result comes back")
        other = step("the same on purpose", lambda: [send(b, 1)], 1)
        self.assertNotEqual(first[0], other[0])
        # Both at once: two tabs cannot share an id, but a network can send a request twice.
        c = self.fresh()
        with ThreadPoolExecutor(5) as pool:
            racing = step("at once", lambda: list(pool.map(lambda _: send(c, 2), range(5))), 1)
        self.assertEqual(len(set(racing)), 1)
        # The app that made it ends between the two.
        for app in (restart or self.maya,):
            app.stop()
            app.start()
        self.live()
        self.assertEqual(step("after a restart", lambda: [send(a, 1), send(c, 2)], 0), [first[0], racing[0]])

    def test_a_private_job(self):
        jobs = lambda: self.maya.ok("GET", "/api/jobs")  # noqa: E731
        self.every_way(lambda: len(jobs()), lambda key, n: self.maya.call("POST", "/api/jobs", dict(
            title=f"Paint {n}", body="red", channel="one", created_by="Maya", client_id=key)))
        self.assertEqual([len(self.lines(f"Job created: Paint {n}", "one")) for n in (1, 2)], [2, 1], "each is told in the chat once")
        self.assertFalse([j for j in jobs() if {"unfinished", "repeated"} & {*j}])
        # Other words with the same id are refused, and nothing is made.
        key, count = self.fresh(), len(jobs())
        body = dict(title="One", body="", channel="one", created_by="Maya", client_id=key)
        made = self.maya.ok("POST", "/api/jobs", body)
        self.assertEqual(self.maya.call("POST", "/api/jobs", dict(body, title="Two"))[0], 409)
        self.assertEqual(self.maya.call("POST", "/api/jobs", dict(body, client_id="x" * 129))[0], 422)
        self.assertEqual(len(jobs()), count + 1)
        # Removed meanwhile: the person wants it again.
        self.maya.ok("DELETE", f"/api/jobs/{made['id']}?permanent=true")
        self.assertNotEqual(self.maya.ok("POST", "/api/jobs", body)["id"], made["id"])

    def test_a_job_in_a_team_channel(self):
        jobs = lambda: self.maya.ok("GET", "/api/channel-work/three")["jobs"]  # noqa: E731
        self.every_way(lambda: len(jobs()), lambda key, n: self.maya.call("POST", "/api/channel-work/three/jobs", dict(title=f"Host {n}", body="", client_id=key)))
        self.every_way(lambda: len(jobs()), lambda key, n: self.ben.call("POST", f"/api/channel-work/{self.key}/jobs", dict(title=f"Member {n}", body="", client_id=key)))
        self.assertEqual([len(self.lines(f"added the job “{t}”")) for t in ("Host 1", "Host 2", "Member 1", "Member 2")], [2, 1, 2, 1])
        # Ben's WingsDesk ends between the two.
        key = self.fresh()
        send = lambda: self.ben.ok("POST", f"/api/channel-work/{self.key}/jobs", dict(title="Away", body="", client_id=key))["id"]  # noqa: E731
        first = send()
        self.ben.stop()
        self.ben.start()
        self.live()
        self.assertEqual(send(), first)
        # The host is away: said for a new click and for a repeat of one that arrived. When it is back, each is there once.
        count = len(jobs())
        self.maya.stop()
        post = lambda k, title: self.ben.call("POST", f"/api/channel-work/{self.key}/jobs", dict(title=title, body="", client_id=k))  # noqa: E731
        new = self.fresh()
        for k, title in ((new, "While away"), (key, "Away"), (new, "While away")):
            self.assertEqual(post(k, title), (503, {"detail": "The channel host is unavailable."}))
        self.maya.start()
        self.live()
        self.assertEqual([post(new, "While away")[0], post(new, "While away")[0]], [200, 200])
        self.assertEqual(post(key, "Away")[1]["id"], first)
        self.assertEqual(len(jobs()), count + 1)
        # The id of one member is not that of another: Maya's own job, and Ben learns nothing of hers.
        mine = self.maya.ok("POST", "/api/channel-work/three/jobs", dict(title="Away", body="", client_id=key))
        self.assertNotEqual(mine["id"], first)

    def test_a_rule(self):
        book = lambda: self.maya.ok("GET", "/api/rules/book")["rules"]  # noqa: E731
        self.every_way(lambda: len(book()), lambda key, n: self.maya.call("POST", "/api/rules/book", dict(text=f"Be kind {n}", reason="", channels=["one"], client_id=key)))
        team = lambda: self.maya.ok("GET", "/api/channel-work/three")["rules"]  # noqa: E731
        for app, where in ((self.maya, "three"), (self.ben, self.key)):
            self.every_way(lambda: len(team()), lambda key, n: app.call("POST", f"/api/channel-work/{where}/rules", dict(action="propose", text=f"{app.name} {n}", reason="", client_id=key)))
            self.assertEqual([len(self.lines(f"proposed the rule “{app.name} {n}”")) for n in (1, 2)], [2, 1])
        self.assertFalse([r for r in team() + book() if {"unfinished", "repeated"} & {*r}])
        # From the rule book to a team channel: one rule there too.
        self.every_way(lambda: len(team()), lambda key, n: self.maya.call("POST", "/api/rules/book", dict(text=f"Everywhere {n}", reason="", channels=["one", "three"], client_id=key)))

    def test_a_scheduled_message(self):
        rows = lambda: self.maya.ok("GET", "/api/schedules")  # noqa: E731
        base = dict(prompt="Hi", targets=["claude"], channel="one", created_by="Maya")
        self.every_way(lambda: len(rows()), lambda key, n: self.maya.call("POST", "/api/schedules", dict(base, spec=f"every {n}h", client_id=key)))
        at = time.time() + 3600
        self.every_way(lambda: len(rows()), lambda key, n: self.maya.call("POST", "/api/schedules", dict(base, spec="in 1h", one_shot=True, send_at=at + n, client_id=key)))

    def test_an_invitation_link(self):
        links = lambda: self.maya.ok("GET", "/api/sharing/two/invites")["invites"]  # noqa: E731
        self.every_way(lambda: len(links()), lambda key, n: self.maya.call("POST", "/api/sharing/two/invites", dict(uses=n, client_id=key)),
                       same=lambda a: (a["id"], a["expires_at"], inside(a["invite"])))
        # It is a link that works, once.
        key = self.fresh()
        code = [self.maya.ok("POST", "/api/sharing/two/invites", dict(uses=1, client_id=key))["invite"] for _ in range(2)]
        self.assertEqual(inside(code[0]), inside(code[1]))
        self.ben.ok("POST", "/api/shared/join", {"invite": code[1], "name": "Ben"})
        # Used up, then cancelled: a late repeat opens neither again.
        used = self.maya.ok("POST", "/api/sharing/two/invites", dict(uses=1, client_id=key))
        self.assertNotEqual(inside(used["invite"]), inside(code[0]))
        self.maya.ok("DELETE", f"/api/sharing/two/invites/{used['id']}")
        self.assertEqual(self.maya.call("DELETE", f"/api/sharing/two/invites/{used['id']}")[0], 404)
        after = self.maya.ok("POST", "/api/sharing/two/invites", dict(uses=1, client_id=key))
        self.assertNotIn(inside(after["invite"]), (inside(used["invite"]), inside(code[0])))
        self.assertEqual(self.ben.call("POST", "/api/shared/preview", {"invite": used["invite"]})[0], 410)
        self.assertEqual(self.maya.call("POST", "/api/sharing/two/invites", dict(uses=1, client_id="short"))[0], 422)

    def test_a_file(self):
        stored = lambda: len([p for p in (self.tmp / "maya/up").rglob("*") if p.is_file()])  # noqa: E731
        shared = lambda: len([p for p in self.maya.data.rglob("shared-files/*")])  # noqa: E731
        self.every_way(stored, lambda key, n: upload(self.maya, "/api/upload", "a b.txt", b"text %d" % n, key), same=lambda a: a["url"])
        number = lambda a: a["file"]["file_id"]  # noqa: E731
        self.every_way(shared, lambda key, n: upload(self.maya, "/api/sharing/three/upload", "a.txt", b"text %d" % n, key), same=number)
        self.every_way(shared, lambda key, n: upload(self.ben, f"/api/shared/{self.key}/upload", "a.txt", b"text %d" % n, key), same=number)
        # Other bytes with the same id never take the place of the first file.
        key = self.fresh()
        one, two = (upload(self.maya, "/api/upload", "a.txt", words, key)[1]["url"] for words in (b"one", b"two"))
        self.assertNotEqual(one, two)
        self.assertEqual(upload(self.maya, "/api/sharing/three/upload", "a.txt", b"one", key)[0], 200)
        self.assertEqual(upload(self.maya, "/api/sharing/three/upload", "a.txt", b"two", key)[0], 409)
        self.assertFalse([p for p in self.tmp.rglob("*.part")])

    def test_a_suggested_change(self):
        """Ben suggests a change of Maya's file. The repeat comes while the first waits, after it, and after Ben's restart."""
        folder = self.tmp / "shop"
        folder.mkdir()
        (folder / "a.txt").write_text("one\n")
        self.maya.make("three", "shop", folder)
        row = wait(lambda: next((r for r in self.ben.rows(self.key) if r["name"] == "shop"), None), "Ben sees shop")
        me = next(c for c in self.ben.ok("GET", "/api/shared")["channels"] if c["key"] == self.key)["me"]["member_id"]
        self.maya.ok("GET", "/api/workspace-use?channel=three")
        self.maya.ok("POST", "/api/workspace-use/answer", dict(channel="three", workspace=row["id"], member=me, rights=dict(RIGHTS, review="before")))
        wait(lambda: self.ben.call("POST", "/api/workspace-use/read", dict(channel=self.key, workspace=row["id"], owner="owner", path="a.txt"))[0] == 200, "Ben may read")

        def waiting():
            shown = self.maya.ok("GET", "/api/workspace-use?channel=three")["workspaces"]
            return json.dumps(shown).count('"NOTE')
        def send(key, n):  # noqa: E306
            return self.ben.call("POST", "/api/workspace-use/change", dict(channel=self.key, workspace=row["id"], owner="owner", note=f"NOTE {n}", client_id=key,
                                 files=[dict(path=f"new{n}.txt", op="create", version="", text="hi", expected_review="before")]))
        a, b = self.fresh(), self.fresh()
        self.assertEqual([send(a, 1), send(a, 1)], [(200, dict(status="pending", paths=["new1.txt"]))] * 2)
        self.assertEqual(waiting(), 1)
        with ThreadPoolExecutor(3) as pool:
            got = list(pool.map(lambda _: send(b, 2), range(3)))
        self.assertEqual([g[0] for g in got], [200] * 3, got)
        self.assertEqual(waiting(), 2)
        self.ben.stop()
        # Ben's app ended before it noted the answer: the letter goes out again, and Maya's app knows it.
        import sqlite3
        for path in self.ben.data.rglob("*.sqlite3"):
            with sqlite3.connect(path) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='sent'").fetchone():
                    self.assertEqual(db.execute("DELETE FROM sent WHERE note='NOTE 2'").rowcount, 1)
        self.ben.start()
        self.live()
        self.assertEqual([send(a, 1)[0], send(b, 2)[0]], [200, 200])
        self.assertEqual(waiting(), 2)


class Stores(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def host(self):
        host = Host(self.root, Mock(next_id=lambda: 1), dict(username="Maya", channels=["one"]), lambda: [])
        self.addCleanup(host.db.close)
        return host

    def test_an_invitation_secret_belongs_to_one_member_and_this_computer(self):
        host, options = self.host(), InviteOptions(client_id=KEY + "0")
        secret = lambda h, who="owner", o=options: h.invite_secret("room", o, who)[0]  # noqa: E731
        self.assertEqual(secret(host), secret(host))
        self.assertNotEqual(secret(host, "m1"), secret(host, "m2"), "the same id of two members")
        self.assertNotEqual(secret(host), host.invite_secret("other room", options)[0])
        self.assertNotEqual(secret(host), secret(host, o=InviteOptions(client_id=KEY + "1")))
        # Who knows everything but this computer's key makes other secrets: another computer with the same request.
        own = secret(host)
        with host.db:
            host.db.execute("UPDATE invite_key SET key=?", (b"\0" * 32,))
        self.assertNotEqual(secret(host), own)
        self.assertEqual(len(own), 43)  # 256 bits, as the random ones have
        # Without an id every secret is random, as before.
        self.assertNotEqual(secret(host, o=InviteOptions()), secret(host, o=InviteOptions()))
        # The key goes nowhere but into its table.
        self.assertEqual(host.db.execute("SELECT count(*) FROM invite_key").fetchone()[0], 1)

    def test_an_invitation_that_is_over_stays_over(self):
        host, options = self.host(), InviteOptions(client_id=KEY + "0", expires_in=60)
        with patch.object(host, "notice"), patch.object(host.selection, "refresh"):
            one = host.invite("one", options, lan=True)
            self.assertEqual(host.invite("one", options, lan=True), one)
            now = time.time()
            with patch("wingsdesk.sharing.host.time.time", lambda: now + 61):
                with self.assertRaises(HTTPException) as refused:
                    host.preview(one["invite"])
                self.assertEqual(refused.exception.status_code, 410)
                two = host.invite("one", options, lan=True)
                self.assertNotEqual(two["invite"], one["invite"])
                self.assertEqual(host.preview(two["invite"])["channel"], "one")
                # A member is removed: every open invitation ends.
                with host.db:
                    host.db.execute("INSERT INTO members VALUES('m','" + host.rooms["one"] + "','Ben',x'00')")
                host.revoke("one", "m", cancel_invites=True)
                self.assertEqual(host.invites("one")["invites"], [])
                self.assertNotIn(host.invite("one", options, lan=True)["invite"], (one["invite"], two["invite"]))
            made = [one["invite"], two["invite"]]
            for days in (400, 800, 1200):  # and years later: each time another one
                with patch("wingsdesk.sharing.host.time.time", lambda: now + days * 86400):
                    made.append(host.invite("one", options, lan=True)["invite"])
            self.assertEqual(len(set(made)), 5)

    async def test_a_step_that_failed_is_done_by_the_repeat(self):
        jobs = JobStore(str(self.root / "jobs.json"))
        mark = once.mark("m", dict(client_id="k", title="A"))
        told = []

        async def make(fail=False):
            job = jobs.create("A", "job", "one", "Maya", request=mark)
            async with jobs.finishing(job) as done:
                if done is not None and "line" not in done:
                    if fail:
                        raise OSError("no space")
                    told.append(job["id"])
                    done.add("line")
            return job["id"]
        with self.assertRaises(OSError):
            await make(fail=True)
        jobs = JobStore(str(self.root / "jobs.json"))  # and the app was started again
        self.assertEqual(await asyncio.gather(make(), make(), make()), [1, 1, 1])
        self.assertEqual((told, len(jobs.list_all())), ([1], 1))

    def test_a_single_message_that_went_out_is_not_sent_again(self):
        rows = ScheduleStore(str(self.root / "s.json"))
        make = lambda at: rows.create("Hi", ["claude"], one_shot=True, send_at=at, request="r.w")  # noqa: E731
        at = time.time() + .2
        self.assertEqual(make(at)["id"], make(at)["id"])
        time.sleep(.3)
        [due] = rows.run_due()
        rows.sent(due)
        with self.assertRaisesRegex(ValueError, "look in the chat first"):
            make(at)
        self.assertEqual(rows.list_all(), [])

    def test_an_archived_rule_is_not_found(self):
        rules = RuleStore(str(self.root / "rules.json"))
        first = rules.propose("Be kind", "Maya", request="r.w")
        self.assertEqual(rules.propose("Be kind", "Maya", request="r.w")["id"], first["id"])
        with self.assertRaises(once.Reused):
            rules.propose("Be brief", "Maya", request="r.x")
        rules.shared_transition(first["id"], "delete")
        self.assertNotEqual(rules.propose("Be kind", "Maya", request="r.w")["id"], first["id"])

    async def test_a_host_with_an_older_version_gets_no_repeat(self):
        from collections import deque
        from wingsdesk.sharing.guest import Refused
        from wingsdesk.sharing.reads import Reads
        call = AsyncMock(side_effect=[ConnectionError, dict(result=dict(id=1)), dict(result=dict(id=2)), dict(result=dict(id=3))])
        member = Mock(member_id="m", status="live", doubt=None, once=False, unanswered=deque(), link=Mock(call=call), reads=Reads(Refused))
        send = lambda key: JoinedChannel(member).run("c", Actor("m", "Ben"), "POST", "jobs", dict(title="A", client_id=key))  # noqa: E731
        with self.assertRaises(ConnectionError):
            await send("one")
        member.status = "offline"
        for _ in range(2):  # away: said as away, never as sent
            with self.assertRaises(Offline):
                await send("one")
        member.status = "live"
        with self.assertRaises(HTTPException) as said:
            await send("one")
        self.assertEqual(said.exception.status_code, 409)
        self.assertIn("may have arrived", said.exception.detail)
        self.assertEqual(call.await_count, 1)
        self.assertEqual((await send("two"))["id"], 1, "the next click has a new id")
        self.assertFalse(member.unanswered)
        member.once = True
        self.assertEqual([(await send("three"))["id"] for _ in range(2)], [2, 3], "a new host gets both and decides")


if __name__ == "__main__":
    unittest.main()
