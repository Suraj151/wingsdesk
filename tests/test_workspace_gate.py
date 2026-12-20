from pathlib import Path
import os
import subprocess
import tempfile
import unittest

from wingsdesk.server import workspaces
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_gate import Gate, version


def change(path="app.py", old="before\n", new="after\n"):
    return dict(path=path, version=version(old), text=new or "",
                op="create" if old is None else "delete" if new is None else "modify")


class GateTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = self.base / "data"
        self.root = self.base / "shop"
        self.root.mkdir()
        self.file = self.root / "app.py"
        self.file.write_text("before\n")
        self.g = Gate(self.data)
        row = workspaces.local({"server":{"data_dir":str(self.data)}}, "alpha", "shop")[0]
        self.link = row["link_id"]
        workspaces.link(self.data, self.link, self.root)
        self.a = self.link, "ben"

    def grant(self, **kw):
        return self.g.grant(*self.a, dict(read=True, modify=True, review="end") | kw)

    def test_read_and_revoke(self):
        with self.assertRaises(ChangesError):
            self.g.files(*self.a)
        self.grant(modify=False, review="before")
        with self.assertRaisesRegex(ChangesError, "only read"):  # read only: not even a suggestion
            self.g.submit(*self.a,[change()])
        self.assertEqual(self.g.files(*self.a), [dict(path="app.py", size=7)])
        self.assertEqual(self.g.read(*self.a,"app.py")["version"], version("before\n"))
        with self.assertRaises(ChangesError):
            self.g.read(self.link,"other","app.py")
        self.grant(review="before")
        pending = self.g.submit(*self.a,[change()])
        self.assertEqual(pending["status"], "pending")
        self.assertEqual(self.file.read_text(),"before\n")
        self.g.revoke(*self.a)
        with self.assertRaises(ChangesError):
            self.g.read(*self.a,"app.py")
        with self.assertRaises(ChangesError):
            self.g.decide(self.link,pending["id"],["app.py"])

    def test_suggestion_in_transit_cannot_become_a_direct_write(self):
        self.grant(review="before")
        suggestion = dict(change(), expected_review="before")
        self.grant(review="end")
        with self.assertRaisesRegex(ChangesError, "Permissions changed"):
            self.g.submit(*self.a, [suggestion])
        self.assertEqual(self.file.read_text(), "before\n")
        self.assertEqual(self.g.submit(*self.a, [dict(change(), expected_review="end")])["status"], "applied")

    def test_warning(self):
        for ack in (False, "true", 1):
            with self.assertRaises(ChangesError):
                self.g.grant(*self.a,dict(review="full"),ack)
        with self.assertRaises(ChangesError):
            self.grant(create=True,delete=True)
        self.g.grant(*self.a,dict(review="full"),True)
        result = self.g.submit(*self.a,[change(new=None),change("new",None,"created")],agent="claude")
        self.assertFalse(self.file.exists())
        self.assertEqual(self.g.view(self.link)["history"][0]["agent"],"claude")
        self.g.undo(self.link,result["id"])
        self.assertEqual(self.file.read_text(),"before\n")
        self.assertFalse((self.root/"new").exists())

    def test_pending_selection(self):
        with self.assertRaises(ChangesError):  # nothing was allowed yet
            self.g.submit(*self.a,[change()])
        self.grant(create=True, review="before")
        r = self.g.submit(*self.a,[change(),change("new",None,"hello")])
        self.assertIn("+after",self.g.view(self.link)["requests"][0]["files"][0]["diff"])
        self.g.decide(self.link,r["id"],["app.py"],"only first")
        self.assertEqual(self.file.read_text(),"after\n")
        self.assertFalse((self.root/"new").exists())
        with self.assertRaises(ChangesError):
            self.g.decide(self.link,r["id"],["new"])

    def test_review(self):
        self.grant(create=True)
        self.g.submit(*self.a,[change(),change("new",None,"hello")])
        first = self.g.review(*self.a)
        self.g.submit(*self.a,[change(old="after\n",new="third\n")])
        with self.assertRaises(ChangesError):
            self.g.close_review(*self.a,[],["app.py"],first["revision"])
        r = self.g.review(*self.a)
        self.assertIn("-before",r["files"][0]["diff"])
        self.assertIn("+third",r["files"][0]["diff"])
        self.g.close_review(*self.a,["new"],["app.py"],r["revision"])
        self.assertEqual(self.file.read_text(),"before\n")
        self.assertEqual((self.root/"new").read_text(),"hello")
        self.assertFalse(self.g.review(*self.a)["files"])

    def test_stale(self):
        self.grant()
        r = self.g.submit(*self.a,[change()])
        self.file.write_text("mine")
        self.assertTrue(self.g.review(*self.a)["files"][0]["conflict"])
        with self.assertRaises(ChangesError):
            self.g.undo(self.link,r["id"])
        self.assertEqual(self.file.read_text(),"mine")

    def test_relink(self):
        self.grant(review="before")
        r = self.g.submit(*self.a,[change()])
        workspaces.link(self.data,self.link,None)
        workspaces.link(self.data,self.link,self.root)
        self.assertFalse(self.g.view(self.link)["grants"])
        with self.assertRaises(ChangesError):
            self.g.decide(self.link,r["id"],["app.py"])

    def test_private(self):
        subprocess.run(["git","init","-q"],cwd=self.root,check=True)
        (self.root/".gitignore").write_text("local.txt\n")
        for name in (".env","project.key","local.txt"):
            (self.root/name).write_text("private")
        self.g.grant(*self.a,dict(review="full"),True)
        self.assertEqual([f["path"] for f in self.g.files(*self.a)],["app.py"])
        for path in (".git/config",".env","project.key","local.txt"):
            with self.assertRaises(ChangesError):
                self.g.read(*self.a,path)
        self.grant(exceptions=["local.txt"])
        self.assertEqual(self.g.read(*self.a,"local.txt")["text"],"private")

    def test_paths(self):
        self.grant()
        outside = self.base / "elsewhere"
        outside.write_text("before\n")
        (self.root/"shortcut").symlink_to(outside)
        (self.root/"other").symlink_to(self.base)
        os.link(outside,self.root/"alias")
        for path in ("shortcut","other/elsewhere","alias","../elsewhere",str(outside),"a/../app.py"):
            with self.assertRaises(ChangesError):
                self.g.submit(*self.a,[change(path)])
        self.assertEqual(outside.read_text(),"before\n")
