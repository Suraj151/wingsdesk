"""A job keeps all of its text. It was cut at 1000 characters without a word. What does not fit at all is refused with words."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.own_channels import TMP, App, wait
from tests.page_socket import Agent
from wingsdesk.message_limits import MESSAGE_CHARS as MOST

SIZES = (1, 999, 1000, 1001, 5000, MOST)


def text(size, letter="a"):
    return (letter + " word " * (size // 6 + 1))[:size - 1] + "Z" if size > 1 else "Z"


class WholeText(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="job-", dir=TMP)).resolve()
        cls.addClassCleanup(subprocess.run, ["rm", "-rf", "--", str(cls.tmp)])
        cls.app = App(cls.tmp / "maya")
        cls.addClassCleanup(cls.app.stop)
        cls.ben = App(cls.tmp / "ben", "Ben", channels=("general",))
        cls.addClassCleanup(cls.ben.stop)
        code = cls.app.ok("POST", "/api/sharing/three/invites", {"uses": 1})["invite"]
        cls.key = cls.ben.ok("POST", "/api/shared/join", {"invite": code, "name": "Ben"})["channel"]["key"]
        cls.connected()
        cls.agent = Agent(cls.app)

    @classmethod
    def connected(cls):
        wait(lambda: cls.ben.call("GET", f"/api/channel-work/{cls.key}")[0] == 200, "Ben is connected", 90)

    def ways(self):
        ok, call = self.app.ok, self.app.call
        form = lambda channel: lambda body, title: call("POST", "/api/jobs", dict(title=title, body=body, channel=channel, created_by="Maya"))
        shared = lambda app, channel: lambda body, title: app.call("POST", f"/api/channel-work/{channel}/jobs", dict(title=title, body=body))

        def proposed(body, title):
            said = self.agent.call("chat_propose_job", title=title, body=body, channel="one")
            if said.startswith("Error"):
                return 400, {"error": said}
            card = [m for m in ok("GET", "/api/messages?channel=one&limit=50") if m["type"] == "job_proposal"][-1]
            self.assertEqual(card["metadata"]["body"], body)
            return call("POST", "/api/jobs", dict(title=title, body=card["metadata"]["body"], channel="one", created_by="claude", anchor_msg_id=card["id"]))
        return {"form": form("one"), "agent's proposal": proposed, "shared channel, its host": shared(self.app, "three"), "shared channel, a member": shared(self.ben, self.key)}

    def test_every_way_and_size(self):
        for way, make in self.ways().items():
            for letter in ("a", "ä", "😀"):
                for size in SIZES:
                    with self.subTest(way, size=size, letter=letter):
                        body = text(size, letter)
                        code, job = make(body, f"{size}")
                        self.assertEqual((code, len(job.get("body") or ""), job.get("body") == body), (200, size, True))
            code, answer = make(text(MOST + 1), "too long")
            self.assertGreaterEqual(code, 400, way)
            self.assertIn("65,537", str(answer), way)

    def test_a_member_reads_all_of_them(self):
        """Many long ones at once: the member's page gets the whole board."""
        for n in range(20):
            self.app.ok("POST", "/api/channel-work/three/jobs", dict(title=f"board {n}", body=text(MOST, "ä")))
        board = self.ben.ok("GET", f"/api/channel-work/{self.key}")
        self.assertEqual(sum(j["title"].startswith("board ") and len(j["body"]) == MOST for j in board["jobs"]), 20)

    def test_after_a_restart(self):
        body = text(5000, "b")
        job = self.app.ok("POST", "/api/jobs", dict(title="again", body=body, channel="one", created_by="Maya"))["id"]
        self.app.stop()
        self.app.start()
        self.assertEqual(next(j["body"] for j in self.app.ok("GET", "/api/jobs") if j["id"] == job), body)
        type(self).agent = Agent(self.app)
        self.connected()


if __name__ == "__main__":
    unittest.main()
