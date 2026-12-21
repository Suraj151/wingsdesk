import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wingsdesk.agents import claude_telemetry_hook as h

SID = "e280dadf-dfec-47a3-9f36-02151d5243cc"
SECRET = "SECRET-PROMPT-TEXT"


class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["WINGSDESK_CLAUDE_TELEMETRY_DIR"] = self.tmp.name
        self.addCleanup(os.environ.pop, "WINGSDESK_CLAUDE_TELEMETRY_DIR", None)
        self.addCleanup(self.tmp.cleanup)

    def run_main(self, argv, payload):
        raw = json.dumps(payload).encode()
        out = io.BytesIO()
        with mock.patch.object(sys, "stdin", mock.Mock(buffer=io.BytesIO(raw))), mock.patch.object(sys, "stdout", mock.Mock(buffer=out)):
            rc = h.main(["x", *argv])
        self.assertEqual(rc, 0)
        return out.getvalue()

    def state(self):
        return json.loads((Path(self.tmp.name) / f"{SID}.json").read_text())

    def test_statusline_records_usage_and_preserves_existing_output(self):
        payload = {
            "session_id": SID, "transcript_path": SECRET, "cwd": SECRET,
            "context_window": {"context_window_size": 200000, "used_percentage": 64},
            "rate_limits": {"seven_day": {"used_percentage": 37.5, "resets_at": "2026-12-20T00:00:00Z"}},
        }
        shown = self.run_main(["statusline", "--", sys.executable, "-c", "import sys,json; print('LINE', json.load(sys.stdin)['context_window']['used_percentage'])"], payload)
        self.assertEqual(shown.strip(), b"LINE 64")
        st = self.state()
        self.assertEqual((st["capacity"], st["context_left"], st["weekly_left"]), (200000, 36.0, 62.5))
        self.assertIsInstance(st["reset"], int)
        self.assertNotIn(SECRET, json.dumps(st))

    def test_statusline_without_command_prints_nothing_and_missing_fields_are_omitted(self):
        self.assertEqual(self.run_main(["statusline"], {"session_id": SID, "model": {"id": "m"}}), b"")
        st = self.state()
        self.assertNotIn("weekly_left", st)
        self.assertEqual(st["seen_keys"], ["model", "session_id"])

    def test_permission_prompt_sets_and_later_events_clear(self):
        self.run_main(["hook"], {"session_id": SID, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": SECRET}})
        self.run_main(["hook"], {"session_id": SID, "hook_event_name": "Notification", "notification_type": "permission_prompt", "message": SECRET})
        st = self.state()
        self.assertEqual((st["waiting"], st["last_tool"]), ("permission", "Bash"))
        self.assertNotIn(SECRET, json.dumps(st))
        self.run_main(["hook"], {"session_id": SID, "hook_event_name": "PostToolUse", "tool_name": "Bash"})
        self.assertNotIn("waiting", self.state())

    def test_other_notifications_and_bad_session_ids_are_ignored(self):
        self.run_main(["hook"], {"session_id": SID, "hook_event_name": "Notification", "notification_type": "idle_prompt"})
        self.assertFalse((Path(self.tmp.name) / f"{SID}.json").exists())
        self.run_main(["hook"], {"session_id": "../x", "hook_event_name": "Notification", "notification_type": "permission_prompt"})
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_failure_categories(self):
        for code, label in (("rate_limit","limited"), ("authentication_failed","signin"),
                            ("billing_error","billing"), (SECRET,"failed")):
            self.run_main(["hook"], {"session_id": SID, "hook_event_name": "StopFailure",
                                      "error": code, "error_details": SECRET})
            self.assertEqual(self.state()["failure"], label)
            self.assertNotIn(SECRET, json.dumps(self.state()))
            self.run_main(["hook"], {"session_id": SID, "hook_event_name": "UserPromptSubmit"})
            self.assertNotIn("failure", self.state())

    def test_hook_never_prints(self):
        self.assertEqual(self.run_main(["hook"], {"session_id": SID, "hook_event_name": "Stop"}), b"")


if __name__ == "__main__":
    unittest.main()


class UsageTimestampTests(unittest.TestCase):
    def test_each_window_has_its_own_stamp(self):
        with tempfile.TemporaryDirectory() as d:
            h.record("abcd1234", {"waiting": None}, 1000, Path(d))
            data = json.loads((Path(d) / "abcd1234.json").read_text())
            self.assertFalse({"context_updated", "weekly_updated", "session_updated"} & set(data))
            h.record("abcd1234", {"weekly_left": 40.0, "context_left": 20.0}, 2000, Path(d))
            h.record("abcd1234", {"context_left": 19.0}, 3000, Path(d))  # context-only status line
            data = json.loads((Path(d) / "abcd1234.json").read_text())
            self.assertEqual((data["weekly_updated"], data["context_updated"]), (2000, 3000))
            self.assertNotIn("session_updated", data)

    def test_five_hour_window_parsed(self):
        out = h.statusline_fields({"rate_limits": {"five_hour": {"used_percentage": 25, "resets_at": 1797600000},
                                                   "seven_day": {"used_percentage": 60}}})
        self.assertEqual((out["session_left"], out["session_reset"], out["weekly_left"]), (75.0, 1797600000, 40.0))
