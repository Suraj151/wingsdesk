"""One own workspace in many channels (suraj #3957, #4010), like one rule in many channels: tag, untag, re-tag.

Against a real WingsDesk in its own process. Each test names the worker whose part it needs (see own_channels.py).
Run: python -m unittest tests.test_own_channels
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import shutil
import time
import unittest

from tests.own_channels import RIGHTS, App, Case, Events, needs, wait


class Tag(Case):
    @needs("MC1")
    def test_01_tag_from_the_api_lists_it_in_both_channels(self):
        """Tagging #two from the API: the left panel list of #one and of #two shows the one workspace, with both tags."""
        first, own = self.made("one")
        self.assertTrue(first.get("can_tag"), first)
        self.assertEqual([(c["channel"], c["kind"], bool(c["off"])) for c in first["channels"]], [("one", "private", False)])
        events = Events(self.app)
        self.addCleanup(events.close)
        got = self.tagged(own, ["one", "two"])
        self.assertEqual(got["workspace"]["own_id"], own)
        a, b = self.app.row("one", "shop"), self.app.row("two", "shop")
        self.assertIsNotNone(b, "#two lists the workspace")
        self.assertEqual((a["own_id"], b["own_id"]), (own, own))
        self.assertTrue(b["linked"] and b["git"], b)
        self.assertEqual(b["folder"], "shop")
        self.assertNotEqual(a["link_id"], b["link_id"], "each channel keeps its own link")
        for row in (a, b):
            self.assertEqual(self.on(row), {"one": False, "two": False}, row)
            self.assertEqual({c["kind"] for c in row["channels"]}, {"private"})
        self.assertIsNone(self.app.row("three", "shop"), "not in a channel that was not tagged")
        own_row = self.app.own_row(own)
        self.assertEqual((own_row["name"], own_row["folder"], own_row["git"]), ("shop", "shop", True))
        self.assertEqual(sorted(c["channel"] for c in own_row["channels"]), ["one", "two"])
        self.assertNotIn(str(self.shop), json.dumps(self.app.own()), "the full path stays on this computer")
        wait(lambda: events.of("workspaces", channel="two"), "every window hears about #two")
        # The same choice again changes nothing.
        again = self.tagged(own, ["two", "one"])
        self.assertEqual(len([r for r in self.app.rows("two") if r["name"] == "shop"]), 1)
        self.assertEqual(again["workspace"]["own_id"], own)

    @needs("MC1", "MC4")
    def test_02_hash_path_tag_works_in_each_channel(self):
        """#shop/src/ finds the files of the folder from #one and from #two, and not after #two is untagged."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        for channel in ("one", "two"):
            key = self.app.row(channel, "shop")["id"]
            self.assertIn("src/main.py", " ".join(map(str, self.app.paths(channel, key, "src/"))), channel)
        key = self.app.row("two", "shop")["id"]
        self.tagged(own, ["one"])
        status, got = self.app.call("GET", f"/api/tags?channel=two&workspace={key}&q=src/")
        self.assertNotIn("src/main.py", json.dumps(got), "untagged: no files from #two")
        self.assertIn(status, (200, 403), got)
        self.assertIn("src/main.py", " ".join(map(str, self.app.paths("one", self.app.row("one", "shop")["id"], "src/"))))

    @needs("MC1", "MC4")
    def test_03_search_and_all_workspaces_list_it_once(self):
        """"All workspaces" and the workspace search show one card for one folder, also with a page size of one."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two", "three"])
        self.app.make("one", "blog", self.project("blog"))
        rows = [r for r in self.app.elsewhere("general") if r.get("own_id") == own]
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(sorted(c["channel"] for c in rows[0]["channels"]), ["one", "three", "two"])
        self.assertLessEqual(len([r for r in self.app.elsewhere("one") if r.get("own_id") == own]), 1)
        found = self.app.ok("POST", "/api/find/workspaces", {"text": "shop"})
        self.assertEqual((found["total"]["value"], len(found["items"])), (1, 1), found)
        page = self.app.ok("POST", "/api/find/workspaces", {"text": "", "limit": 1})
        self.assertEqual(page["total"]["value"], 2, "deduplicated before paging: shop and blog")
        seen = [page["items"][0]["name"]]
        if page.get("next_cursor"):
            nxt = self.app.ok("POST", "/api/find/workspaces", {"text": "", "limit": 1, "cursor": page.get("next_cursor")})
            seen += [i["name"] for i in nxt["items"]]
        self.assertEqual(sorted(seen), ["blog", "shop"], "the second page is the other workspace, not shop again")

    @needs("MC1", "MC4")
    def test_04_rights_stay_per_channel(self):
        """What an agent or person may do in #one is not allowed in #two: a new tag starts without grants."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        a, b = self.app.row("one", "shop")["link_id"], self.app.row("two", "shop")["link_id"]
        gate = self.gate()
        gate.grant(a, "ben", RIGHTS)
        self.assertTrue(gate.may(a, "ben")["read"])
        self.assertFalse(gate.may(b, "ben")["read"], "#two has no grant")
        gate.grant(b, "carol", dict(read=True))
        self.assertFalse(gate.may(a, "carol")["read"], "and #two's grant does not reach #one")
        self.assertFalse(gate.may(b, "carol")["modify"])

    @needs("MC1", "MC4")
    def test_04b_the_agent_tool_sees_only_the_tags_of_its_channel(self):
        """The agent tool (chat_show_changes, chat_workspace) of #two finds shop while #two is tagged, never after the untag."""
        from unittest.mock import MagicMock, patch
        from wingsdesk.server import mcp_bridge, state
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        config = {"server": {"data_dir": str(self.app.data)}}
        with patch.multiple(state, config=config, room_settings={"channels": self.app.channels}, sharing=None, session_store=None, create=True), \
                patch.object(mcp_bridge, "config", config), patch.object(mcp_bridge, "jobs", MagicMock(), create=True):
            names = lambda channel: [r["name"] for r in mcp_bridge._workspaces(channel)]
            self.assertEqual((names("one"), names("two"), names("three")), (["shop"], ["shop"], []))
            a, b = mcp_bridge._workspaces("one")[0], mcp_bridge._workspaces("two")[0]
            self.assertNotEqual(a["link_id"], b["link_id"], "each channel's agent works through its own link and rights")
            self.tagged(own, ["one"])
            self.assertEqual((names("one"), names("two")), (["shop"], []))
            if hasattr(mcp_bridge, "_taken_out"):
                said = mcp_bridge._taken_out("two", "#shop")
                self.assertTrue(said and said.startswith("Error:"), said)
                self.assertIn("shop", said)
                self.assertIsNone(mcp_bridge._taken_out("one", "#shop"), "#one is not touched")

    @needs("MC1", "MC4")
    def test_05_a_job_copy_from_each_channel(self):
        """A job in #one and a job in #two can each get a separate copy of the same project."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        for channel in ("one", "two"):
            job = self.app.ok("POST", "/api/jobs", {"title": "copy " + channel, "channel": channel})
            job_id = job.get("id") or job.get("job", {}).get("id")
            choices = self.app.ok("GET", f"/api/jobs/{job_id}/copy/choices")["workspaces"]
            shop = next(c for c in choices if c["name"] == "shop")
            self.assertEqual(shop["missing"], "", choices)
            copy = self.app.ok("POST", f"/api/jobs/{job_id}/copy", {"workspace": shop["id"]})["copy"]
            self.assertTrue(copy, channel)
        self.tagged(own, ["one"])
        job = self.app.ok("POST", "/api/jobs", {"title": "after untag", "channel": "two"})
        job_id = job.get("id") or job.get("job", {}).get("id")
        self.assertNotIn("shop", [c["name"] for c in self.app.ok("GET", f"/api/jobs/{job_id}/copy/choices")["workspaces"]])

    @needs("MC1", "MC2")
    def test_06_a_terminal_opened_via_two_closes_when_two_is_untagged(self):
        """The terminal of #two's tag ends with "Access removed from #two"; the one of #one keeps running."""
        from websockets.sync.client import connect
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        events = Events(self.app)
        self.addCleanup(events.close)

        keys = {c: self.app.row(c, "shop")["id"] for c in ("one", "two")}

        def open_terminal(channel):
            key = keys[channel]
            ws = connect(f"ws://127.0.0.1:{self.app.port}/api/terminal?channel={channel}&workspace={key}&owner=me",
                         subprotocols=["wingsdesk", "session." + self.app.desktop["x-session-token"]], additional_headers=self.app.terminal_headers(), open_timeout=10)
            self.addCleanup(ws.close)
            return ws

        def read(ws, until, seconds=10):
            """The terminal's text, and its error or exit frames as JSON, until `until` holds."""
            out, end = [], time.monotonic() + seconds
            while time.monotonic() < end:
                try:
                    raw = ws.recv(timeout=.3)
                except TimeoutError:
                    continue
                except Exception:
                    out.append("<closed>")
                    break
                try:
                    frame = json.loads(raw)
                except ValueError:
                    frame = {"type": "output", "data": str(raw)}
                out.append(frame.get("data", "") if frame.get("type") == "output" else json.dumps(frame))
                if frame.get("type") == "output" and frame.get("data"):
                    try:
                        ws.send(json.dumps({"type": "ack", "size": len(frame["data"].encode())}))
                    except Exception:
                        out.append("<closed>")
                        break
                if until("".join(out)):
                    break
            return "".join(out)

        one, two = open_terminal("one"), open_terminal("two")
        for ws in (one, two):
            read(ws, lambda t: False, 2)  # the shell's first prompt
            ws.send(json.dumps({"type": "input", "data": "\x15echo READY-$((40+2))\r"}))
            self.assertIn("READY-42", read(ws, lambda t: "READY-42" in t), "the terminal runs")
        self.tagged(own, ["one"])
        said = read(two, lambda t: "<closed>" in t or '"exit"' in t, 10)
        self.assertRegex(said, r"Access removed from #two|<closed>|\"exit\"", said[-400:])
        wait(lambda: events.of("workspace-access-removed", channel="two"), "the page is told the access ended")
        one.send(json.dumps({"type": "input", "data": "\x15echo STILL-$((1+1))\r"}))
        self.assertIn("STILL-2", read(one, lambda t: "STILL-2" in t), "#one's terminal is not touched")
        status = None
        try:
            again = open_terminal("two")
            status = read(again, lambda t: "error" in t or "<closed>" in t, 5)
        except Exception as error:
            status = repr(error)
        self.assertRegex(status, r'"error"|<closed>|InvalidStatus|404', "no new terminal through an untagged channel")
        self.assertNotIn("%", status, "no shell prompt through an untagged channel")


class Lifecycle(Case):
    @needs("MC1")
    def test_11_folder_move_ends_every_channels_grants(self):
        """Choose folder… for the group: every tag gets the new folder, grants of every channel end, each channel is told."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        links = {c: self.app.row(c, "shop")["link_id"] for c in ("one", "two")}
        gate = self.gate()
        for link in links.values():
            gate.grant(link, "ben", RIGHTS)
        events = Events(self.app)
        self.addCleanup(events.close)
        moved = self.project("shop2")
        status, got = self.app.call("PUT", f"/api/workspaces/own/{own}/link", {"folder": self.app.pick(moved)})
        self.assertEqual(status, 200, got)
        for channel, link in links.items():
            row = self.app.row(channel, "shop")
            self.assertEqual((row["folder"], row["link_id"]), ("shop2", link), channel)
            self.assertFalse(gate.may(link, "ben")["read"], f"the grant of #{channel} ended with the old folder")
            with self.app.db() as db:
                self.assertTrue(db.execute("SELECT count(*) FROM gate_left WHERE link=? AND member='ben'", (link,)).fetchone()[0],
                                f"#{channel} keeps a record to tell ben (the 'moved' letter)")
        for channel in ("one", "two"):
            wait(lambda: events.of("workspaces", channel=channel), f"#{channel} hears about the move")
        # The per-channel Choose folder (decision 20:10) moves only that channel's link and takes it out of the group.
        other = self.project("shop3")
        status, got = self.app.call("PUT", f"/api/workspaces/{self.app.row('two', 'shop')['id']}/link?channel=two", {"folder": self.app.pick(other)})
        self.assertEqual(status, 200, got)
        one, two = self.app.row("one", "shop"), self.app.row("two", "shop")
        self.assertEqual((one["folder"], two["folder"]), ("shop2", "shop3"), "#two moves, #one stays")
        self.assertEqual(one["own_id"], own)
        self.assertNotEqual(two.get("own_id"), own, "#two left the group")
        self.assertEqual(sorted(c["channel"] for c in self.app.own_row(own)["channels"]), ["one"])

    @needs("MC1", "MC3")
    def test_12a_channel_delete_rename_and_team(self):
        """Delete #two: the tag goes, #one stays. Rename #three: the tag follows. Make #one a team channel: still one group."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two", "three"])
        self.app.channel("channel_delete", name="two")
        wait(lambda: "two" not in self.app.settings()["channels"], "#two is deleted")
        row = self.app.own_row(own)
        self.assertEqual(sorted(c["channel"] for c in row["channels"]), ["one", "three"], row)
        self.app.channel("channel_rename", old_name="three", new_name="drei")
        wait(lambda: "drei" in self.app.settings()["channels"], "#three is renamed")
        self.assertEqual(sorted(c["channel"] for c in self.app.own_row(own)["channels"]), ["drei", "one"])
        self.assertEqual(self.app.row("drei", "shop")["own_id"], own)
        # A channel made again with the old name does not get the tag back by itself.
        self.app.channel("channel_create", name="two")
        wait(lambda: "two" in self.app.settings()["channels"], "a new #two")
        self.assertIsNone(self.app.row("two", "shop"))
        # Private to team: the tag becomes hosted, with the same own group.
        self.app.ok("POST", "/api/sharing/one/invites", {"uses": 1})
        row = self.app.row("one", "shop")
        self.assertEqual(row["own_id"], own)
        kinds = {c["channel"]: c["kind"] for c in self.app.own_row(own)["channels"]}
        self.assertEqual(kinds, {"one": "hosted", "drei": "private"})
        # Untag and tag again across the kinds.
        self.tagged(own, ["drei"])
        self.tagged(own, ["drei", "one"])
        self.assertEqual(self.app.row("one", "shop")["link_id"], row["link_id"], "the same link comes back")

    @needs("MC1")
    def test_12b_deleting_the_last_channel_frees_the_folder(self):
        """When the only channel goes, the folder can be used again; nothing of the group is left."""
        _, own = self.made("two")
        self.app.channel("channel_delete", name="two")
        wait(lambda: "two" not in self.app.settings()["channels"], "#two is deleted")
        self.assertIsNone(self.app.own_row(own))
        self.app.make("one", "shop", self.shop)

    @needs("MC1", "MC4")
    def test_16_retag_brings_history_back_but_not_grants(self):
        """Untag #two ends its grants and keeps its history. Re-tag: history again, grants must be given again."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        a, b = self.app.row("one", "shop")["link_id"], self.app.row("two", "shop")["link_id"]
        gate = self.gate()
        gate.grant(a, "ben", RIGHTS)
        gate.grant(b, "ben", RIGHTS)
        self.history(b)
        self.tagged(own, ["one"])
        self.assertIsNone(self.app.row("two", "shop"), "hidden from #two")
        row = self.app.own_row(own)
        self.assertEqual(self.on(row), {"one": False, "two": True}, row)
        self.assertEqual(self.history_of(b), [1, 1], "untag keeps the history")
        self.assertFalse(gate.may(b, "ben")["read"], "untag ends #two's grants")
        self.assertTrue(gate.may(a, "ben")["read"], "#one's grants stay")
        with self.app.db() as db:
            self.assertTrue(db.execute("SELECT count(*) FROM gate_left WHERE link=?", (b,)).fetchone()[0],
                            "the grant record is closed, not deleted")
        self.tagged(own, ["one", "two"])
        again = self.app.row("two", "shop")
        self.assertEqual(again["link_id"], b, "the same link comes back")
        self.assertEqual(self.history_of(b), [1, 1], "history comes back")
        self.assertFalse(gate.may(b, "ben")["read"], "the old grant does not come back")
        gate.grant(b, "ben", dict(read=True))
        self.assertTrue(gate.may(b, "ben")["read"], "it can be given again")
        # Remove (not untag) deletes for real.
        status, got = self.app.call("DELETE", f"/api/workspaces/{again['id']}?channel=two")
        self.assertEqual(status, 200, got)
        self.assertEqual(sorted(c["channel"] for c in self.app.own_row(own)["channels"]), ["one"])


class Restart(Case):
    @needs("MC1")
    def test_17_a_restart_keeps_tags_and_untags(self):
        """After the app starts again: the same channels, the same off state, the same links, and Remove still removes one."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two", "three"])
        self.tagged(own, ["one", "three"])
        before = self.app.own_row(own)
        links = {c: self.app.row(c, "shop")["link_id"] for c in ("one", "three")}
        self.app.stop()
        self.app.start()
        self.assertEqual(self.app.own_row(own), before)
        self.assertEqual({c: self.app.row(c, "shop")["link_id"] for c in ("one", "three")}, links)
        self.assertIsNone(self.app.row("two", "shop"))
        self.tagged(own, ["one", "two", "three"])
        self.assertIsNotNone(self.app.row("two", "shop"), "re-tag after a restart")
        # Rename in one channel: the name belongs to that channel, the group stays one.
        status, got = self.app.call("PATCH", f"/api/workspaces/{self.app.row('three', 'shop')['id']}?channel=three", {"name": "store"})
        self.assertEqual(status, 200, got)
        self.assertEqual(self.app.row("three", "store")["own_id"], own)
        self.assertEqual(self.app.row("one", "shop")["own_id"], own)
        self.assertEqual(len([r for r in self.app.own() if r["own_id"] == own]), 1)


class Migration(Case):
    def seed(self):
        """What an earlier version left: the same folder in #one and #two (one through a symbolic link), with history."""
        self.app.stop()
        cfg = {"server": {"data_dir": str(self.app.data)}}
        from wingsdesk.server import workspaces as ws
        a = ws.local(cfg, "one", "shop")[0]
        b = ws.local(cfg, "two", "Shop-two")[0]
        c = ws.local(cfg, "three", "blog")[0]
        os.symlink(self.shop, self.tmp / "shop-link")
        blog = self.project("blog")
        with ws.closing(ws.database(self.app.data)) as db, db:
            db.execute("UPDATE links SET folder=? WHERE token=?", (str(self.shop), a["link_id"]))
            db.execute("UPDATE links SET folder=? WHERE token=?", (str(self.tmp / "shop-link"), b["link_id"]))
            db.execute("UPDATE links SET folder=? WHERE token=?", (str(blog), c["link_id"]))
        self.history(b["link_id"])
        return a, b, c

    @needs("MC1")
    def test_13_seeded_duplicates_become_one_group_and_keep_history(self):
        a, b, c = self.seed()
        self.app.start()
        ra, rb, rc = self.app.row("one", "shop"), self.app.row("two", "Shop-two"), self.app.row("three", "blog")
        self.assertEqual(ra["own_id"], rb["own_id"], "one folder (also through a link) is one group")
        self.assertNotEqual(ra["own_id"], rc["own_id"])
        self.assertEqual((ra["link_id"], rb["link_id"], rc["link_id"]), (a["link_id"], b["link_id"], c["link_id"]), "nothing moves")
        self.assertEqual((ra["id"], rb["id"]), (a["id"], b["id"]))
        self.assertEqual(rb["name"], "Shop-two", "different names in a group are kept")
        self.assertEqual(self.history_of(b["link_id"]), [1, 1])
        groups = self.app.own()
        self.assertEqual(len(groups), 2, groups)
        # Once only: a restart changes nothing.
        before = {r["own_id"] for r in self.app.own()}
        self.app.stop()
        self.app.start()
        self.assertEqual({r["own_id"] for r in self.app.own()}, before)

    @needs("MC1")
    def test_14a_an_older_app_still_writes_its_links(self):
        """The version before writes links with four positional values and knows nothing of own_links; both keep working."""
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        self.app.stop()
        with self.app.db() as db:
            columns = [r[1] for r in db.execute("PRAGMA table_info(links)")]
            self.assertEqual(columns, ["token", "scope", "workspace", "folder"], "no new column on links")
            # what the older app does when it opens a list: INSERT OR IGNORE INTO links VALUES(?,?,?,NULL)
            db.execute("INSERT INTO workspace_names VALUES(?,?,?)", ("f" * 32, "three", "older"))
            db.execute("INSERT OR IGNORE INTO links VALUES(?,?,?,NULL)", ("e" * 32, "local:three", "f" * 32))
            # and deletes a link when its channel goes: own_links follows by the trigger
            token = db.execute("SELECT token FROM links WHERE scope='local:two'").fetchone()[0]
            db.execute("DELETE FROM links WHERE token=?", (token,))
            for table in ("own_links", "link_off"):
                if db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                    self.assertEqual(db.execute(f"SELECT count(*) FROM {table} WHERE token=?", (token,)).fetchone()[0], 0, table)
        self.app.start()
        self.assertEqual(sorted(c["channel"] for c in self.app.own_row(own)["channels"]), ["one"])
        self.assertIsNotNone(self.app.row("three", "older"))


class Hostile(Case):
    @needs("MC1")
    def test_15a_refusals_change_nothing(self):
        _, own = self.made("one")
        before = self.app.own_row(own)
        cases = [
            (["one", "nowhere"], None, 404, "an unknown channel"),
            (["one", "shared-0123456789abcdef"], None, 404, "a team channel this person is not in"),
            ([f"c{n}" for n in range(300)], None, 404, "300 channels that don't exist"),
            (["one"] + [f"c{n}" for n in range(4096)], None, 422, "more than 4096 channels (owner #4067)"),
            (["one", "one"], None, 422, "the same channel twice"),
            ([], None, 409, "no channel left: Use Remove instead"),
            (["one", "two"], ["two"], 409, "a stale previous"),
            ("one", None, 422, "not a list"),
            ([1, None], None, 422, "not names"),
        ]
        for channels, previous, code, why in cases:
            status, got = self.app.tag(own, channels, previous)
            self.assertEqual(status, code, f"{why}: {got}")
            self.assertEqual(self.app.own_row(own), before, f"{why} leaves everything as it was")
        status, got = self.app.tag(own, [], None)
        self.assertIn("Remove", json.dumps(got))
        status, got = self.app.tag(own, ["one", "two"], ["two"])
        self.assertEqual(sorted(got.get("channels") or got.get("detail", {}).get("channels", [])), ["one"],
                         f"a stale previous answers with the current channels: {got}")
        self.assertEqual(self.app.tag(own, ["one", "two"], owner=False)[0], 403, "only the owner's own window")
        self.assertEqual(self.app.tag("0" * 32, ["one"])[0], 404)
        for bad in ("..%2F..%2Fx", "x" * 300, "%00"):
            self.assertIn(self.app.tag(bad, ["one"])[0], (404, 422), bad)
        self.assertEqual(self.app.call("GET", "/api/workspaces/own", owner=False)[0], 403)
        self.assertEqual(self.app.call("PUT", f"/api/workspaces/own/{own}/link", {"folder": "/etc"})[0], 409, "a path from the page is never used")

    @needs("MC1")
    def test_15f_three_hundred_channels(self):
        """One folder tagged in 300 channels: each lists it once, All workspaces once, untag of all but one, quick enough."""
        from websockets.sync.client import connect
        names = [f"ch{n:03}" for n in range(300)]
        with connect(f"ws://127.0.0.1:{self.app.port}/ws", subprotocols=["wingsdesk", "session." + self.app.desktop['x-session-token']], open_timeout=10) as ws:
            for name in names:
                ws.send(json.dumps({"type": "channel_create", "name": name}))
            wait(lambda: set(names) <= set(self.app.settings()["channels"]), "300 channels", 120)
        _, own = self.made("one")
        began = time.monotonic()
        self.tagged(own, ["one", *names])
        took = time.monotonic() - began
        self.assertLess(took, 30, f"tagging 300 channels took {took:.1f} s")
        for name in (names[0], names[150], names[-1]):
            self.assertEqual([r["own_id"] for r in self.app.rows(name) if r["name"] == "shop"], [own])
        self.assertEqual(len([r for r in self.app.elsewhere("general") if r.get("own_id") == own]), 1)
        began = time.monotonic()
        self.app.rows("one")
        self.assertLess(time.monotonic() - began, 2, "the left panel list stays quick")
        self.tagged(own, ["one"])
        self.assertEqual(sorted(c["channel"] for c in self.app.own_row(own)["channels"] if not c.get("off")), ["one"])
        self.assertIsNone(self.app.row(names[-1], "shop"))

    @needs("MC1")
    def test_15b_concurrent_puts_leave_one_consistent_state(self):
        _, own = self.made("one")
        choices = [["one", "two"], ["one"], ["one", "three"], ["one", "two", "three"], ["two"]]
        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(lambda n: self.app.tag(own, choices[n % len(choices)]), range(40)))
        self.assertTrue(all(s in (200, 409) for s, _ in answers), [s for s, _ in answers])
        row = self.app.own_row(own)
        active = sorted(c["channel"] for c in row["channels"] if not c.get("off"))
        self.assertIn(active, [sorted(c) for c in choices], "the end state is one of the choices, not a mix")
        with self.app.db() as db:
            dup = db.execute("SELECT scope, count(*) FROM links JOIN own_links USING(token) WHERE own=? GROUP BY scope HAVING count(*)>1",
                             (own,)).fetchall()
            self.assertEqual(dup, [], "one link per channel")
        for channel in ("one", "two", "three"):
            self.assertLessEqual(len([r for r in self.app.rows(channel) if r["name"] == "shop"]), 1)
        # Previous makes a change safe: the second of two windows that saw the same channels is refused.
        self.tagged(own, ["one"])
        self.assertEqual(self.app.tag(own, ["one", "two"], previous=["one"])[0], 200)
        status, got = self.app.tag(own, ["one", "three"], previous=["one"])
        self.assertEqual(status, 409, got)
        self.assertEqual(sorted(c["channel"] for c in self.app.own_row(own)["channels"] if not c.get("off")), ["one", "two"])

    @needs("MC1")
    def test_15c_a_same_named_workspace_without_folder_in_the_other_channel(self):
        """#two has a workspace called SHOP without a folder (made before): tagging #two uses it or says why, never two rows."""
        _, own = self.made("one")
        from wingsdesk.server import workspaces as ws
        ws.local({"server": {"data_dir": str(self.app.data)}}, "two", "SHOP")
        status, got = self.app.tag(own, ["one", "two", "three"])
        self.assertIn(status, (200, 409), got)
        self.assertEqual(len([r for r in self.app.rows("two") if r["name"].casefold() == "shop"]), 1, "never two rows of one name")
        problems = {p["channel"] for p in got.get("problems") or []}
        active = sorted(c["channel"] for c in self.app.own_row(own)["channels"] if not c.get("off"))
        self.assertIn("three", active, "the other channels are tagged anyway")
        self.assertEqual("two" in problems, "two" not in active, got)
        if "two" in active:
            self.assertEqual(self.app.row("two", "shop")["own_id"], own)
            self.assertTrue(self.app.row("two", "shop")["linked"])

    @needs("MC1")
    def test_15d_another_folder_cannot_join_a_group(self):
        """Creating a second workspace on the same folder is still refused; tagging is the only way to share it."""
        self.made("one")
        status, got = self.app.call("POST", "/api/workspaces?channel=two", {"name": "shop2", "folder": self.app.pick(self.shop)})
        self.assertEqual(status, 409, got)
        self.assertIn("already belongs", json.dumps(got))


class LiveEditing(Case):
    """Two windows of the owner, one in #one and one in #two, on the same file (VS Code: one buffer per file)."""

    def live(self, op, **body):
        status, got = self.app.call("POST", f"/api/workspace-use/live/{op}", body)
        self.assertEqual(status, 200, f"{op}: {got}")
        return got

    def open_in(self, channel, client):
        key = self.app.row(channel, "shop")["id"]
        return self.live("open", channel=channel, workspace=key, owner="me", path="src/main.py", client=client)

    def typed(self, channel, got, client, text, number=1):
        size = len(got["text"].encode("utf-16-le")) // 2
        return self.live("push", channel=channel, doc=got["doc"], client=client, version=got["version"],
                         updates=[dict(id=f"{client}{number:04}", changes=[[0, *text.split("\n")], size])])

    @needs("MC1", "MC2")
    def test_09_two_windows_in_two_channels_share_one_buffer(self):
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        a = self.open_in("one", "windowone")
        b = self.open_in("two", "windowtwo")
        # The doc handle is per channel (each channel keeps its own discussion and rights); the text is one buffer.
        self.assertEqual((a["text"], a["version"]), (b["text"], b["version"]))
        self.assertTrue(a["write"] and b["write"])
        self.typed("two", b, "windowtwo", "# from two\n")
        pulled = self.live("pull", channel="one", doc=a["doc"], client="windowone", since=a["version"])
        self.assertTrue(any("# from two" in json.dumps(u) for u in pulled["updates"]), pulled)
        wait(lambda: (self.shop / "src/main.py").read_text().startswith("# from two\n"), "saved once to the one file")
        again = self.open_in("one", "windowthr")
        self.assertTrue(again["text"].startswith("# from two\n"))
        self.assertEqual(again["version"], 1, "one change, not one per channel")

    @needs("MC1", "MC2")
    def test_10_untag_while_typing_keeps_the_typing_and_says_access_removed(self):
        _, own = self.made("one")
        self.tagged(own, ["one", "two"])
        events = Events(self.app)
        self.addCleanup(events.close)
        a = self.open_in("one", "windowone")
        b = self.open_in("two", "windowtwo")
        self.typed("two", b, "windowtwo", "UNSAVED ")
        self.tagged(own, ["one"])  # within the pause before saving
        wait(lambda: events.of("workspace-access-removed", channel="two"), "the #two window is told")
        said = json.dumps([e for e in events.seen if e.get("channel") == "two"])
        self.assertTrue("Access removed from #two" in said or events.of("workspace-access-removed", channel="two"), said[-500:])
        wait(lambda: "UNSAVED " in (self.shop / "src/main.py").read_text(), "the typing is kept")
        pulled = self.live("pull", channel="one", doc=a["doc"], client="windowone", since=a["version"])
        self.assertTrue(any("UNSAVED" in json.dumps(u) for u in pulled["updates"]), "and #one's window has it")
        status, got = self.app.call("POST", "/api/workspace-use/live/push", dict(
            channel="two", doc=b["doc"], client="windowtwo", version=b["version"] + 1, updates=[dict(id="windowtwo0002", changes=[[0, "x"], len("UNSAVED ") + len(b["text"])])]))
        self.assertTrue(status != 200 or got.get("gone") or got.get("stale") is None and not got.get("ok"), f"no more typing through #two: {got}")
        self.assertNotIn("x", (self.shop / "src/main.py").read_text().replace("UNSAVED ", "").split("print")[0], "nothing typed through #two after the untag")


if __name__ == "__main__":
    unittest.main()
