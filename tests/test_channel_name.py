"""What a channel may be called: the same 100 characters in the server, the page, an archive and an invitation."""
import io
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import zipfile

from pydantic import ValidationError

from wingsdesk import channel_name
from wingsdesk.server import settings, state

ROOT = Path(__file__).resolve().parents[1]
GOOD = ("a", "7", "x" * 20, "x" * 21, "x" * 64, "x" * 65, "x" * 99, "x" * 100, "a-" * 50, "shared", "general")
BAD = ("", "x" * 101, "-a", "A", "a b", "a_b", "é", "a\n", "x" * 100 + "\n", "shared-", "shared-x", "../a", None, 5, ["a"])


class Names(unittest.TestCase):
    def test_the_rule(self):
        for name in GOOD:
            self.assertTrue(channel_name.valid(name), name)
        for name in BAD:
            self.assertFalse(channel_name.valid(name), name)

    def test_long_names_are_there_after_a_restart(self):
        """Also when the saved list is damaged: then the channels come from what stands in them."""
        from wingsdesk.server.store import MessageStore
        for saved in (json.dumps({"channels": ["general", "x" * 100]}), "{damaged"):
            with TemporaryDirectory() as folder, patch.object(state, "config", {"server": {"data_dir": folder}}), patch.object(state, "room_settings", {}):
                (Path(folder) / "settings.json").write_text(saved)
                store = MessageStore(str(Path(folder) / "log.jsonl"))
                store.add("maya", "hello", channel="x" * 100)
                with patch.multiple(state, store=store, jobs=None, schedules=None, session_store=None):
                    settings._load_settings()
                self.assertEqual(state.room_settings["channels"], ["general", "x" * 100])

    def test_the_page_has_the_same_limit(self):
        page = (ROOT / "static/channels.js").read_text(encoding="utf-8")
        self.assertEqual(int(re.search(r"const CHANNEL_NAME_MOST = (\d+);", page)[1]), channel_name.MOST)
        for name in ("channels.js", "shared.js"):
            self.assertNotIn("{0,19}", (ROOT / "static" / name).read_text(encoding="utf-8"))

    def test_an_invitation_carries_it(self):
        from wingsdesk.sharing import nearby
        model = next(m for m in vars(nearby).values() if isinstance(m, type) and "channel" in getattr(m, "model_fields", {}))
        field = {k: v for k, v in dict(id="0" * 32, channel="x" * 100, code="WD1_" + "a" * 80).items() if k in model.model_fields}
        self.assertEqual(model(**field).channel, "x" * 100)
        for bad in ("x" * 101, "a\n", "A", ""):
            with self.assertRaises(ValidationError):
                model(**{**field, "channel": bad})

    def test_an_archive_brings_it_back(self):
        from wingsdesk.server.archive import import_archive
        from wingsdesk.server.store import MessageStore
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            z.writestr("manifest.json", json.dumps({"schema_version": 1}))
            z.writestr("messages.jsonl", "\n".join(json.dumps(dict(uid=str(i), sender="maya", text="hello", channel=c)) for i, c in enumerate(("x" * 100, "x" * 101))))
        with TemporaryDirectory() as folder:
            store, names = MessageStore(str(Path(folder) / "log.jsonl")), ["general"]
            report = import_archive(data.getvalue(), store, None, None, None, names)
            self.assertTrue(report.get("ok", True), report)
            self.assertEqual(names, ["general", "x" * 100])
            self.assertEqual([m["channel"] for m in store.get_recent(5)], ["x" * 100, "general"])


if __name__ == "__main__":
    unittest.main()
