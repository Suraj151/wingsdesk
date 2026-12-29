"""Saved history must stay distinguishable from live chat and presence updates."""
import asyncio
import json
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk.server import broadcast, state
from wingsdesk.server.routes import uploads, ws
from fastapi import WebSocketDisconnect
from wingsdesk.server.store import MessageStore


class HistoryDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.messages = MessageStore(str(root / 'messages.jsonl'))
        empty = Mock()
        empty.list_all.return_value = []
        agents = Mock()
        agents.get_status.return_value = {}
        router = Mock()
        router.is_paused.return_value = False
        self.settings = {'channels': ['general', 'work'], 'history_limit': 'all'}
        for name, value in {'store': self.messages, 'rules': empty, 'jobs': empty,
                            'schedules': empty, 'registry': None, 'config': {},
                            'agent_hats': {}, 'agents': agents, 'router': router,
                            'room_settings': self.settings, 'session_token': 'test',
                            'ws_clients': set()}.items():
            self.stack.enter_context(patch.object(state, name, value))

    def test_socket_addresses(self):
        from wingsdesk.server.gate import local_socket
        for host in ("127.0.0.1:8300", "localhost:8300", "[::1]:8300", "other:8300", "localhost:8301", ""):
            for origin in (None, "http://" + host, "https://" + host, "http://other:8300"):
                for native in (False, True):
                    headers = {"host": host}
                    if origin is not None:
                        headers["origin"] = origin
                    allowed = host in ("127.0.0.1:8300", "localhost:8300", "[::1]:8300")
                    want = allowed and ((native and origin is None) or origin == "http://" + host)
                    self.assertEqual(local_socket(Mock(headers=headers), 8300, native=native), want)

    def test_startup_reports_unreadable_tasks_without_details(self):
        from unittest.mock import AsyncMock
        send = AsyncMock()
        socket = Mock(headers={"host": "localhost:8300", "sec-websocket-protocol": "wingsdesk, session.test"},
                      scope={"subprotocols": ["wingsdesk", "session.test"]}, query_params={},
                      accept=AsyncMock(), send_text=send, receive_text=AsyncMock(side_effect=WebSocketDisconnect()))
        with patch.object(state, "expectations", Mock(has_unreadable_tasks=Mock(return_value=True))):
            asyncio.run(ws.websocket_endpoint(socket))
        frames = [json.loads(call.args[0]) for call in send.call_args_list]
        self.assertEqual([f["task_warning"] for f in frames if f["type"] == "jobs"], [True])

    def test_expired_browser_negotiates_protocol_to_receive_reload_code(self):
        from unittest.mock import AsyncMock
        expired = Mock(headers={"origin": "http://localhost:8300", "host": "localhost:8300",
                                "sec-websocket-protocol": "wingsdesk, session.expired"},
                       scope={"subprotocols": ["wingsdesk", "session.expired"]},
                       accept=AsyncMock(), close=AsyncMock())
        asyncio.run(ws.websocket_endpoint(expired))
        expired.accept.assert_awaited_once_with(subprotocol="wingsdesk")
        self.assertEqual(expired.close.await_args.kwargs["code"], 4003)
        self.assertFalse(state.ws_clients)

    def test_pre_update_query_session_gets_reload_close_code(self):
        from unittest.mock import AsyncMock
        old = Mock(headers={"origin": "http://localhost:8300", "host": "localhost:8300"},
                   query_params={"token": "test"}, scope={"subprotocols": []},
                   accept=AsyncMock(), close=AsyncMock())
        asyncio.run(ws.websocket_endpoint(old))
        old.accept.assert_awaited_once_with()
        self.assertEqual(old.close.await_args.kwargs["code"], 4003)
        self.assertFalse(state.ws_clients)

    def test_one_look_for_all_channels_gives_what_one_look_for_each_gave(self):
        import random
        pick = random.Random(3)
        for i in range(600):
            self.messages.add("ana", f"m{i}", msg_type=pick.choice(["chat", "chat", "leave", "system"]), channel=pick.choice(["general", "work", "gone", "a", "b"]), _bulk=True)
        self.messages._messages[5].pop("channel")          # written by an old version
        self.messages._messages[9]["channel"] = ["work"]   # damaged by hand
        self.messages._messages[12]["channel"] = None
        for channels in (["general", "work"], ["b", "empty", "a", "general"], ["empty"], []):
            for count in (1, 7, 100, 10000):
                with self.subTest(channels=channels, count=count):
                    self.assertEqual(self.messages.get_recent_of(channels, count),
                                     [m for c in channels for m in self.messages.get_recent(count, channel=c)])

    def test_malformed_frames_do_not_disconnect_or_store_garbage(self):
        frames = ["{", "null", "false", "[]", "42", '"bad"']
        for key in ("text", "channel", "attachments", "reply_to", "sender"):
            for value in (True, [None], {"invalid": 1}):
                frames.append(json.dumps({"type": "message", "text": "bad", key: value}))
        frames.append(json.dumps({"type": "message", "text": "ok", "reply_to": "7"}))
        self_test = self

        class Socket:
            headers = {"host": "localhost:8300", "sec-websocket-protocol": "wingsdesk, session.test"}
            scope = {"subprotocols": ["wingsdesk", "session.test"]}
            query_params = {}
            async def accept(self, subprotocol=None): pass
            async def send_text(self, raw): pass
            async def send_json(self, event): self_test.assertEqual(event["type"], "error")  # a wrong value is answered in words
            async def receive_text(self):
                if frames:
                    return frames.pop(0)
                raise WebSocketDisconnect()
        asyncio.run(ws.websocket_endpoint(Socket()))
        self.assertEqual([(m["text"], m["reply_to"]) for m in self.messages.get_recent(10)], [("ok", 7)])

    def test_reconnect_waves_keep_order_and_release_writers(self):
        import gc
        import weakref
        sockets = weakref.WeakSet()

        class Page:
            headers = {"host": "localhost:8300", "sec-websocket-protocol": "wingsdesk, session.test"}
            scope = {"subprotocols": ["wingsdesk", "session.test"]}
            query_params = {}
            def __init__(self):
                sockets.add(self)
                self.ready = asyncio.Event()
                self.disconnect = asyncio.Event()
                self.ids = []

            async def accept(self, subprotocol=None): pass

            async def receive_text(self):
                self.ready.set()
                await self.disconnect.wait()
                raise WebSocketDisconnect()

            async def send_text(self, raw):
                frame = json.loads(raw)
                if frame["type"] == "message":
                    self.ids.append(frame["data"]["id"])

        async def wave():
            pages = [Page() for _ in range(12)]
            tasks = [asyncio.create_task(ws.websocket_endpoint(page)) for page in pages]
            await asyncio.gather(*(page.ready.wait() for page in pages))
            for i in range(100):
                await broadcast.broadcast({"id": i, "text": "synthetic"})
            for page in pages:
                page.disconnect.set()
            await asyncio.gather(*tasks)
            for page in pages:
                self.assertEqual(page.ids, list(range(100)))
            self.assertFalse(state.ws_clients)

        async def run():
            for _ in range(20):
                await wave()
            await asyncio.sleep(0)
            gc.collect()
            self.assertEqual(len(sockets), 0)
            self.assertEqual(asyncio.all_tasks(), {asyncio.current_task()})

        asyncio.run(asyncio.wait_for(run(), 30))

    def test_failed_initialization_releases_page(self):
        with patch.object(self.messages, 'get_todos', side_effect=RuntimeError('init')):
            with self.assertRaisesRegex(RuntimeError, 'init'):
                self.read_connection()
        self.assertFalse(state.ws_clients)

    def test_cancel_with_stalled_writer(self):
        async def run():
            ready = asyncio.Event()
            class Socket:
                headers = {"host": "localhost:8300", "sec-websocket-protocol": "wingsdesk, session.test"}
                scope = {"subprotocols": ["wingsdesk", "session.test"]}
                query_params = {}
                async def accept(self, subprotocol=None): pass
                async def receive_text(self):
                    ready.set()
                    await asyncio.Event().wait()
                async def send_text(self, raw):
                    await asyncio.Event().wait()
            task = asyncio.create_task(ws.websocket_endpoint(Socket()))
            await asyncio.wait_for(ready.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 2)
            self.assertFalse(state.ws_clients)
            self.assertEqual(asyncio.all_tasks(), {asyncio.current_task()})
        asyncio.run(run())

    def test_upload_cleanup_only_removes_own_files(self):
        from unittest.mock import AsyncMock
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'fixed.png'
            upload = Mock(filename='tiny.png', read=AsyncMock())
            state.config['images'] = {'upload_dir': folder, 'max_size_mb': 4 / 1048576}
            with patch.object(uploads.uuid, 'uuid4', return_value=Mock(hex='fixed')):
                for failure in ([b'12345'], [b'12', asyncio.CancelledError()]):
                    upload.read.side_effect = failure
                    if len(failure) == 1:
                        self.assertEqual(asyncio.run(uploads.upload_image(upload, None)).status_code, 413)
                    else:
                        with self.assertRaises(asyncio.CancelledError):
                            asyncio.run(uploads.upload_image(upload, None))
                    self.assertFalse(target.exists())
                upload.read.side_effect = [b'1234', b'']
                self.assertEqual(asyncio.run(uploads.upload_image(upload, None)).status_code, 200)
                with self.assertRaises(FileExistsError):
                    asyncio.run(uploads.upload_image(upload, None))
                self.assertEqual(target.read_bytes(), b'1234')

    def read_connection(self, interrupt=False):
        frames = []
        class Socket:
            headers = {"host": "localhost:8300", "sec-websocket-protocol": "wingsdesk, session.test"}
            scope = {"subprotocols": ["wingsdesk", "session.test"]}
            query_params = {}
            interrupted = False
            async def accept(self, subprotocol=None): pass
            async def receive_text(self): raise WebSocketDisconnect()
            async def send_text(socket, raw):
                event = json.loads(raw)
                frames.append(event)
                if interrupt and event['type'] == 'history' and not socket.interrupted:
                    socket.interrupted = True
                    # A normal presence update and new message arrive mid-replay.
                    await broadcast.broadcast_status()
                    live = self.messages.add('Ben', 'Live message', channel='work')
                    await broadcast.broadcast(live)
        asyncio.run(ws.websocket_endpoint(Socket()))
        self.assertFalse(state.ws_clients)
        return frames

    def test_live_message_and_status_do_not_change_history_boundary(self):
        saved = [self.messages.add('Ben', f'Message {i}', channel='work' if i % 2 else 'general',
                                  timestamp=100 + i, _bulk=True) for i in range(205)]
        frames = self.read_connection(interrupt=True)
        batches = [f['messages'] for f in frames if f['type'] == 'history']
        self.assertEqual([len(b) for b in batches], [100, 100, 5])
        self.assertEqual([m for batch in batches for m in batch], saved)
        end = next(i for i, f in enumerate(frames) if f['type'] == 'history_complete')
        self.assertTrue(any(f['type'] == 'status' for f in frames[:end]))
        live = [f['data'] for f in frames if f['type'] == 'message']
        self.assertEqual([m['text'] for m in live], ['Live message'])
        self.assertEqual(sum(f['type'] == 'history_complete' for f in frames), 1)
        self.assertEqual(len(self.messages.get_recent(1000)), 206)

    def test_empty_history_still_completes(self):
        frames = self.read_connection()
        self.assertFalse(any(f['type'] == 'history' for f in frames))
        self.assertEqual(sum(f['type'] == 'history_complete' for f in frames), 1)

    def test_history_setting_is_applied_per_channel_without_deleting_messages(self):
        self.settings['history_limit'] = '3'
        for i in range(12):
            self.messages.add('Ben', f'Message {i}', channel='work' if i % 2 else 'general',
                              timestamp=100 + i, _bulk=True)
        frames = self.read_connection()
        saved = [m for f in frames if f['type'] == 'history' for m in f['messages']]
        self.assertEqual([m['id'] for m in saved], list(range(6, 12)))
        self.assertEqual(len(self.messages.get_recent(1000)), 12)

    def test_older_pages_keep_limits_and_channel_boundaries(self):
        for i in range(4200):
            self.messages.add('Ben', str(i), channel='general' if i % 2 else 'work', _bulk=True)
        for limit in (None, 1201, 1000, 1):
            rows, more = self.messages.history_page(['work', 'general'], limit)
            ids = [m['id'] for m in rows if m['channel'] == 'work']
            self.assertLessEqual(len(ids), 1000)
            while 'work' in more:
                before, left = more['work']
                page, more = self.messages.history_page(['work'], left, before)
                self.assertTrue(all(m['channel'] == 'work' for m in page))
                ids = [m['id'] for m in page] + ids
            self.assertEqual(ids, list(range(0, 4200, 2))[-(limit or 2100):])

    def test_large_board_drains_before_the_next_startup_event(self):
        jobs = [dict(id=i, title='item' * 500) for i in range(12)]
        with patch.object(ws, '_PAGE_QUEUE_BYTES', 4096), patch.object(state, 'jobs', Mock(list_all=lambda: jobs, backup=None)):
            frames = self.read_connection()
        self.assertEqual([f['data'] for f in frames if f['type']=='jobs'], [jobs])
        self.assertEqual(sum(f['type']=='history_complete' for f in frames), 1)


if __name__ == '__main__':
    unittest.main()
