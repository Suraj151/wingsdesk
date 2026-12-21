"""Disposable server and registration. Never signal a real terminal."""
from live_harness import LiveRoom, ROOT
import sys
sys.path.insert(0, str(ROOT))
from wingsdesk.desktop.ui import OverviewClient
from wingsdesk.desktop.quit_activity import check_activity, room_snapshot
import os
from unittest.mock import patch

with patch.dict(os.environ, {}):
    os.environ.pop("CODEX_HOME", None)
    with LiveRoom() as room:
        name, token = room.register("codex")
        with patch.dict(os.environ, {"HOME": str(room.home)}):
            client = OverviewClient(room.base)
            for i in range(30):
                snapshot = room_snapshot(client)
                assert snapshot and snapshot["hosting"] is False
                assert token not in str(snapshot)
                assert check_activity(room.tmp/"data", name, token, snapshot)[0] == "unknown"
            assert client.snapshot().ok
            print("Quit checks, missing telemetry and normal polling passed")
