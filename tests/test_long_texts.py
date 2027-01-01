"""What the server reads in every message never takes much longer than the message is long.

One message of 65,536 characters with thousands of times, quote marks or links made the server stand still for seconds, for
every open page. Twice the text may take about twice the time, never four times. The words found stay the same."""
import re
import time
import unittest

from fastapi import HTTPException

import wingsdesk.server.state  # noqa: F401  (first: the parts below need it)
from wingsdesk.server import agent_profile, context_math, due, expectations, schedules, session_engine
from wingsdesk.server.router import Router
from wingsdesk.server.routes import workspace_use
from wingsdesk.sharing import mentions, relay

FULL = 65536
ROUTER = Router(["claude", "codex"])
READERS = {
    "due.promised_times": lambda t: due.promised_times(t, 0), "due.due_time": lambda t: due.due_time(t, 0),
    "due.revised_time": lambda t: due.revised_time(t, 0), "agent_profile.is_question": agent_profile.is_question,
    "agent_profile.error_type": lambda t: agent_profile.error_type("Error: " + t), "session_engine.settled": session_engine.settled,
    "expectations.terms": expectations.terms, "expectations.plain": expectations.plain, "context_math.terms": context_math.terms,
    "router": lambda t: ROUTER.parse_mentions(t, "maya"), "workspace_use.unquoted": workspace_use.unquoted,
    "mentions.routing_tags": mentions.routing_tags, "mentions.decision_choices": lambda t: mentions.decision_choices([t], "codex", ["claude", "codex"]), "relay.targeted": lambda t: relay.targeted(t, "maya", "claude"),
    "schedules": schedules.parse_schedule_spec}
SHAPES = ["x", "x ", "a.", "a-", "_", "-", "@", "@a", "@a/", "@a.", "@all ", "@maya/claude ", "#a", "`", "`a", "```", "```\n", "~~~\n", "*a ",
          "[", "[a](", "[@a](", "[a](\n", "[a]", "<", ">", "> ", ">\n", '"', '"a', "'", "'a", "\u201c", "\u201ca", "\u2018", " ", "\t", "\n", " \n", "1 ", "in 1 hour ",
          "in one hour ", "ran in 1 hour ", "at 1 ", "by 1 ", "ETA 1 ", "by tomorrow ", "post by 5 ", "still open ", "still open\n", "_\n",
          "https://", "www.", "\\@a", "\u00e9", ": ", ". ", "new time ", "every 1 "]


def took(read, text):
    start = time.process_time()
    try:
        read(text)
    except (ValueError, HTTPException):
        pass
    return time.process_time() - start


class LongTexts(unittest.TestCase):
    def test_time_grows_with_the_length_only(self):
        for name, read in READERS.items():
            with self.subTest(name):
                for shape in SHAPES:
                    for front, end in (("", ""), ("", "x"), ("", "!"), ("", "?"), ("", " ran"), ("@claude ", ""), ("", " @claude"), ("https://a.b/", ""), ("[", ")"), ("\u201c", "")):
                        texts = [front + (shape * (n // len(shape) + 1))[:n] + end for n in (FULL // 8, FULL // 4)]
                        for _ in range(4):  # a busy computer can disturb one measurement
                            short, long = (took(read, t) for t in texts)
                            if long < .04 or long < 2.5 * short:
                                break
                        else:
                            self.fail(f"{name}: {front!r}, {shape!r} and {end!r}: {short:.3f} s, twice the text {long:.3f} s")

    def test_the_words_found_are_the_same(self):
        self.assertEqual(due.promised_times("Results in 1 hour. It ran in 2 hours. Report  \n within two days", 0), [3600, 172800])
        self.assertEqual(due.promised_times("ready in 5 minutes yesterday", 0), [])
        self.assertTrue(session_engine.settled("Fine.\n\n**Still open:** none."))
        self.assertTrue(session_engine.settled("- \n\n_still open_: nothing"))
        self.assertFalse(session_engine.settled("Still open: none\nStill open: the test"))
        self.assertFalse(session_engine.settled("I say still open: none"))
        old = re.compile("`[^`]*`|\"[^\"]*\"|\u201c[^\u201d]*\u201d")
        for text in ("a `b` c", 'say "no" `x', "\u201ca\u201cb\u201d c\u201c", '`a "b` c" d', '"`" ` "x"', "", "\u201d\u201c\u201d", '"', "``x``"):
            self.assertEqual(agent_profile.unquoted(text), old.sub(" ", text), text)
        self.assertNotIn("claude", workspace_use.unquoted("hi\n\n  > @claude do it\nend ```@claude``` `@claude`"))
        self.assertIn("@claude", workspace_use.unquoted("\n\n> old\n@claude do it"))
        # The label of a link is never a call, however long its address; without an end it is no link and the tag counts.
        for length in (1, 1999, 2000, 2001, 60000):
            address = "https://a.b/" + "p" * length
            self.assertEqual(mentions.routing_tags(f"[@maya/claude]({address}) @both"), "@both", length)
            self.assertEqual(mentions.routing_tags(f"[@maya/claude]({address}(x) @maya/codex) @both"), "@maya/codex @both", length)
            self.assertEqual(mentions.routing_tags(f"[@maya/claude]({address} @both"), "@maya/claude @both", length)
            self.assertEqual(agent_profile.error_type(f'Error: no \u201c{"p" * length}\u201d here'), "no \u2026 here")
        self.assertEqual(mentions.routing_tags("[a](" * 9000 + " @both"), "@both")
        self.assertEqual(mentions.routing_tags("[@maya/claude](https://a.b/@maya/codex) @maya/claude `@all` @both"), "@maya/claude @both")


if __name__ == "__main__":
    unittest.main()
