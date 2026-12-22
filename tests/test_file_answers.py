"""An agent was called from the discussion of a file and answers in the chat: which messages belong to that file."""
import asyncio
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from wingsdesk.server import file_answers, refs, state
from wingsdesk.server.routes import shared
from wingsdesk.sharing import tags

MARK, OTHER, THREAD = "a" * 24, "b" * 24, "c" * 24
PEOPLE = {"owner": "suraj", "m": "rohit"}


def tag(file=MARK, **more):
    return dict(type="workspace", id="w", name="shop", label="shop", file=file, owner="suraj", **more)


def row(number, text, member="owner", agent="", reply_to=None, refs=(), at=None):
    return dict(id=number, at=number if at is None else at, member=member, who=PEOPLE[member], agent=agent, text=text, reply_to=reply_to, refs=list(refs))


def call(number, names="@rohit/codex", file=MARK, **more):
    return row(number, f"{names} please look at the discussion of a file in #shop.", refs=[tag(file)], **more)


class Find(unittest.TestCase):
    def ids(self, *rows, mark=MARK):
        return [(r["call"], r["id"]) for r in file_answers.find(rows, mark)]

    def test_replies_and_the_first_answer(self):
        codex = dict(member="m", agent="codex")
        self.assertEqual(self.ids(call(1), row(2, "Looking", **codex), row(3, "more", **codex), row(4, "Done", reply_to=1, **codex)), [(1, 2), (1, 4)])
        self.assertEqual(self.ids(call(1), row(2, "to something else", reply_to=0, **codex), row(3, "Done", **codex)), [(1, 3)])
        self.assertEqual(self.ids(call(1), row(2, "Done", **codex), mark=OTHER), [])
        self.assertEqual(self.ids(call(1), row(2, "hello", member="m"), row(3, "not asked", agent="codex"), row(4, "nor I", member="m", agent="claude")), [],
                         "a person, the owner's agent of the same name, another agent")
        self.assertEqual(self.ids(call(1), row(2, "late", at=2 + file_answers.DAY, **codex)), [])

    def test_asked_something_else_meanwhile(self):
        codex = dict(member="m", agent="codex")
        self.assertEqual(self.ids(call(1), row(2, "@rohit/codex what time is it?"), row(3, "Noon", **codex)), [])
        self.assertEqual(self.ids(call(1), row(2, "@codex and now?", member="m"), row(3, "Noon", **codex), row(4, "Done", reply_to=1, **codex)), [(1, 4)])
        self.assertEqual(self.ids(call(1), row(2, "@codex for the owner's own", member="owner"), row(3, "Done", **codex)), [(1, 3)])

    def test_several_calls_files_and_agents(self):
        codex, claude = dict(member="m", agent="codex"), dict(agent="claude")
        rows = [call(1, "@rohit/codex @claude"), row(2, "A", **claude), row(3, "B", **codex), call(4), call(5, file=OTHER), row(6, "for 5", **codex), row(7, "for 4", reply_to=4, **codex)]
        self.assertEqual(self.ids(*rows), [(1, 2), (1, 3), (4, 7)])
        self.assertEqual(self.ids(*rows, mark=OTHER), [(5, 6)])

    def test_an_agent_cannot_make_a_call_and_long_text_is_cut(self):
        self.assertEqual(self.ids(dict(call(1), agent="claude"), row(2, "x", member="m", agent="codex")), [])
        found, = file_answers.find([call(1), row(2, "<b>" + "x" * 5000, member="m", agent="codex")], MARK)
        self.assertEqual((len(found["text"]), found["text"][:3], found["text"][-1]), (file_answers.LONGEST + 1, "<b>", "…"))


class Tag(unittest.TestCase):
    def test_the_thread_goes_along(self):
        self.assertEqual(tags.shape([tag(thread=THREAD)]), [tag(thread=THREAD)])
        for bad in ("x", 5, "C" * 24, THREAD + "0"):
            self.assertEqual(tags.shape([tag(thread=bad)]), [tag()])

    def test_what_an_agent_is_told(self):
        with patch.object(state, "sharing", SimpleNamespace(rooms={"team": "r"})):
            for channel in ("team", "shared-1"):
                use = refs.explain([tag(thread=THREAD)], channel, 7)[0]["use"]
                self.assertEqual(use.count("for_message=7"), 2, use)
                for part in (f"message='{THREAD}'", "reply_to=7", f"path='{MARK}'"):
                    self.assertIn(part, use)
            self.assertNotIn("for_message", refs.explain([tag()], "general", 7)[0]["use"])
            self.assertIn("reply_to=0", refs.explain([tag()], "general", 0)[0]["use"], "the first message has number 0")
            job = dict(type="job", id="4", name="J", label="j")
            self.assertIn("channel='shared-1'", refs.explain([job], "shared-1", 7)[0]["use"], "the team's job, not this computer's own of that number")


class Joined(unittest.IsolatedAsyncioTestCase):
    async def test_older_messages_are_asked_for_once(self):
        now = time.time()
        msg = lambda n, kind="person", **m: dict(id=n, text="x", sender="suraj", kind=kind, member_id="owner", owner_member_id=None, timestamp=now + n) | m
        ask = msg(3, text="@rohit/codex please look", refs=[tag()])
        said = msg(4, "agent", sender="codex", member_id="m", owner_member_id="m", owner="rohit", text="Done")
        at = SimpleNamespace(messages={n: msg(n) for n in (9, 10)}, complete=False,
                             history=AsyncMock(side_effect=[dict(messages=[said], more=True), dict(messages=[ask], more=False)]))
        with patch.object(shared, "guest", SimpleNamespace(current=lambda key: at)):
            got = await file_answers.of("shared-1", PEOPLE, MARK)
            self.assertEqual(got, dict(first=9, answers=[]))
            at.history.assert_not_called()
            got = await file_answers.of("shared-1", PEOPLE, MARK, since=now - 9999)
            self.assertEqual([(a["id"], a["agent"], a["who"]) for a in got["answers"]], [(4, "codex", "rohit")])
            self.assertEqual([c.args for c in at.history.call_args_list], [(9, 100), (4, 100)])


if __name__ == "__main__":
    unittest.main()
