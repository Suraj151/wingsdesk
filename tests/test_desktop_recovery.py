"""No production room or CLI. All listeners and data belong to these tests."""
import asyncio
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from wingsdesk.desktop import main as d
from wingsdesk.desktop import rooms
from wingsdesk.approvals import claude_permission_hook as hook


class Lifecycle(unittest.TestCase):
    def test_cancel_and_changed_identity(self):
        conflict = rooms.Conflict("Another room", "first")
        s = d.Server({})
        with patch.object(d, "is_chat", return_value=False) as check:
            self.assertFalse(rooms.recover(s, conflict, lambda _: None))
            check.assert_not_called()
            with self.assertRaises(d.StartupError):
                rooms.recover(s, conflict, lambda _: "reuse")
            check.assert_called_once_with(s.port, expected_tag="first")
            self.assertFalse(s.guest)

    def test_never_stop_unknown_or_replaced_service(self):
        s = d.Server({})
        with patch.object(rooms, "managed_pid", return_value=222), patch.object(rooms.subprocess, "run") as run:
            for s.service_pid in (None, 111):
                with self.assertRaises(d.StartupError):
                    rooms.control(s, False)
            run.assert_not_called()

    def test_service_only(self):
        s = d.Server({})
        s.service_pid = 111
        with patch.object(rooms, "managed_pid", side_effect=[111, 222, 222]), patch.object(rooms.subprocess, "run") as run, patch.object(d, "is_chat", return_value=True), patch.object(d, "listening", return_value=True):
            rooms.control(s, True)
            self.assertEqual(s.service_pid, 222)
            rooms.control(s, False)
            self.assertEqual([c.args[0] for c in run.call_args_list], [
                ["systemctl", "--user", op, rooms.UNIT] for op in ("restart", "stop")])

    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_LOCAL_SERVER") == "1", "local server opt-in")
    def test_two_rooms(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ):
            socks = [socket.socket() for _ in range(3)]
            for sock in socks:
                sock.bind(("127.0.0.1", 0))
            web, http, sse = [str(s.getsockname()[1]) for s in socks]
            for sock in socks:
                sock.close()
            os.environ.update(WINGSDESK_DATA_DIR=tmp, WINGSDESK_PORT=web,
                              WINGSDESK_MCP_HTTP_PORT=http, WINGSDESK_MCP_SSE_PORT=sse,
                              WINGSDESK_UPLOAD_DIR=tmp+"/uploads")
            first = d.Server(d.load_config(d.ROOT))
            second = None
            try:
                first.start()
                pid = first.child.pid
                other = Path(tmp)/"second"
                os.environ["WINGSDESK_DATA_DIR"] = str(other)
                guest = d.Server(d.load_config(d.ROOT))
                with self.assertRaises(rooms.Conflict) as caught:
                    guest.start()
                self.assertTrue(rooms.recover(guest, caught.exception, lambda _: "reuse"))
                self.assertTrue(guest.guest)
                guest.close()
                self.assertEqual(first.child.pid, pid)
                self.assertTrue(d.is_chat(first.port, first.data))
                second = d.Server(d.load_config(d.ROOT))
                self.assertEqual(rooms.recover(second, caught.exception, lambda _: "separate"), "again")
                self.assertTrue(set([first.port,*first.mcp]).isdisjoint([second.port,*second.mcp]))
                second.start()
                self.assertTrue(d.is_chat(second.port, other))
                old = second.child.pid
                rooms.control(second, True)
                self.assertNotEqual(second.child.pid, old)
                self.assertTrue(d.is_chat(second.port, other))
                rooms.control(second, False)
                self.assertFalse(d.listening(second.port))
                self.assertTrue(d.is_chat(first.port, first.data))
            finally:
                if second:
                    second.close()
                first.close()


class Review(unittest.TestCase):
    def test_review_requires_real_answer(self):
        import io, json
        payload = json.dumps(dict(hook_event_name="PermissionRequest",tool_name="Bash",
                                  tool_input={"command":"echo " + "a"*48})).encode()
        for choice, native, expected in [("deny","allow","deny"),("allow","allow",None),
                                         ("review","allow","allow"),("review","deny","deny"),
                                         ("review",None,None),("defer","allow",None)]:
            out = io.StringIO()
            with patch.object(hook, "review_program", return_value=["synthetic"]), patch.object(
                    hook, "ask_panel", return_value={"decision":choice}) as panel, patch.object(
                    hook, "review_locally", return_value={"decision":native} if native else None) as review:
                hook.main(io.BytesIO(payload), out)
                self.assertNotIn("a"*48, panel.call_args.args[1])
                self.assertEqual(review.called, choice=="review")
                if expected:
                    self.assertEqual(json.loads(out.getvalue())["hookSpecificOutput"]["decision"]["behavior"], expected)
                else:
                    self.assertEqual(out.getvalue(), "")

    def test_expiry_and_failure_never_allow(self):
        with patch.object(hook.subprocess, "run", side_effect=OSError) as run:
            self.assertIsNone(hook.review_locally([], "codex", "Mock", "private", time.monotonic()-1))
            run.assert_not_called()
            self.assertIsNone(hook.review_locally([], "codex", "Mock", "private", time.monotonic()+10))
            self.assertNotIn("private", str(run.call_args.args))


class Broker(unittest.IsolatedAsyncioTestCase):
    async def test_private_review_only_for_capable_hook(self):
        import httpx
        from wingsdesk.approvals import owner_panel as op
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=op.create_panel("fixture", 3)),base_url=op.ORIGIN) as c:
            headers = {"Origin": op.ORIGIN}
            session = await c.post("/pair", headers=headers, json={"code":"fixture"})
            headers["X-Owner"] = session.json()["owner"]
            for capable in (True,False):
                req = asyncio.create_task(c.post("/request",json={"provider":"codex","tool":"Bash","detail":"[masked]","review":capable}))
                for _ in range(30):
                    await asyncio.sleep(.01)
                    records = (await c.get("/pending", headers=headers)).json()
                    if records: break
                async def decide(action):
                    return (await c.post("/decide",headers=headers,json={"id":records[0]["id"],"decision":action})).status_code
                self.assertEqual(await decide("allow"),400)
                self.assertEqual(await decide("review"),200 if capable else 400)
                if not capable:
                    self.assertEqual(await decide("deny"),200)
                self.assertEqual((await req).json()["decision"],"review" if capable else "deny")
                self.assertEqual(await decide("review"),409)
