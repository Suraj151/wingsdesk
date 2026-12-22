import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from wingsdesk.server import settings, state


class RepliesInARow(unittest.TestCase):
    """Agents pause after 100 replies to each other, unless a person chose another number."""

    def start(self, configured, saved=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.json"
            if saved is not None:
                path.write_text(json.dumps(saved), encoding="utf-8")
            kept = dict(saved or {})
            with mock.patch.object(state, "room_settings", kept), mock.patch.object(settings, "_settings_path", lambda: path):
                return settings.replies_in_a_row(configured), kept

    def test_the_program_comes_with_100(self):
        config = tomllib.loads((Path(__file__).parents[1] / "config.toml").read_text(encoding="utf-8"))
        self.assertEqual(config["routing"]["max_agent_hops"], 100)
        self.assertEqual(self.start(100)[0], 100)

    def test_an_older_installation_gets_100(self):
        self.assertEqual(self.start(4, {"max_agent_hops": 4})[0], 100)
        self.assertEqual(self.start(4, {"username": "ben"})[0], 100)

    def test_a_chosen_number_stays(self):
        for number in (1, 7, 50, 1000):
            self.assertEqual(self.start(4, {"max_agent_hops": number})[0], number)
        self.assertEqual(self.start(4)[0], 4, "written into the configuration before the first start")
        self.assertEqual(self.start(12)[0], 12)
        self.assertEqual(self.start(100, {"max_agent_hops": 4})[0], 4)

    def test_4_chosen_afterwards_stays(self):
        _, kept = self.start(4, {"max_agent_hops": 4})
        kept["max_agent_hops"] = 4
        self.assertEqual(self.start(4, kept)[0], 4)


if __name__ == "__main__":
    unittest.main()
