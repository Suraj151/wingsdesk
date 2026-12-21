"""Decision card replies use ordinary chat persistence and per-channel routing."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from wingsdesk.server import state
from wingsdesk.server.routes import cards
from wingsdesk.server.store import MessageStore


class Answers(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "chat.jsonl"
        self.store = MessageStore(self.path)
        self.enterContext(patch.object(state, "store", self.store))
        self.enterContext(patch.object(state, "ws_clients", set()))
        self.enterContext(patch.object(state, "room_settings", {"username": "Alex"}))
        self.card = self.store.add("alpha", "Which?", "decision", channel="review",
                                   metadata={"choices": ["A", "B"]})

    def answer(self, **payload):
        request = AsyncMock()
        request.json.return_value = payload
        return asyncio.run(cards.resolve_decision(self.card["id"], request))

    def test_custom_persists_and_reconnect_does_not_resend(self):
        typed = 'A & B "mixed" <b>choice</b>\nsecond line'
        self.assertTrue(self.answer(other=typed)["ok"])
        state.store = MessageStore(self.path)
        duplicate = self.answer(choice="A")
        self.assertEqual(duplicate.status_code, 400)
        self.assertEqual(json.loads(duplicate.body)["chosen"], typed)
        card, reply = state.store.get_recent()
        self.assertTrue(card["metadata"]["resolved"])
        self.assertEqual(reply["reply_to"], card["id"])
        self.assertEqual(reply["channel"], "review")
        self.assertEqual(reply["text"], "@alpha " + typed)

    def test_concurrent_choices_post_once(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda c: self.answer(choice=c), ("A", "B")))
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        card, reply = MessageStore(self.path).get_recent()
        self.assertEqual(reply["text"], "@alpha " + card["metadata"]["chosen"])

    def test_invalid_and_failed_writes_allow_retry(self):
        for body in ({"choice": "C"}, {"other": "  "}, {"choice": "A", "other": "text"},
                     {"other": []}, {"other": "a" * 2001}):
            self.assertEqual(self.answer(**body).status_code, 400)
        with patch("wingsdesk.server.store.os.replace", side_effect=OSError("failure")):
            self.assertEqual(self.answer(choice="A").status_code, 503)
        self.assertEqual(MessageStore(self.path).get_recent(), [self.card])
        self.assertEqual(self.answer(choice="B")["chosen"], "B")
