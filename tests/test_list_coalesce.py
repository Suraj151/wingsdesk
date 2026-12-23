"""List news for a workspace in many channels: a burst reaches each window once, the first change at once (suraj #4056)."""
import asyncio
import json
import unittest
from unittest.mock import patch

from wingsdesk.server.routes import overview


class Coalesce(unittest.TestCase):
    gone = ()

    def run_with(self, work):
        sent = []

        async def broadcast(raw):
            sent.append((asyncio.get_running_loop().time(), json.loads(raw)))
        with patch.object(overview, "_broadcast", broadcast), \
                patch.object(overview, "_known", lambda c: None if c in self.gone else "private"):
            asyncio.run(work())
        return sent

    def test_first_change_goes_out_at_once(self):
        async def work():
            await overview._listed("a")
        sent = self.run_with(work)
        self.assertEqual([m for _, m in sent], [{"type": "workspaces", "channel": "a"}])

    def test_a_burst_is_one_message_at_its_end(self):
        channels = [f"c{i}" for i in range(120)]

        async def work():
            await overview._listed_all(channels)  # at once
            for i in range(100):  # 100 more changes of the same channels within the window: none of them waits
                began = asyncio.get_running_loop().time()
                await overview._listed_all(channels[:-1] if i % 2 else channels[-1:])
                self.assertLess(asyncio.get_running_loop().time() - began, .01)
            await asyncio.sleep(overview.COALESCE + .2)
        sent = self.run_with(work)
        self.assertEqual(len(sent), 2, [m for _, m in sent])
        self.assertEqual(sent[0][1]["channels"], channels)
        self.assertEqual(sorted(sent[1][1]["channels"]), sorted(channels))  # nothing is forgotten
        self.assertGreaterEqual(sent[1][0] - sent[0][0], overview.COALESCE - .02)

    def test_few_channels_keep_one_message_each(self):
        async def work():
            await overview._listed_all(["a"])
            await overview._listed_all(["b", "c"])
            await asyncio.sleep(overview.COALESCE + .2)
        sent = self.run_with(work)
        self.assertEqual([m for _, m in sent], [{"type": "workspaces", "channel": "a"}, {"type": "workspaces", "channel": "b"},
                                                {"type": "workspaces", "channel": "c"}])

    def test_access_removed_never_waits(self):
        async def work():
            await overview._listed_all(["a"])
            await overview._listed_all(["b"])  # merged into the message at the end of the window
            await overview._access_removed([("b", "w1")])
            await asyncio.sleep(overview.COALESCE + .2)
        sent = self.run_with(work)
        kinds = [m["type"] for _, m in sent]
        self.assertEqual(kinds, ["workspaces", "workspace-access-removed", "workspaces"])

    def test_a_channel_deleted_while_waiting_is_not_told(self):
        async def work():
            await overview._listed_all(["a"])
            await overview._listed_all(["b", "c"])
            self.gone = ("b",)  # deleted meanwhile
            await asyncio.sleep(overview.COALESCE + .2)
        sent = self.run_with(work)
        self.assertEqual([m["channel"] for _, m in sent], ["a", "c"])

    def test_a_new_loop_starts_fresh(self):
        async def work():
            await overview._listed_all(["a"])
            await overview._listed_all(["b"])
        self.run_with(work)  # the loop ends with "b" still waiting
        sent = self.run_with(lambda: overview._listed_all(["c"]))
        self.assertEqual([m for _, m in sent], [{"type": "workspaces", "channel": "c"}])


if __name__ == "__main__":
    unittest.main()


class StateChangesAreTold(Coalesce):
    """Every handler that changes a workspace tells all windows and all its channels (MC13: Start change tracking stayed)."""
    row = {"id": "w1", "link_id": "tok", "own_id": "o1", "channels": [{"channel": "a"}, {"channel": "b"}, {"channel": "x", "off": True}]}

    def entries(self):
        async def entries(channel, new=None):
            return [dict(self.row)]
        return entries

    def test_start_change_tracking_tells_every_channel_of_the_folder(self):
        async def work():
            with patch.object(overview.workspaces, "entries", self.entries()), \
                    patch.object(overview.workspaces, "track", lambda config, token: None), \
                    patch.object(overview.workspaces, "folder_channels", lambda config, token: ["a", "c"]):
                self.assertEqual(await overview.workspace_track("a", "w1"), {"git": True})
        sent = self.run_with(work)
        self.assertEqual([m for _, m in sent], [{"type": "workspaces", "channel": c} for c in ("a", "b", "c")])

    def test_failed_tracking_tells_nobody(self):
        from wingsdesk.server.changes import ChangesError

        def broken(config, token):
            raise ChangesError(503, "Git is not installed")

        async def work():
            with patch.object(overview.workspaces, "entries", self.entries()), patch.object(overview.workspaces, "track", broken):
                with self.assertRaises(overview.HTTPException):
                    await overview.workspace_track("a", "w1")
        self.assertEqual(self.run_with(work), [])

    def test_rename_tells_its_other_channels(self):
        async def edit(channel, key, new=None):
            return None

        class Asked:
            async def json(self):
                return {"name": "new"}

        async def work():
            with patch.object(overview.workspaces, "entries", self.entries()), patch.object(overview.workspaces, "edit", edit):
                await overview.workspace_rename("a", "w1", Asked())
        sent = self.run_with(work)
        self.assertEqual([m["channel"] for _, m in sent], ["a", "b"])
