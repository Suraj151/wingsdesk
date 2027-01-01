import unittest
from wingsdesk.agents.wrapper import _pending_prompt
from wingsdesk.server.routes.rules import _prioritize_replies


class Prompt(unittest.TestCase):
    def test_before_limit(self):
        rows = [dict(id=i, request=i, words="asked", phase="work") for i in range(10)]
        data = dict(pending_total=len(rows))
        _prioritize_replies(data, rows, [dict(message_id=9, since=100)])
        self.assertEqual([r["request"] for r in data["pending_tasks"]], [9,0,1,2,3,4])
        text = _pending_prompt(data)
        self.assertTrue(text.startswith("Reply refused before delivery for message 9 since"))
        self.assertIn("(+4 more)", text)
        self.assertIn("reply_to=9", text)
        self.assertEqual(_pending_prompt(dict(data, pending_tasks=[])), "")

    def test_unrelated_request_is_hidden(self):
        data = dict(pending_tasks=[dict(id=1, request=1, words="asked", phase="work")],
                    owed_replies=[dict(message_id=9, since=100)])
        self.assertNotIn("refused", _pending_prompt(data))


class Restart(unittest.TestCase):
    def test_guest_job_after_restart(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from types import SimpleNamespace
        from unittest.mock import patch
        from wingsdesk.server import mcp_bridge as bridge, state, owed_replies
        from wingsdesk.server.expectations import ExpectationStore
        from wingsdesk.server.routes import shared

        inst = dict(name="codex", identity_id="i", epoch=2)
        channel = "shared-a"
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "requests.json"
            msg = dict(id=17, sender="alice", text="@codex report", channel=channel, timestamp=100.0)
            ExpectationStore(path).ledger(channel, "room", 7).assigned(channel, msg, "codex")
            local = SimpleNamespace(rows=lambda key: [dict(registration="i:2", offer="yes")], includes=lambda key, name: name == "codex")
            guest = SimpleNamespace(local=local, current=lambda key: SimpleNamespace(channel_id="room"))
            with (patch.object(shared, "guest", guest),
                  patch.object(state, "expectations", ExpectationStore(path)),
                  patch.multiple(bridge, _authenticated_instance=lambda ctx: inst,
                                 _resolve_tool_identity=lambda *a, **kw: ("codex", None),
                                 _work_context={("i", 2): ("other", 1, "elsewhere")},
                                 owed_folder=lambda: folder)):
                result = bridge.chat_send("codex", "reply", choices=[], channel=channel, job_id=7, reply_to=msg["id"])
                self.assertTrue(result.startswith("Error:"), result)
                self.assertEqual(owed_replies.listed(folder, ("i", 2), channel, "room", 0), [])
                self.assertEqual([r["message_id"] for r in bridge.owed_for_prompt(inst, channel, 7)], [msg["id"]])
                local.includes = lambda key, name: False
                self.assertEqual(bridge.owed_for_prompt(inst, channel, 7), [])


class OfflineJob(unittest.IsolatedAsyncioTestCase):
    async def test_unavailable_thread_then_reconnect(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch, AsyncMock
        from fastapi import HTTPException
        from wingsdesk.server import mcp_bridge as bridge, state, owed_replies
        from wingsdesk.server.expectations import ExpectationStore
        from wingsdesk.server.routes import rules

        channel = "shared-a"
        inst = dict(name="codex", identity_id="i", epoch=2)
        request = SimpleNamespace(query_params=dict(channel=channel, job_id="7"))
        active = dict(room="room", rules=[])
        msg = dict(id=17, sender="alice", text="@codex report", channel=channel, timestamp=100.0)
        fetch = AsyncMock(side_effect=[active, HTTPException(503, "offline"), active,
                                       dict(status="open", messages=[msg])])
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            points = ExpectationStore(folder / "requests.json")
            points.ledger(channel, "room", 7).assigned(channel, msg, "codex")
            owed_replies.note(folder, ("i", 2), channel, 17, 100, "room", 7)
            with (patch.multiple(state, expectations=points, room_settings={},
                                 rules=SimpleNamespace(active_list=lambda *args: dict(rules=[]))),
                  patch("wingsdesk.server.security._resolve_authenticated_agent", return_value=inst),
                  patch("wingsdesk.server.routes.channel_work.execute", fetch),
                  patch("wingsdesk.server.task_context.describe", return_value=""),
                  patch.object(rules, "_catch_up_team_job", AsyncMock(return_value="")),
                  patch.multiple(bridge, bind_work=lambda *args: None, get_all_roles=lambda: {},
                                 owed_folder=lambda: folder)):
                offline = json.loads((await rules.get_active_rules(request)).body)
                self.assertNotIn("owed_replies", offline)
                online = json.loads((await rules.get_active_rules(request)).body)
                self.assertEqual(online.get("owed_replies"), [dict(message_id=17, since=100)])


class MemberReply(unittest.TestCase):
    def test_only_positive_member_targets_reach_the_guest(self):
        from unittest.mock import patch
        from wingsdesk.server import mcp_bridge as bridge

        inst = dict(name="codex", identity_id="i", epoch=2)
        with (patch.multiple(bridge, _authenticated_instance=lambda ctx: inst,
                             _resolve_tool_identity=lambda *a, **kw: ("codex", None),
                             _work_context={}, owed_folder=lambda: None),
              patch.object(bridge, "_member_tool", return_value="Sent to team") as member):
            for args, target in [({}, None), ({"reply_to": -1}, None),
                                 ({"reply_to": 0}, None), ({"reply_to": 1}, 1)]:
                with self.subTest(args=args):
                    result = bridge.chat_send("codex", "answer", choices=[], channel="shared-a", **args)
                    self.assertEqual(result, "Sent to team")
                    self.assertEqual(member.call_args.kwargs["reply_to"], target)
