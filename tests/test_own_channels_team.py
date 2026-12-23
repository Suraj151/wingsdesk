"""One own workspace in many channels, with team channels: two real apps, Maya's and Ben's, on this computer.

Maya hosts #two (and #three); Ben joins them. Each test names the worker whose part it needs (see own_channels.py).
OLD_WINGSDESK: the folder of the version before (default ~/t4work/wd-mc-base) for the older-peer tests.
Run: python -m unittest tests.test_own_channels_team
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from tests.own_channels import RIGHTS, TMP, App, Case, Events, needs, wait

OLD = Path(os.environ.get("OLD_WINGSDESK") or Path.home() / "t4work/wd-mc-base")


class Team(Case):
    def setUp(self):
        super().setUp()
        self.ben = App(self.tmp / "ben", "Ben", channels=("general", "mine"))
        self.addCleanup(self.ben.stop)

    def join(self, channel="two", host=None, guest=None):
        """Ben joins Maya's #channel. Returns (Ben's key for it, Ben's member ID at Maya)."""
        host, guest = host or self.app, guest or self.ben
        code = host.ok("POST", f"/api/sharing/{channel}/invites", {"uses": 1})["invite"]
        got = guest.ok("POST", "/api/shared/join", {"invite": code, "name": guest.name})["channel"]
        key = got["key"]
        wait(lambda: next(c for c in guest.ok("GET", "/api/shared")["channels"] if c["key"] == key)["status"] == "live", "Ben is connected", 60)
        return key, got["me"]["member_id"]

    @needs("MC1", "MC3")
    def test_07_hosted_channel_guests_see_it_and_grants_are_per_room(self):
        _, own = self.made("one")
        two, ben_id = self.join("two")
        three, ben_three = self.join("three")
        self.tagged(own, ["one", "two", "three"])
        kinds = {c["channel"]: c["kind"] for c in self.app.own_row(own)["channels"]}
        self.assertEqual(kinds, {"one": "private", "two": "hosted", "three": "hosted"})
        for key in (two, three):
            seen = wait(lambda: next((r for r in self.ben.rows(key) if r["name"] == "shop"), None), f"Ben sees shop in {key}")
            self.assertFalse(seen["linked"], "Ben has no folder of it")
            self.assertFalse(seen.get("can_tag"), "only its owner tags it")
            self.assertNotIn("one", json.dumps(seen.get("channels") or []), "Maya's private channels stay private")
            self.assertNotIn(str(self.shop), json.dumps(self.ben.rows(key)))
        links = {c: self.app.row(c, "shop")["link_id"] for c in ("two", "three")}
        gate = self.gate()
        gate.grant(links["two"], ben_id, RIGHTS)
        self.assertTrue(gate.may(links["two"], ben_id)["read"])
        self.assertFalse(gate.may(links["three"], ben_three)["read"], "a grant in #two does not open #three")
        # Untag #three: Ben no longer sees it there, still in #two.
        self.tagged(own, ["one", "two"])
        wait(lambda: not [r for r in self.ben.rows(three) if r["name"] == "shop"], "gone from #three for Ben")
        self.assertTrue([r for r in self.ben.rows(two) if r["name"] == "shop"])
        self.assertTrue(gate.may(links["two"], ben_id)["read"], "#two's grant is untouched")

    @needs("MC1", "MC3")
    def test_08_joined_channel_and_the_host_away(self):
        notes = self.project("notes")
        self.ben.make("mine", "notes", notes)
        own = self.ben.row("mine", "notes")["own_id"]
        key, ben_id = self.join("two")
        status, got = self.ben.tag(own, ["mine", key])
        self.assertEqual(status, 200, got)
        self.assertEqual(got["problems"], [])
        kinds = {c["channel"]: c["kind"] for c in self.ben.own_row(own)["channels"]}
        self.assertEqual(kinds, {"mine": "private", key: "joined"})
        at_maya = wait(lambda: next((r for r in self.app.rows("two") if r["name"] == "notes"), None), "Maya's #two lists notes")
        self.assertIn(ben_id, at_maya["copies"], "Ben's copy")
        self.assertFalse(at_maya.get("can_tag"), "Maya cannot tag Ben's workspace")
        self.assertTrue(self.ben.row(key, "notes")["linked"], "in the joined channel Ben's own folder is linked")
        self.assertEqual(self.ben.row(key, "notes")["own_id"], own)
        # The host is away: the private part still works, the joined one says why, and nothing hangs.
        self.app.stop()
        self.ben.ok("GET", "/api/workspaces/own")
        status, got = self.ben.tag(own, ["mine"])
        self.assertIn(status, (200, 409), got)
        if status == 200:
            self.assertEqual([p["channel"] for p in got["problems"]], [key], got)
        else:
            self.assertIn("host", json.dumps(got).lower())
        self.assertLessEqual(len([r for r in self.ben.elsewhere("general") if r.get("own_id") == own]), 1, "All workspaces answers, once")
        self.app.start()
        wait(lambda: next(c for c in self.ben.ok("GET", "/api/shared")["channels"] if c["key"] == key)["status"] == "live", "back", 60)
        self.assertEqual(self.ben.tag(own, ["mine"])[0], 200, "after the host is back the untag goes through")
        wait(lambda: not [r for r in self.app.rows("two") if r["name"] == "notes"], "and Maya's #two no longer lists notes")
        self.assertEqual(self.ben.tag(own, ["mine", key])[0], 200)
        wait(lambda: [r for r in self.app.rows("two") if r["name"] == "notes"], "re-tag: listed again, the same copy")

    @needs("MC1", "MC2", "MC3")
    def test_10b_member_typing_is_kept_when_the_owner_untags(self):
        """Ben edits Maya's file through #two; Maya untags #two: Ben's typing is kept, Ben is told the access was removed."""
        _, own = self.made("one")
        two, ben_id = self.join("two")
        self.tagged(own, ["one", "two"])
        link = self.app.row("two", "shop")["link_id"]
        self.gate().grant(link, ben_id, RIGHTS)
        key = wait(lambda: next(r for r in self.ben.rows(two) if r["name"] == "shop")["id"], "Ben sees shop")
        maya_id = "owner"
        events = Events(self.ben)
        self.addCleanup(events.close)
        status, got = self.ben.call("POST", "/api/workspace-use/live/open", dict(channel=two, workspace=key, owner=maya_id, path="src/main.py", client="benwindow"))
        self.assertEqual(status, 200, got)
        size = len(got["text"].encode("utf-16-le")) // 2
        status, pushed = self.ben.call("POST", "/api/workspace-use/live/push", dict(channel=two, doc=got["doc"], client="benwindow", version=got["version"],
                                       updates=[dict(id="benwindow0001", changes=[[0, "BEN TYPED "], size])]))
        self.assertEqual(status, 200, pushed)
        self.tagged(own, ["one"])
        wait(lambda: "BEN TYPED " in (self.shop / "src/main.py").read_text(), "Ben's typing is saved in Maya's file")
        wait(lambda: any("removed" in json.dumps(e).lower() or e.get("type") == "workspace-access-removed" for e in events.seen
                         if two in json.dumps(e)), "Ben's window says the access was removed", 30)

    @needs("MC1", "MC3")
    def test_11b_folder_move_tells_members_of_every_channel(self):
        """Maya moves the folder: Ben's grants in #two and #three end, and each channel gets its own 'moved' letter."""
        _, own = self.made("one")
        two, ben_two = self.join("two")
        three, ben_three = self.join("three")
        self.tagged(own, ["one", "two", "three"])
        gate = self.gate()
        links = {c: self.app.row(c, "shop")["link_id"] for c in ("two", "three")}
        gate.grant(links["two"], ben_two, RIGHTS)
        gate.grant(links["three"], ben_three, RIGHTS)
        events = Events(self.app)
        self.addCleanup(events.close)
        status, got = self.app.call("PUT", f"/api/workspaces/own/{own}/link", {"folder": self.app.pick(self.project("moved"))})
        self.assertEqual(status, 200, got)
        for channel, member in (("two", ben_two), ("three", ben_three)):
            self.assertFalse(gate.may(links[channel], member)["read"], channel)
        for channel in ("two", "three"):
            self.app.ok("GET", f"/api/workspace-use?channel={channel}")  # the panel opens: letters go out at the next look
            wait(lambda: events.of("workspace_access", channel=channel), f"#{channel} gets its 'moved' letter", 30)

    @needs("MC1", "MC3")
    def test_15e_name_taken_by_a_member_in_a_team_channel(self):
        """Ben already has a workspace called shop in #two: Maya's tag of #two is a problem in words, #three is tagged."""
        _, own = self.made("one")
        two, _ = self.join("two")
        self.ben.make(two, "shop", self.project("bens-shop"))
        status, got = self.app.tag(own, ["one", "two", "three"])
        self.assertIn(status, (200, 409), got)
        problems = {p["channel"]: p["error"] for p in got.get("problems") or []}
        active = sorted(c["channel"] for c in self.app.own_row(own)["channels"] if not c.get("off"))
        self.assertIn("three", active, "the other channels are tagged anyway")
        self.assertEqual(len([r for r in self.app.rows("two") if r["name"].casefold() == "shop"]), 1, "never two shops in #two")
        if "two" in problems:
            self.assertRegex(problems["two"], "(?i)name|already", "says why")
            self.assertNotIn("two", active)
        else:  # the same name in a team channel is the same workspace (as when creating): Maya's folder is her copy of it
            self.assertIn("two", active)
            row = self.app.row("two", "shop")
            self.assertTrue(row["linked"])
            self.assertEqual(row["own_id"], own)
            bens = next(r for r in self.ben.rows(two) if r["name"].casefold() == "shop")
            self.assertEqual((bens["linked"], bens["folder"]), (True, "bens-shop"), "Ben keeps his own folder")
            self.assertEqual(row["folder"], "shop", "and Maya hers")


class OlderPeer(Case):
    """One of the two runs the version before (OLD_WINGSDESK)."""

    def setUp(self):
        if not (OLD / "run.py").exists():
            self.skipTest("no older version at " + str(OLD))
        super().setUp()

    join = Team.join

    @needs("MC1", "MC3")
    def test_14b_older_guest_sees_a_tagged_workspace_like_any_other(self):
        old = App(self.tmp / "old", "Ben", channels=("general",), code=OLD)
        self.addCleanup(old.stop)
        _, own = self.made("one")
        key, _ = self.join("two", guest=old)
        self.tagged(own, ["one", "two"])
        row = wait(lambda: next((r for r in old.rows(key) if r["name"] == "shop"), None), "the older app lists shop")
        self.assertFalse(row["linked"])
        self.tagged(own, ["one"])
        wait(lambda: not [r for r in old.rows(key) if r["name"] == "shop"], "and stops listing it after the untag")

    @needs("MC1", "MC3")
    def test_14c_tag_a_channel_hosted_by_an_older_app(self):
        old = App(self.tmp / "old", "Asha", channels=("general", "two"), code=OLD)
        self.addCleanup(old.stop)
        self.made("one")
        own = self.app.row("one", "shop")["own_id"]
        key, me = self.join("two", host=old, guest=self.app)
        status, got = self.app.tag(own, ["one", key])
        self.assertIn(status, (200, 409), got)
        if status == 200 and not got["problems"]:
            wait(lambda: [r for r in old.rows("two") if r["name"] == "shop"], "the older host lists it")
            self.assertEqual(self.app.row(key, "shop")["own_id"], own)
        else:
            said = " ".join(p["error"] for p in got.get("problems") or [] if p["channel"] == key) or str(got.get("detail"))
            self.assertRegex(said, "(?i)older|update|version|host", "says why, in words")
        self.assertEqual(sorted(c["channel"] for c in self.app.own_row(own)["channels"] if not c.get("off"))[0], "one")


if __name__ == "__main__":
    unittest.main()
