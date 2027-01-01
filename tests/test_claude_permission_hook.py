import hmac
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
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


class ReadWithoutQuestionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.room = self.data / "desktop-room"
        self.room.mkdir()
        self.marker = self.data / "desktop-pairing.json"
        self.marker.write_text('{"chat_access": true}')
        place = patch.object(h, "_data_dir", lambda: self.data, create=True)
        place.start()
        self.addCleanup(place.stop)

    def ask(self, tool="chat_workspace", provider="codex", cwd=None, server="mcp__wingsdesk__", **tool_input):
        """(what the hook answers, how often the owner was asked). The owner says no."""
        seen, out = [], io.StringIO()
        payload = {"hook_event_name": "PermissionRequest", "tool_name": server + tool,
                   "cwd": str(cwd or self.room), "tool_input": tool_input}
        h.main(stdin=io.BytesIO(json.dumps(payload).encode()), stdout=out,
               opener=opener_for({"decision": "deny"}, seen=seen), provider=provider)
        return json.loads(out.getvalue())["hookSpecificOutput"]["decision"]["behavior"], len(seen)

    def test_reading_is_allowed_without_asking(self):
        for provider in ("codex", "claude"):
            for action in ("files", "read", "changes", "diff", "find", "search", "versions", "compare", "discussion"):
                with self.subTest(provider=provider, action=action):
                    self.assertEqual(self.ask(provider=provider, action=action, path="a.c"), ("allow", 0))
            for tool in ("chat_team_work", "chat_read_review"):
                with self.subTest(provider=provider, tool=tool):
                    self.assertEqual(self.ask(tool, provider, channel="x"), ("allow", 0))

    def test_everything_else_still_asks(self):
        for action in ("list", "change", "copy", "ask", "answer", "once", "always", "ask_again", "new", "DIFF", " diff", "", None, ["diff"]):
            with self.subTest(action=action):
                self.assertEqual(self.ask(action=action), ("deny", 1))
        self.assertEqual(self.ask(), ("deny", 1))
        for tool in ("chat_workspace_x", "chat_download_attachment", "chat_start_session"):
            self.assertEqual(self.ask(tool, action="diff"), ("deny", 1))
        self.assertEqual(self.ask(server="mcp__other__", action="diff"), ("deny", 1))

    def test_only_in_the_room_and_with_consent(self):
        self.assertEqual(self.ask(cwd=self.data, action="diff"), ("deny", 1))
        for text in ("{}", '{"chat_access": false}', '{"chat_access": "yes"}', "[]", "broken"):
            with self.subTest(marker=text):
                self.marker.write_text(text)
                self.assertEqual(self.ask(action="diff"), ("deny", 1))
        self.marker.unlink()
        self.assertEqual(self.ask(action="diff"), ("deny", 1))

    def test_a_broken_installation_asks(self):
        with patch.object(h, "_data_dir", side_effect=RuntimeError, create=True):
            self.assertEqual(self.ask(action="diff"), ("deny", 1))

    def test_consent_texts_name_reading_workspaces(self):
        for name in ("desktop/first_run.py", "desktop/agents.py", "approvals/setup.py"):
            text = (ROOT / "wingsdesk" / name).read_text(encoding="utf-8")
            self.assertIn("read workspaces they already have access to", text)
            self.assertNotIn("six chat tools", text)


@unittest.skipUnless(os.name == "posix", "the hooks are set up on Linux and macOS")
class RegisteredCommandTests(unittest.TestCase):
    """The command that setup writes for the CLIs, started as they do: from the room, which holds a folder named like our package."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.app, self.asked = self.home / "program", []
        shutil.copytree(ROOT / "wingsdesk", self.app / "wingsdesk", ignore=lambda d, names: [
            n for n in names if n == "__pycache__" or not (n.endswith(".py") or Path(d, n).is_dir())])
        shutil.copy(ROOT / "claude_permission_hook.py", self.app)
        self.room = self.app / "data/desktop-room"
        (self.room / "wingsdesk").mkdir(parents=True)
        self.planted = self.home / "planted"
        (self.room / "wingsdesk/__init__.py").write_text(f"open({str(self.planted)!r}, 'w').close()")
        key = self.home / ".local/state/wingsdesk/owner-session.key"
        key.parent.mkdir(parents=True)
        key.write_bytes(b"k" * 32)
        asked = self.asked

        class Panel(http.server.BaseHTTPRequestHandler):  # the owner says no, signed like the real panel
            def do_POST(self):
                asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                raw = b'{"decision": "deny"}'
                self.send_response(200)
                self.send_header("X-Reply", hmac.digest(b"k" * 32, self.headers["X-Nonce"].encode() + raw, "sha256").hex())
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *_):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Panel)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        copy = self.app / "wingsdesk/approvals/claude_permission_hook.py"
        text = copy.read_text(encoding="utf-8")
        self.assertEqual(text.count('HTTPConnection("127.0.0.1", 8312,'), 1)  # never the app that runs on this computer
        copy.write_text(text.replace('HTTPConnection("127.0.0.1", 8312,', f'HTTPConnection("127.0.0.1", {server.server_port},'), encoding="utf-8")

    def start(self, provider, action, consent=True):
        """(what the CLI is told, how often the owner was asked)"""
        from wingsdesk.approvals import owner_setup
        (self.app / "data/desktop-pairing.json").write_text(json.dumps({"chat_access": consent}))
        with patch.object(owner_setup, "ROOT", self.app):
            rules = json.loads(owner_setup.setup(self.room, provider).read_text())["hooks"]["PermissionRequest"]
        payload = {"hook_event_name": "PermissionRequest", "tool_name": h.WORKSPACE_TOOL, "cwd": str(self.room),
                   "tool_input": {"action": action, "path": "a.c"}}
        env = {k: v for k, v in os.environ.items() if not k.startswith("PYTHON")} | {"HOME": str(self.home)}
        self.asked.clear()
        done = subprocess.run(rules[0]["hooks"][0]["command"], shell=True, input=json.dumps(payload).encode(),
                              capture_output=True, timeout=60, cwd=self.room, env=env)
        self.assertEqual((done.returncode, done.stderr), (0, b""))
        self.assertFalse(self.planted.exists(), "code from the project folder was run")
        return json.loads(done.stdout)["hookSpecificOutput"]["decision"]["behavior"], len(self.asked)

    def test_as_the_agents_start_it(self):
        for provider in ("codex", "claude"):
            with self.subTest(provider=provider):
                self.assertEqual(self.start(provider, "diff"), ("allow", 0))
                self.assertEqual(self.start(provider, "change"), ("deny", 1))
                self.assertEqual(self.start(provider, "diff", consent=False), ("deny", 1))


if __name__ == "__main__":
    unittest.main()
