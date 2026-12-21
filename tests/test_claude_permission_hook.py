import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wingsdesk.approvals import claude_permission_hook as h

TOKEN = "sk-" + "A" * 40


class FakeResp:
    def __init__(self, status, body):
        self.status, self.body = status, body
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False
    def read(self, n=-1):
        return self.body


def opener_for(reply, status=200, seen=None):
    def opener(req, timeout):
        if seen is not None:
            seen.append((req.full_url, json.loads(req.data), dict(req.header_items()), timeout))
        if isinstance(reply, Exception):
            raise reply
        return FakeResp(status, json.dumps(reply).encode())
    return opener


def run(payload, opener):
    out = io.StringIO()
    rc = h.main(stdin=io.BytesIO(json.dumps(payload).encode()), stdout=out, opener=opener)
    assert rc == 0
    return out.getvalue()


REQ = {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
       "tool_input": {"command": f"curl -H 'Authorization: Bearer {TOKEN}' https://x", "description": "d"}}


class PermissionHookTests(unittest.TestCase):
    def test_allow_is_single_request_allow(self):
        out = json.loads(run(dict(REQ, tool_input={"command":"echo ok"}), opener_for({"decision": "allow"})))
        self.assertEqual(out, {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}})

    def test_deny_carries_owner_feedback(self):
        out = json.loads(run(REQ, opener_for({"decision": "deny", "feedback": "use the queue"})))
        d = out["hookSpecificOutput"]["decision"]
        self.assertEqual(d["behavior"], "deny")
        self.assertIn("use the queue", d["message"])

    def test_everything_else_falls_back_to_terminal(self):
        for opener in (opener_for({"decision": "defer"}), opener_for({}), opener_for(["allow"]),
                       opener_for({"decision": "allow"}, status=403), opener_for(OSError("down")),
                       opener_for({"decision": "ALLOW"})):
            self.assertEqual(run(REQ, opener), "")

    def test_other_events_and_bad_input_do_nothing(self):
        called = []
        self.assertEqual(run({"hook_event_name": "PreToolUse", "tool_name": "Bash"}, opener_for({"decision": "allow"}, seen=called)), "")
        self.assertEqual(run({"hook_event_name": "PermissionRequest"}, opener_for({"decision": "allow"}, seen=called)), "")
        self.assertEqual(called, [])
        out = io.StringIO()
        self.assertEqual(h.main(stdin=io.BytesIO(b"not json"), stdout=out, opener=opener_for({"decision": "allow"})), 0)
        self.assertEqual(out.getvalue(), "")

    def test_request_shape_and_secrets_masked(self):
        seen = []
        run(REQ, opener_for({"decision": "defer"}, seen=seen))
        url, body, headers, timeout = seen[0]
        self.assertTrue(url.endswith("/request"))
        self.assertEqual(body["provider"], "claude")
        self.assertEqual(body["tool"], "Bash")
        self.assertNotIn(TOKEN, body["detail"])
        self.assertIn("[masked]", body["detail"])
        self.assertNotIn("Origin", headers)
        self.assertLessEqual(timeout, 310)

    def test_wait_fits_between_panel_deadline_and_hook_timeout(self):
        # The hook must outlive the panel's 5-minute decision window, and the CLI's hook
        # timeout must outlive the hook, so an unanswered request always falls back to the terminal.
        import inspect
        from wingsdesk.approvals import owner_panel
        from wingsdesk.approvals import owner_setup
        panel = inspect.signature(owner_panel.create_panel).parameters["timeout"].default
        self.assertEqual(panel, 300)
        self.assertGreater(h.WAIT_SECONDS, panel)
        self.assertIn('"timeout": 310', inspect.getsource(owner_setup))
        self.assertGreater(310, h.WAIT_SECONDS)

    def test_long_identifiers_are_not_masked_but_tokens_are(self):
        self.assertNotIn("[masked]", h._mask("python3 -m unittest tests.test_wait_fits_between_panel_deadline_and_hook"))
        self.assertIn("[masked]", h._mask("curl -H x sk-ant-api03-AbCdEf0123456789AbCdEf0123456789xyz"))
        self.assertIn("[masked]", h._mask("git show 4a16246d5c1e9f0b2a7d3e8c6b1f0a9e8d7c6b5a"))
        self.assertIn("[masked]", h._mask("export GH_TOKEN=abc"))
        self.assertIn("[masked]", h._mask("x sk-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA y"))

    def test_reviewable_test_names(self):
        for name in ("test_title_and_tray_follow_waiting", "test_unchanged_polls_and_recovery"):
            data = dict(REQ, tool_input={"command": f"def {name}(self): pass"})
            seen = []
            self.assertIn("allow", run(data, opener_for({"decision": "allow"}, seen=seen)))
            self.assertIn(name, seen[0][1]["detail"])
        for opaque in ("ghp_" + "A"*34, "sk_live_" + "a"*32, "x"*20 + "_" + "Y"*16,
                       "test_title_and_tray_follow_waiting", "test_title_and_tray_follow_waiting_123"):
            data = dict(REQ, tool_input={"command": "echo " + opaque})
            seen = []
            self.assertEqual(run(data, opener_for({"decision": "allow"}, seen=seen)), "")
            self.assertNotIn(opaque, seen[0][1]["detail"])

    def test_masked_action_stays_in_terminal(self):
        self.assertEqual(run(REQ, opener_for({"decision": "allow"})), "")

    def test_codex(self):
        stream = io.StringIO()
        seen = []
        data = dict(REQ, tool_input={"command":"echo ok","description":"Print ok?"})
        h.main(io.BytesIO(json.dumps(data).encode()), stream, opener_for({"decision":"deny"}, seen=seen), "codex")
        self.assertEqual(seen[0][1]["provider"], "codex")
        self.assertIn("Print ok?", seen[0][1]["detail"])
        self.assertEqual(json.loads(stream.getvalue())["hookSpecificOutput"]["decision"]["behavior"], "deny")

    def test_summary_prefers_path_for_file_tools(self):
        self.assertEqual(h.summary("Edit", {"file_path": "/a/b.ts", "old_string": "x"}), "/a/b.ts")
        self.assertEqual(h.summary("Task", {"prompt": "secret plan"}), "Task")

    def test_real_panel_unpaired_defers(self):
        try:
            from fastapi.testclient import TestClient
            from wingsdesk.approvals import owner_panel
        except Exception as e:  # pragma: no cover
            self.skipTest(f"panel deps missing: {e}")
        client = TestClient(owner_panel.create_panel("code", timeout=1), base_url=owner_panel.ORIGIN)

        def opener(req, timeout):
            r = client.post("/request", content=req.data, headers={"Content-Type": "application/json"})
            return FakeResp(r.status_code, r.content)
        self.assertEqual(run(REQ, opener), "")

    def test_private_review_starts_with_the_real_command(self):
        """The window is a program of its own, started without the app's folder on its path."""
        binary = ROOT / ".tools/desktop-qt" / ("Scripts/pythonw.exe" if os.name == "nt" else "bin/python")
        if not binary.is_file():
            self.skipTest("needs the desktop environment")
        with patch.dict(os.environ, {"DISPLAY": os.environ.get("DISPLAY") or ":0"}):
            program = h.review_program()
        self.assertIn("-I", program)
        # The deadline is over: it answers without showing a window, but only after everything is loaded.
        payload = json.dumps(dict(provider="codex", tool="Bash", detail="{}", deadline=0))
        with tempfile.TemporaryDirectory() as elsewhere:
            done = subprocess.run(program, input=payload.encode(), capture_output=True, timeout=60, cwd=elsewhere,
                                  env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        self.assertEqual((done.returncode, done.stdout.strip()), (0, b"deny"), done.stderr.decode()[-600:])


if __name__ == "__main__":
    unittest.main()
