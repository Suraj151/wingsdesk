"""An agent that signs in again in the middle of shared work keeps the limit of that work."""
import asyncio
import json
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest import mock

import httpx
from fastapi import FastAPI

from wingsdesk.agents import wrapper
from wingsdesk.server import mcp_bridge as bridge, state
from wingsdesk.server.registry import RuntimeRegistry
from wingsdesk.server.routes import agents


class WorkLimits(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext(ExitStack())
        self.folder = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.registry = RuntimeRegistry(data_dir=str(self.folder))
        self.registry.seed({"codex": {"label": "Codex"}})
        stack.enter_context(mock.patch.multiple(bridge, _CURSORS_FILE=self.folder / "cursors.json", registry=self.registry, store=None,
                                                _work_context={}, _last_read_channel={}, _last_read_job_id={}, _presence={}))
        stack.enter_context(mock.patch.multiple(state, registry=self.registry, store=mock.Mock(), _event_loop=None))

    def register(self, **body):
        async def run():
            app = FastAPI()
            app.include_router(agents.routes)
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://x") as client:
                return await client.post("/api/register", json=dict(base="codex", **body))
        return asyncio.run(run())

    def test_signing_in_again(self):
        work = dict(channel="alpha", job=2, room="r1")
        inst = self.register(work=work).json()
        self.assertEqual(bridge._work_context[bridge._key(inst)], ("alpha", 2, "r1"))
        self.assertEqual(self.register().json()["name"], "codex-2")
        self.assertEqual(len(bridge._work_context), 1, "a new agent has no limit")

    def test_bad_work_registers_nobody(self):
        for bad in ([], "alpha", {}, dict(channel="", job=0, room="r"), dict(channel="a", job=True, room="r"), dict(channel="a", job=-1, room="r"),
                    dict(channel="a" * 201, job=0, room="r"), dict(channel="a", job=0, room=None)):
            self.assertEqual(self.register(work=bad).status_code, 400, bad)
        self.assertEqual(self.registry.get_all(), {})

    def test_a_limit_that_is_not_saved_registers_nobody(self):
        with mock.patch.object(bridge, "_save_work", side_effect=OSError("disk full")):
            self.assertEqual(self.register(work=dict(channel="alpha", job=0, room="r1")).status_code, 503)
        self.assertEqual(self.registry.get_all(), {})

    def test_a_damaged_file_limits_every_agent_that_may_return(self):
        inst = self.register().json()
        (self.folder / "work_limits.json").write_text("[[1]]")
        fresh = RuntimeRegistry(data_dir=str(self.folder))
        with mock.patch.multiple(bridge, registry=fresh, _work_context={}):
            bridge._load_cursors()
            self.assertTrue(bridge._work_context[bridge._key(inst)])

    def test_no_tool_tells_which_private_channels_there_are(self):
        """For an agent in shared work an existing private channel and an invented one look the same, in every tool."""
        inst = self.register(work=dict(channel="alpha", job=0, room="r1")).json()
        inst = self.registry.get_instance(inst["name"])
        name, ctx = inst["name"], mock.Mock()
        calls = dict(
            chat_send=lambda c: bridge.chat_send(name, "hi", channel=c, ctx=ctx),
            chat_send_job=lambda c: bridge.chat_send(name, "hi", channel=c, job_id=1, ctx=ctx),
            chat_read=lambda c: bridge.chat_read(name, channel=c, ctx=ctx),
            chat_read_job=lambda c: bridge.chat_read(name, channel=c, job_id=1, ctx=ctx),
            chat_resync=lambda c: bridge.chat_resync(name, channel=c, ctx=ctx),
            chat_join=lambda c: bridge.chat_join(name, channel=c, ctx=ctx),
            chat_rules=lambda c: bridge.chat_rules("list", sender=name, channel=c, ctx=ctx),
            chat_rules_new=lambda c: bridge.chat_rules("propose", sender=name, rule="x", channel=c, ctx=ctx),
            chat_summary=lambda c: bridge.chat_summary("read", sender=name, channel=c, ctx=ctx),
            chat_propose_job=lambda c: bridge.chat_propose_job(name, "t", "b", channel=c, ctx=ctx),
            chat_channel_work=lambda c: bridge.chat_channel_work(name, c, "job", "list", ctx=ctx),
            chat_read_review=lambda c: asyncio.run(bridge.chat_read_review(1, c, ctx=ctx)),
            chat_workspace=lambda c: asyncio.run(bridge.chat_workspace("list", c, ctx=ctx)),
            chat_team_work=lambda c: asyncio.run(bridge.chat_team_work(c, ctx=ctx)),
            chat_show_changes=lambda c: asyncio.run(bridge.chat_show_changes("t", "p", "f", [], channel=c, ctx=ctx)),
            chat_explain_file=lambda c: asyncio.run(bridge.chat_explain_file("t", "s", [], channel=c, ctx=ctx)),
        )
        store = mock.Mock(get_recent=mock.Mock(return_value=[]), get_since=mock.Mock(return_value=[]))
        with mock.patch.multiple(bridge, store=store, room_settings={"channels": ["general", "private-plans"]}, jobs=mock.Mock(), rules=mock.Mock(),
                                 summaries=mock.Mock(), _authenticated_instance=lambda c: inst, _resolve_tool_identity=lambda *a, **k: (name, None)):
            for tool, call in calls.items():
                with self.subTest(tool):
                    real, invented = call("private-plans"), call("no-such-place")
                    self.assertTrue(real.startswith("Error"), real)
                    self.assertEqual(real.replace("private-plans", "X"), invented.replace("no-such-place", "X"))
                    self.assertNotIn("private-plans", invented)
            self.assertNotIn("private-plans", bridge.chat_channels(ctx=ctx))
            self.assertNotIn("private-plans", bridge.chat_who())
        store.add.assert_not_called()

    def test_the_terminal_remembers_its_shared_work(self):
        queue = self.folder / "codex_queue.jsonl"
        work, seen = {}, []
        for room, channel, job in (("r1", "alpha", 3), (None, "general", None)):
            queue.write_text(json.dumps(dict(channel=channel, **({"job_id": job} if job else {}))) + "\n")
            stop = threading.Event()

            def deliver(prompt):
                seen.append(dict(work))  # already there when the agent gets its task
                stop.set()
                return True
            rules = dict(epoch=1, rules=[], **({"room": room} if room else {}))
            with mock.patch.multiple(wrapper, _fetch_role=lambda *a: "", _fetch_active_rules=lambda *a: rules, _report_rule_sync=mock.Mock()):
                wrapper._queue_watcher(lambda: ("codex", queue), deliver, agent_name="codex", stop_event=stop, shared_work=work)
        self.assertEqual(seen, [dict(channel="alpha", job=3, room="r1"), {}])


if __name__ == "__main__":
    unittest.main()
