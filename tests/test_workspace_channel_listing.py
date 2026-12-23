"""Channel order, disabled links and remote failures in workspace listings."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wingsdesk.server import state, workspaces
from wingsdesk.server.routes import overview


class ChannelListing(unittest.IsolatedAsyncioTestCase):
    def test_active_agrees_with_full_list_for_disabled_and_duplicate_links(self):
        with TemporaryDirectory() as tmp, patch.object(workspaces, "directory", return_value=Path(tmp)), \
                patch.object(workspaces, "places", return_value=({"a", "b"}, {"r": "a", "s": "second"})):
            with closing(workspaces.database(Path(tmp))) as db:
                for i, scope in enumerate(["local:a", "host:r", "local:gone", "host:s", "local:b"]):
                    db.execute("INSERT INTO links(token,scope,workspace) VALUES(?,?,?)", (str(i), scope, str(i)))
                    db.execute("INSERT INTO own_links(token,own) VALUES(?,?)", (str(i), "group"))
                db.execute("INSERT INTO link_off VALUES('0')")
                db.commit()
                rows = workspaces.members_of(db, "group")
                expected = [c["channel"] for c in workspaces.channels_of(rows) if not c["off"]]
                self.assertEqual(expected, ["second", "b"])
                self.assertEqual(workspaces.active(rows), expected)
                self.assertEqual(workspaces.active_channels("group"), expected)
                self.assertIsNone(workspaces.active_channels("missing"))
                db.executemany("INSERT INTO link_off VALUES(?)", [("3",), ("4",)])
                db.commit()
                self.assertEqual(workspaces.active_channels("group"), [])

    async def test_local_hosted_joined_order_and_unreachable_host(self):
        asked = []

        async def entries(name):
            asked.append(name)
            if name == "away":
                raise TimeoutError
            return [{"own_id": "here"}, {"own_id": name}]

        guest = SimpleNamespace(channels=lambda: [{"key": "away"}, {"key": "joined"}])
        rooms = SimpleNamespace(rooms={"host": "r"})
        settings = {"channels": ["current", "host", "private"]}
        local = {"current": [{"own_id": "here"}], "private": [{"own_id": "host"}, {"own_id": "mine"}]}
        with patch.object(state, "room_settings", settings), patch.object(state, "sharing", rooms), \
                patch.object(overview.shared, "guest", guest), patch.object(workspaces, "entries", entries), \
                patch.object(workspaces, "used", return_value=set(local)), \
                patch.object(workspaces, "local_all", return_value=local) as load:
            result = await overview.workspace_elsewhere("current")
        load.assert_called_once_with(state.config, ["current", "private"])
        self.assertCountEqual(asked, ["host", "away", "joined"])
        self.assertEqual(result["workspaces"], [
            {"own_id": "host", "channel": "host"},
            {"own_id": "mine", "channel": "private"},
            {"own_id": "joined", "channel": "joined"},
        ])

    def test_same_folder_probed_once_per_listing_and_refreshed_next_time(self):
        with TemporaryDirectory() as tmp, closing(workspaces.database(Path(tmp))) as db:
            asked = {}
            for i in range(100):
                scope, key = f"local:c{i}", f"{i:032x}"
                asked[scope] = [{"id": key, "name": "shop"}]
                db.execute("INSERT INTO links VALUES(?,?,?,?)", (key, scope, key, tmp if i else None))
            with patch.object(workspaces, "places", return_value=(set(), {})), \
                    patch.object(workspaces, "uses_git", side_effect=[False, True]) as probe:
                for expected in (False, True):
                    rows = workspaces._decorate_many(db, asked)
                    self.assertFalse(rows["local:c0"][0]["linked"])
                    self.assertFalse(rows["local:c0"][0]["git"])
                    for i in range(1, 100):
                        row = rows[f"local:c{i}"][0]
                        self.assertEqual(row["git"], expected)
                        self.assertEqual(row["folder"], Path(tmp).name)
                        self.assertEqual(row["link_id"], f"{i:032x}")
                self.assertEqual(probe.call_count, 2)
