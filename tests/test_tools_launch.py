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
