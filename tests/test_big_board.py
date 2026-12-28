"""A team's board with much work in it: members still see it."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.own_channels import TMP, App, wait


class BigBoard(unittest.TestCase):
    def test_a_member_sees_a_board_with_long_jobs_and_threads(self):
        tmp = Path(tempfile.mkdtemp(prefix="board-", dir=TMP)).resolve()
        self.addCleanup(subprocess.run, ["rm", "-rf", "--", str(tmp)])
        maya, ben = App(tmp / "maya"), App(tmp / "ben", "Ben", channels=("general",))
        self.addCleanup(maya.stop)
        self.addCleanup(ben.stop)
        code = maya.ok("POST", "/api/sharing/three/invites", {"uses": 1})["invite"]
        key = ben.ok("POST", "/api/shared/join", {"invite": code, "name": "Ben"})["channel"]["key"]
        wait(lambda: next(c for c in ben.ok("GET", "/api/shared")["channels"] if c["key"] == key)["status"] == "live", "Ben is connected", 60)
        for n in range(6):
            job = maya.ok("POST", "/api/channel-work/three/jobs", dict(title=f"job {n}", body="short"))["id"]
            for m in range(20):
                maya.ok("POST", f"/api/channel-work/three/jobs/{job}/messages", dict(text=f"{m} " + "report " * 7000))
            status, board = ben.call("GET", f"/api/channel-work/{key}")
            self.assertEqual((n, status, len(board.get("jobs", []))), (n, 200, n + 1), str(board)[:200])
            self.assertEqual(len(ben.ok("GET", f"/api/channel-work/{key}/jobs/{job}/messages")), 20)


if __name__ == "__main__":
    unittest.main()
