"""Changed files follows repository boundaries without changing the Git index."""
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from wingsdesk.server import workspaces, workspace_status
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_gate import Gate
if __package__:
    from .submodule_fixture import git, nested
else:
    from submodule_fixture import git, nested

FW = "apps/firmware"
SENSOR = FW + "/vendor/sensor"


@unittest.skipUnless(os.name == "posix", "workspace folders require POSIX")
class ScopedChanges(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = nested(base)
        data = base / "data"
        data.mkdir()
        self.gate = Gate(data)
        self.link = workspaces.local({"server": {"data_dir": str(data)}}, "launch", "shop")[0]["link_id"]
        workspaces.link(data, self.link, self.root)
        self.gate.grant(self.link, "ben", dict(read=True, review="before"))
        self.enterContext(patch.object(workspace_status, "WAIT", 30))

    def changes(self, repo="", tag=""):
        return self.gate.changed(self.link, "ben", known=tag, repo=repo)

    def test_nested_and_back(self):
        parent = self.changes()
        self.assertEqual(parent["repo_path"], "")
        self.assertEqual({r["path"] for r in parent["files"]}, {FW, "same.txt"})
        child = self.changes(FW + "/src", parent["tag"])
        self.assertEqual((child["repo_path"], child["repo_kind"]), (FW, "submodule"))
        self.assertEqual(self.changes(FW, child["tag"]), dict(tag=child["tag"], same=True))
        inner = self.changes(SENSOR, child["tag"])
        self.assertEqual(inner["repo_path"], SENSOR)
        self.assertEqual([r["path"] for r in inner["files"]], [SENSOR + "/same.txt"])
        self.assertEqual(self.changes("", inner["tag"])["files"], parent["files"])

    def test_mixed_index_rename_deleted_and_new(self):
        fw = self.root / FW
        before = git(fw, "diff", "--cached")
        rows = self.changes(FW)["files"]
        by = {r["path"]: r for r in rows}
        self.assertEqual(len(rows), len(by))
        self.assertTrue(all(path.startswith(FW + "/") for path in by))
        for path, staged, unstaged in [
            ("same.txt", "modified", "modified"), ("delete.txt", None, "deleted"),
            ("remove.txt", "deleted", None), ("fresh.txt", None, "added"),
            ("old name.txt", "deleted", None), ("new name.txt", "added", None),
        ]:
            row = by[FW + "/" + path]
            self.assertEqual((row.get("staged"), row.get("unstaged")), (staged, unstaged), path)
        self.assertEqual(git(fw, "diff", "--cached"), before)

    def test_read_only_then_revoked(self):
        response = self.changes(FW)
        self.assertTrue(response["files"])
        self.assertNotIn(".env", str(response))
        self.assertNotIn("ignored.txt", str(response))
        self.gate.revoke(self.link, "ben")
        for repo in ("", FW, SENSOR):
            with self.assertRaisesRegex(ChangesError, "Read access"):
                self.changes(repo, response["tag"])

    def test_large_repository(self):
        fw = self.root / FW
        for i in range(4000):
            (fw / f"bulk-{i:04}.txt").write_text("x")
        start = time.monotonic()
        result = self.changes(FW)
        rows = result["files"]
        print("4,000 new files:", len(rows), "shown in", round(time.monotonic()-start, 3), "seconds")
        self.assertGreaterEqual(len(rows), min(4000, workspace_status.LIMIT) - 2)
        self.assertTrue(result["cut"] or len(rows) >= 4000)
        self.assertTrue(all(r["path"].startswith(FW + "/") for r in rows))
        self.assertEqual(self.changes(SENSOR)["repo_path"], SENSOR)
