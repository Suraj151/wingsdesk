"""MC9's exploit tests for one own workspace in many channels (OwnLinks), kept with MC4's access checks."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk.server import state, workspace_files, workspace_status
from wingsdesk.server import workspaces as ws
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.workspace_gate import Gate


class OwnLinks(unittest.TestCase):
    """One folder of the owner in #a and #b. ben is a member. Every grant belongs to one channel's link."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        top = Path(self.tmp.name).resolve()
        self.project = top / "shop"
        self.project.mkdir()
        (self.project / "a.txt").write_text("one apple\n")
        (top / "data").mkdir()
        self.config = {"server": {"data_dir": str(top / "data")}}
        for name, value in dict(config=self.config, sharing=None, room_settings={"channels": ["a", "b", "c"]}).items():
            p = patch.object(state, name, value, create=True)
            p.start()
            self.addCleanup(p.stop)
        self.data = ws.directory(self.config)
        self.gate = Gate(self.data)
        made = asyncio.run(ws.create("a", "shop", ws.pick(self.data, self.project)["pick"]))
        self.a = made["link_id"]
        self.own = ws.local(self.config, "a")[0]["own_id"]
        self.assertTrue(self.own, "an own folder gets an own id")
        asyncio.run(ws.tag(self.own, "b"))
        self.b = next(r["link_id"] for r in ws.local(self.config, "b"))
        self.assertNotEqual(self.a, self.b)

    READ = dict(read=True, create=False, modify=False, delete=False, review="before", exceptions=[])

    def test_a_grant_in_a_never_counts_in_b(self):
        self.gate.grant(self.a, "ben", self.READ)
        self.assertTrue(self.gate.may(self.a, "ben")["read"])
        self.assertFalse(self.gate.may(self.b, "ben")["read"])
        with self.assertRaises(ChangesError):
            self.gate.read(self.b, "ben", "a.txt")

    def test_untag_ends_the_grants_and_tagging_again_does_not_bring_them_back(self):
        self.gate.grant(self.b, "ben", self.READ)
        ws.untag(self.own, "b")
        self.assertFalse(self.gate.may(self.b, "ben")["read"])
        asyncio.run(ws.tag(self.own, "b"))
        self.assertEqual(next(r["link_id"] for r in ws.local(self.config, "b")), self.b, "the same link comes back, with history")
        self.assertFalse(self.gate.may(self.b, "ben")["read"], "re-tag restored an old grant")
        self.assertTrue(self.gate.may(self.a, "ben")["read"] is False)

    def test_a_grant_that_arrives_after_untag_is_refused_and_never_wakes_up_on_retag(self):
        """The owner clicks Allow in #b (Access.answer resolved the link already) while #b is untagged."""
        ws.untag(self.own, "b")
        try:
            self.gate.grant(self.b, "ben", self.READ)
        except ChangesError:
            pass
        asyncio.run(ws.tag(self.own, "b"))
        self.assertFalse(self.gate.may(self.b, "ben")["read"], "a grant saved on the off link came back with the re-tag")

    def test_nothing_goes_through_an_untagged_link_not_even_for_the_owner_or_the_owners_agent(self):
        """Owner rule #4047: owner and owner's agents have default rights in every channel the workspace is TAGGED in.
        A token kept by a window, an agent request in flight or a review card of #b must give nothing after untag."""
        ws.untag(self.own, "b")
        with self.assertRaises(ChangesError):
            ws.root(self.config, self.b)
        for name, work in dict(read=lambda: self.gate.read(self.b, None, "a.txt"),
                               files=lambda: self.gate.files(self.b, None, ""),
                               search=lambda: self.gate.search(self.b, None, "apple"),
                               find=lambda: self.gate.find(self.b, None, "a.t"),
                               live_open=lambda: self.gate.live_open(self.b, None, "a.txt"),
                               kept=lambda: self.gate.kept(self.b, None, "a.txt")).items():
            with self.subTest(name), self.assertRaises(ChangesError, msg=f"{name} through the untagged #b link still works"):
                work()

    def test_a_search_that_runs_while_the_tag_is_taken_off_returns_nothing(self):
        real = workspace_files.Tree.everything
        for who in ("ben", None):
            with self.subTest(who=who):
                asyncio.run(ws.tag(self.own, "b"))
                if who:
                    self.gate.grant(self.b, who, self.READ)

                def everything(tree, *args, **kw):
                    ws.untag(self.own, "b")  # the owner takes #b off while the names are read
                    yield from real(tree, *args, **kw)
                with patch.object(workspace_files.Tree, "everything", everything):
                    for work in (lambda: self.gate.search(self.b, who, "apple"), lambda: self.gate.find(self.b, who, "a.t")):
                        self.gate.changed_folder(self.project)  # a real run, not a shared answer from before (Gate.once)
                        try:
                            got = work()
                        except ChangesError:
                            continue
                        finally:
                            asyncio.run(ws.tag(self.own, "b"))
                            if who:
                                self.gate.grant(self.b, who, self.READ)
                        self.fail(f"{who or 'owner'}: a result came back after #b was untagged: {got}")

    def test_the_changes_list_read_while_the_tag_is_taken_off_returns_nothing(self):
        from tests.submodule_fixture import git
        git(self.project, "init", "-q")
        git(self.project, "add", "-A")
        git(self.project, "commit", "-qm", "one")
        (self.project / "a.txt").write_text("two\n")
        self.gate.grant(self.b, "ben", self.READ)
        real = workspace_status.read

        def read(*args, **kw):
            ws.untag(self.own, "b")
            return real(*args, **kw)
        with patch.object(workspace_status, "read", read):
            with self.assertRaises(ChangesError, msg="changed files of #b came back after the grant ended"):
                self.gate.changed_files(self.b, "ben", "")

    def test_the_new_endpoints_need_the_owners_window(self):
        from wingsdesk.server.routes import overview, sharing
        own = [r for r in overview.routes.routes if getattr(r, "path", "").startswith("/api/workspaces/own")]
        self.assertGreaterEqual(len(own), 3)
        for route in own:
            calls = {d.call for d in route.dependant.dependencies}
            self.assertIn(sharing.owner_window, calls, route.path)

    def test_an_untagged_name_is_not_offered_to_agents_of_that_channel(self):
        ws.untag(self.own, "b")
        self.assertNotIn("shop", ws.local_prompt_names(self.config, "b"))


# --- live fan-out (mc2) through the real untag path (mc1) -----------------------------------------------------------
from contextlib import closing as _closing


def _many_channels():
    import importlib.util, sys
    if "tests.test_workspace_many_channels_live" in sys.modules:
        return sys.modules["tests.test_workspace_many_channels_live"]
    try:
        return importlib.import_module("tests.test_workspace_many_channels_live")
    except ImportError:
        raise unittest.SkipTest("mc2's harness tests/test_workspace_many_channels_live.py is not here")


if __name__ == "__main__":
    unittest.main()
