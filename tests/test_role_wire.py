"""What a teammate may do under each access level, between running programs: every call is an HTTP request to the teammate's own
app on 127.0.0.1, goes through the host's encrypted listener and is decided by the owner's app."""
import secrets
import time
import socket
import subprocess
import unittest
from urllib.error import HTTPError

from tests import test_system_wire as wire
from tests.loopback.sitecustomize import IN_USE
from tests.sharing_server import Door

USE, wait = wire.USE, wire.wait
RIGHTS = {
    "read": dict(read=True, create=False, modify=False, delete=False, review="before"),
    "edit": dict(read=True, create=True, modify=True, delete=False, review="end"),
    "full": dict(read=True, create=True, modify=True, delete=True, review="full"),
}


class RoleWire(wire.Wire):
    """Three apps: maya hosts and has the folder, ben asks, carol stands by."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        folder = cls.place = cls.maya.root / "shop"
        for words in (["init", "-q"], ["config", "user.name", "maya"], ["config", "user.email", "maya@example.org"]):
            cls.git(*words)
        for name in ("a.txt", "b.txt", "c.txt"):
            (folder / name).write_text("one\n")
        cls.git("add", "-A")
        cls.git("commit", "-qm", "first")

    @classmethod
    def git(cls, *words):
        return subprocess.run(["git", *words], cwd=cls.place, check=True, capture_output=True, text=True).stdout

    def status(self, app, op, **data):
        """-> (HTTP status, answer). `gone`: this app has no such open file, so nothing was done."""
        try:
            got = app.api("POST", USE + "/live/" + op, data)
            return 410 if got.get("gone") else 200, got
        except HTTPError as error:
            return error.code, error.read().decode()

    def now(self):
        """The open file's text and whether the discussion is closed, as maya's app has them."""
        got = self.maya.api("POST", USE + "/live/open", dict(channel="one", workspace=self.shop, owner="me", path="a.txt", client=secrets.token_hex(8)))
        return got["text"], next(i["done"] for i in got["feedback"] if i["id"] == self.note)

    def level(self, name):
        """maya gives ben exactly this, in her window."""
        rights = RIGHTS.get(name) and dict(RIGHTS[name], exceptions=[])
        self.maya.api("POST", USE + "/answer", dict(channel="one", workspace=self.shop, member=self.member, rights=rights,
                                                  **({"ack_full": True} if name == "full" else {})))

    def system(self):
        self.maya.api("POST", USE + "/answer", dict(channel="one", workspace=self.shop, member=self.member, rights=wire.FULL, ack_full=True,
                                                  system={"minutes": 0}, ack_system=True))

    def end(self, app=None, channel="one", member=None):
        (app or self.maya).api("POST", USE + "/system-end", dict(channel=channel, workspace=self.shop, member=member or self.member))

    def tries(self, app=None, key=None, doc=None):
        """What the teammate's app gets for each action: read, search, type, stage, commit, close maya's discussion."""
        app, key = app or self.ben, key or self.b
        at = dict(channel=key, workspace=self.shop, owner="owner")
        (self.place / "b.txt").write_text(secrets.token_hex(4) + "\n")
        self.git("reset", "-q")
        seen = lambda who, channel, force=True: self.status(who, "files", channel=channel, workspace=self.shop, owner="owner" if who is not self.maya else "me",
                                               folders=[{"folder": ""}], changes="", repo="", force=force)
        code, listed = seen(app, key)
        out = dict(list=code == 200, search=self.status(app, "search", **at, words="one", include="", exclude="")[0] == 200)
        client = secrets.token_hex(8)
        code, opened = self.status(app, "open", **at, path="a.txt", client=client)
        out["open"] = code == 200
        doc = opened["doc"] if code == 200 else doc
        version = opened["version"] if code == 200 else 0
        text = opened["text"] if code == 200 else "one\n"
        was, done = self.now()
        out["type"] = self.status(app, "push", channel=key, doc=doc, client=client, version=version, updates=[
            dict(id=secrets.token_hex(4), changes=[[0, "x"], len(text)])])[0] == 200
        out["close"] = self.status(app, "feedback", channel=key, doc=doc, client=client, do="done", id=self.note)[0] == 200
        self.assertEqual((self.now()[0] != was, self.now()[1] != done), (out["type"], out["close"]), "what maya has is what the answers say")
        if out["close"]:
            self.status(self.maya, "feedback", channel="one", doc=self.hers["doc"], client=self.window, do="open", id=self.note)
        self.said = {}
        for action in ("stage", "commit"):
            if action == "commit":
                self.git("add", "b.txt")
            for n in range(40):
                code, listed = seen(app, key, not n)  # asked once; then until Git has answered (pending), as the page does
                if code != 200:  # who may not look sends the owner's own state, so that the action itself must refuse
                    listed = seen(self.maya, "one", not n)[1]
                before = self.git("rev-parse", "HEAD")
                status, answer = self.status(app, "index", **at, repo="", action=action, paths=["b.txt"], message="by ben" if action == "commit" else "",
                                          state=(listed.get("changed") or {}).get("tag", ""))
                if status != 409:
                    break
                time.sleep(.2)
            out[action] = status == 200
            self.said[action] = status, answer
            self.assertEqual(out[action] and action == "commit", self.git("rev-parse", "HEAD") != before, action)
        return [name for name, ok in out.items() if ok]

    def test_each_level_over_http(self):
        client = self.window = secrets.token_hex(8)
        hers = self.hers = self.maya.api("POST", USE + "/live/open", dict(channel="one", workspace=self.shop, owner="me", path="a.txt", client=client))
        self.note = self.maya.api("POST", USE + "/live/feedback", dict(channel="one", doc=hers["doc"], client=client, do="add", text="look"))["id"]
        look, edits = ["list", "search", "open"], ["list", "search", "open", "type", "stage"]
        everything = {*edits, "close", "commit"}
        self.assertEqual(self.tries(doc=hers["doc"]), [], "no access")
        for name, may in (("read", look), ("edit", edits), ("full", edits)):
            self.level(name)
            self.assertEqual(self.tries(doc=hers["doc"]), may, (name, self.said))
        self.system()
        self.assertEqual(set(self.tries()), everything, "Full system access")
        self.assertIn("by ben", self.git("log", "-1", "--format=%s"))
        self.assertIn("maya", self.git("log", "-1", "--format=%an"))
        self.assertEqual(self.tries(self.carol, self.c, hers["doc"]), [], "carol, while ben holds it")
        self.level("edit")
        self.assertEqual(self.tries(), edits, "lowered while it ran")
        self.system()
        self.end()
        self.assertFalse({"close", "commit"} & set(self.tries(doc=hers["doc"])), "ended")
        self.level("none")
        self.assertEqual(self.tries(doc=hers["doc"]), [], "taken back")

    def test_a_job_over_http(self):
        """The words of the holder in a job wake maya's agent, those of carol and of ben's agent do not."""
        job = self.maya.api("POST", "/api/channel-work/one/jobs", {"title": "Orders", "status": "open"})["id"]
        queue = self.maya.data / f"{self.maya.name}_queue.jsonl"
        lines = lambda: len(queue.read_text().splitlines()) if queue.exists() else 0

        def wakes(app, key, headers=None):
            before = lines()
            try:
                app.api("POST", f"/api/channel-work/{key}/jobs/{job}/messages", {"text": f"@Maya/{self.maya.name} go on"}, headers)
            except HTTPError:
                return False
            try:
                return wait(lambda: lines() > before, "woken", seconds=4, pause=.2)
            except AssertionError:
                return False
        wait(lambda: any(j["id"] == job for j in self.ben.api("GET", f"/api/channel-work/{self.b}/jobs")), "ben sees the job")
        self.assertFalse(wakes(self.ben, self.b), "before")
        self.system()
        self.assertTrue(wakes(self.ben, self.b), "the holder")
        self.assertFalse(wakes(self.carol, self.c), "carol")
        self.end()
        self.assertFalse(wakes(self.ben, self.b), "ended")

    def test_no_server_of_a_test_is_on_the_network(self):
        pids = {str(app.process.pid) for app in (self.maya, self.ben, self.carol)}
        rows = subprocess.run(["ss", "-ltnpH"], capture_output=True, text=True, check=True).stdout.splitlines()
        mine = [line.split()[3].rsplit(":", 1) for line in rows if any(f"pid={p}," in line for p in pids)]
        self.assertGreaterEqual(len(mine), 10)  # the page, two tools ports for each, and maya's listener
        for host, port in mine:
            self.assertEqual(host, "127.0.0.1")
            self.assertNotIn(int(port), IN_USE)
        self.assertEqual(Door(self.maya.api("POST", "/api/sharing/one/invites", {})["invite"]).ip, "127.0.0.1")
        with socket.socket() as s, self.assertRaisesRegex(RuntimeError, "WD_TEST_LAN"):
            s.bind(("0.0.0.0", 0))
        for port in IN_USE:
            with socket.socket() as s, self.assertRaises(OSError):
                s.bind(("127.0.0.1", port))


for name in [n for n in dir(wire.Wire) if n.startswith("test")]:  # only its tools are used here
    setattr(RoleWire, name, None)


if __name__ == "__main__":
    unittest.main()
