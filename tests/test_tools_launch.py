import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from wingsdesk.agents import wrapper


class PrivateLaunch(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        key = self.home / "desktop.key"
        key.write_text("test-launch-key", encoding="ascii")
        self.enterContext(patch("wingsdesk.server.gate.key_path", return_value=key))

    def test_registration_retry_warns_once_per_minute_without_request_details(self):
        with patch.object(wrapper.time, "monotonic", side_effect=[1, 6, 61]), patch("builtins.print") as out:
            deadline = 0
            for _ in range(3):
                deadline = wrapper._registration_failure("test", ValueError("secret"), deadline)
            self.assertEqual(out.call_count, 2)
            self.assertIn("ValueError", str(out.call_args_list))
            self.assertNotIn("secret", str(out.call_args_list))

    def test_registration_requires_acknowledgement(self):
        with patch("urllib.request.urlopen") as request, patch.object(wrapper, "_leave") as leave:
            response = request.return_value.__enter__.return_value
            response.read.return_value = b'{"name":"codex","token":"t"}'
            with self.assertRaises(RuntimeError):
                wrapper._register_instance(1, "codex", private_tools=True)
            leave.assert_called_once()
            response.read.return_value = b'{"name":"codex","token":"t","private_tools":true}'
            wrapper._register_instance(1, "codex", private_tools=True)
            self.assertTrue(json.loads(request.call_args.args[0].data)["private_tools"])

    def test_the_fingerprint_follows_program_and_folder(self):
        with patch("urllib.request.urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = b'{"name":"codex","token":"t"}'
            def home(**given):
                wrapper._register_instance(1, "codex", **given)
                return json.loads(request.call_args.args[0].data).get("home")
            first = home(program="codex", folder=self.home)
            self.assertRegex(first, "^[0-9a-f]{64}$")
            self.assertEqual(first, home(program="codex", folder=self.home / "." ))
            self.assertNotIn(home(program="claude", folder=self.home), (first, None))
            self.assertNotIn(home(program="codex", folder=self.home / "other"), (first, None))
            self.assertIsNone(home())
        # The start and the reconnect in both start programs send the value from the settings, not the path found later.
        for file, value in (("wrapper.py", "program=program, "), ("wrapper_api.py", 'program=f"{base_url} {model}", ')):
            source = (Path(wrapper.__file__).parent / file).read_text()
            self.assertEqual(source.count(value), 2, file)
        self.assertEqual((Path(wrapper.__file__).parent / "wrapper.py").read_text().count("    program = "), 1)

    def test_snapshot_including_empty_is_final(self):
        with patch("wingsdesk.agents.tool_servers.selected", side_effect=AssertionError("late read")):
            for servers in ({}, {"docs": {"url": "https://example.org/mcp"}}):
                args, *_ = wrapper._build_provider_launch("codex", {}, "codex", self.home,
                    "http://localhost", [], {}, tools_snapshot=servers)
                self.assertEqual("example.org" in str(args), bool(servers))

    def test_stale_shared_queue_does_not_reach_private_session(self):
        queue = self.home / "codex_queue.jsonl"
        queue.write_text('{"channel":"alpha","prompt":"shared"}\n{"channel":"general","prompt":"local"}\n')
        stop = threading.Event()
        seen = []
        def deliver(prompt):
            seen.append(prompt)
            stop.set()
            return True
        def rules(port, token, channel, job):
            return dict(epoch=1, rules=[], room="room" if channel == "alpha" else "")
        timer = threading.Timer(3, stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        with patch.multiple(wrapper, _fetch_role=lambda *a: "", _fetch_active_rules=rules, _report_rule_sync=Mock()):
            wrapper._queue_watcher(lambda: ("codex", queue), deliver, agent_name="codex", stop_event=stop, private_tools=True)
        self.assertEqual(seen, ["local"])
