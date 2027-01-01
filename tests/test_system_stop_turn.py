"""An agent's turn on an order stops when the access ends; no other turn does.

The agent is a small program in a pseudo-terminal of the test's own. tmux is never called: its three commands that the
code uses are answered here, so no other terminal of this computer can be reached."""
from io import BytesIO
import asyncio
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from urllib.parse import urlsplit

from tests import test_system_attack_grant as base
from tests.test_system_revoke import DeliveryFixture as _Delivery
from wingsdesk.agents import order_guard, wrapper, wrapper_unix
from wingsdesk.agents.order_guard import OrderGuard
from wingsdesk.agents.trigger_queue import append, pickup
from wingsdesk.server import system_access
from wingsdesk.server.routes import workspace_use
from wingsdesk.sharing.member_agents import MemberAgents

# Works on a line it gets: writes to the file until Escape comes, as an agent's program does.
AGENT = r'''
import os, select, sys, time, tty
out = open(sys.argv[1], "a", buffering=1)
stubborn = len(sys.argv) > 2
tty.setcbreak(0)
work, line = "", ""
print("\f> ", end="", flush=True)
while True:
    if select.select([0], [], [], .05)[0]:
        c = os.read(0, 1024).decode()
        if c == "\x1b":
            if work and not stubborn:
                work = ""
                print("\fInterrupted\n> ", end="", flush=True)
        else:
            line += c
            if "\n" in line or "\r" in line:
                work, line, began = line.strip(), "", time.monotonic()
                print("\fWorking (esc to interrupt)\n> ", end="", flush=True)
    if work:
        out.write(work + "\n")
        if work.startswith("short") and time.monotonic() - began > 3:
            work = ""
            print("\fDone\n> ", end="", flush=True)
'''
guards = lambda: [t for t in threading.enumerate() if t.name == "order-guard"]
PANE = b"1 $1 %1 4242"


@unittest.skipIf(sys.platform == "win32", "pseudo-terminals")
class OneTerminal(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "agent.py").write_text(AGENT)
        self.written = self.folder / "written"
        self.live, self.reports, self.screen = {"g1"}, [], b""

    def tmux(self, args, **_):
        done = lambda out=b"": subprocess.CompletedProcess(args, 0, out, b"")
        if args[1] == "display-message":
            return done(PANE)
        if args[1] == "capture-pane":
            return done(self.screen)
        self.assertEqual(args[1:], ["send-keys", "-t", "%1", "Escape"])
        os.write(self.fd, b"\x1b")
        return done()

    def start(self, *more):
        import pty
        self.fd, other = pty.openpty()
        agent = subprocess.Popen([sys.executable, str(self.folder / "agent.py"), str(self.written), *more], stdin=other, stdout=other, stderr=other)
        os.close(other)

        def read():
            seen = b""
            while True:
                try:
                    seen += os.read(self.fd, 4096)
                except OSError:
                    return
                seen = seen[seen.rfind(b"\f"):] if b"\f" in seen else seen
                self.screen = seen
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        self.addCleanup(lambda: (agent.kill(), agent.wait(), reader.join(5), os.close(self.fd)))
        self.enterContext(patch.object(wrapper_unix, "subprocess", type("Tmux", (), dict(
            run=staticmethod(self.tmux), SubprocessError=subprocess.SubprocessError))))
        self.until(lambda: b">" in self.screen)

        class Terminal:
            working = staticmethod(lambda: wrapper_unix.working(PANE, .2))
            interrupt = staticmethod(lambda: wrapper_unix.interrupt(PANE))
        return OrderGuard(Terminal, lambda e: e["system_grant"] in self.live, lambda e, r: (e["system_message"], r) in self.reports or self.reports.append((e["system_message"], r)))

    def type(self, text):
        os.write(self.fd, text.encode() + b"\n")

    def until(self, what, longest=15):
        end = time.monotonic() + longest
        while not what() and time.monotonic() < end:
            time.sleep(.05)
        self.assertTrue(what())

    def lines(self):
        return self.written.read_text().splitlines() if self.written.exists() else []

    def goes_on(self):
        count = len(self.lines())
        time.sleep(1)
        return len(self.lines()) > count

    def order(self, guard, text="order", pause=0):
        entry = dict(system_grant="g1", system_message=5)
        given = guard.begin(entry, guard.wait_idle(entry))
        time.sleep(pause)
        self.type(text)
        given.set()
        self.until(lambda: text in self.lines())

    def test_the_end_stops_it_and_nothing_more_is_written(self):
        guard = self.start()
        self.order(guard)
        self.assertEqual(self.reports, [])
        self.live.clear()
        self.until(lambda: self.reports)
        self.assertEqual(self.reports, [(5, "stopped")])
        self.assertFalse(self.goes_on())
        self.type("short later")  # the agent itself goes on
        self.until(lambda: "short later" in self.lines())

    def test_a_slow_hand_over_is_still_guarded(self):
        guard = self.start()
        self.order(guard, pause=5)
        self.live.clear()
        self.until(lambda: self.reports)
        self.assertEqual(self.reports, [(5, "stopped")])

    def test_a_turn_of_the_owner_after_a_finished_order_is_not_touched(self):
        guard = self.start()
        self.order(guard, "short order")
        self.until(lambda: not guard.entries)
        self.type("owner")
        self.until(lambda: "owner" in self.lines())
        self.live.clear()
        time.sleep(3)
        self.assertTrue(self.goes_on())
        self.assertEqual(self.reports, [])

    def test_an_order_waits_for_the_owners_turn_and_never_stops_it(self):
        guard = self.start()
        self.type("owner")
        self.until(lambda: "owner" in self.lines())
        entry, waited = dict(system_grant="g1", system_message=5), []
        thread = threading.Thread(target=lambda: waited.append(guard.wait_idle(entry)))
        thread.start()
        time.sleep(1.5)
        self.assertEqual(waited, [])
        self.live.clear()  # it ends while the order waits
        thread.join(10)
        self.assertEqual(waited, [False])
        self.assertTrue(self.goes_on())

    def test_a_mixed_turn_is_reported_and_not_stopped(self):
        guard = self.start()
        self.order(guard)
        guard.other([{}])
        self.live.clear()
        self.until(lambda: self.reports)
        self.assertEqual(self.reports, [(5, "mixed")])
        self.assertTrue(self.goes_on())

    def test_a_program_that_does_not_stop_is_reported(self):
        guard = self.start("stubborn")
        self.order(guard)
        self.live.clear()
        self.until(lambda: self.reports, 25)
        self.assertEqual(self.reports, [(5, "failed")])


class InTheQueue(_Delivery):
    """The same through the wrapper's own loop, from the queue file to the report."""

    def respond(self, request, **kwargs):
        if urlsplit(request.full_url).path == "/api/rules/system-stopped":
            said = json.loads(request.data)
            if said not in self.told:
                self.told.append(said)
            return BytesIO(json.dumps(dict(ok=True, stop=said["result"] == "mixed" and self.anyway)).encode())
        if urlsplit(request.full_url).path == "/api/rules/again":
            self.tickets += json.loads(request.data)["tickets"]
            return BytesIO(b'{"ok": true}')
        return super().respond(request, **kwargs)

    rules = []
    anyway = False  # the owner's button
    stays = False  # the access and the turn, when the wrapper ends

    def run_(self, during):
        self.told, self.tickets, self.turns, self.escapes, stop = [], [], [], [], threading.Event()

        class Agent:
            def __call__(me, prompt):
                self.turns.append(prompt)
                me.busy = True
                return True
            busy = False
            seen = 0  # looks of the guard that found it at work

            def working(me):
                me.seen += me.busy and threading.current_thread().name == "order-guard"
                return me.busy

            def interrupt(me):
                self.escapes.append(len(self.turns))
                me.busy = False
                return True
        agent = Agent()
        self.enterContext(patch.object(wrapper, "_report_rule_sync"))
        self.enterContext(patch.object(order_guard, "LOOK", .05))
        self.enterContext(patch.object(wrapper, "_fetch_active_rules", side_effect=lambda *a, **k: dict(
            epoch=1, rules=self.rules, room="room1", role="", task=dict(agent="bot", host="Host"))))
        loop = threading.Thread(target=wrapper._queue_watcher, args=(lambda: ("bot", self.path), agent), kwargs=dict(
            stop_event=stop, server_port=0, get_token_fn=lambda: "test-token"))
        loop.start()
        try:
            during(agent)
        finally:
            if not self.stays:
                self.active_id = ""
                agent.busy = False
            stop.set()
            loop.join(20)
        self.assertFalse(loop.is_alive())
        self.until(lambda: not guards())

    def until(self, what):
        end = time.monotonic() + 15
        while not what() and time.monotonic() < end:
            time.sleep(.02)
        self.assertTrue(what())

    def test_no_guard_outlives_the_wrapper(self):
        """The access goes on and the agent still works, with and without a terminal to look at."""
        append(self.path, self.order)
        self.assertEqual(len(self.poll()), 1)
        self.until(lambda: not guards())

        def during(agent):
            append(self.path, self.order)
            self.until(lambda: self.turns and guards())
            agent.working = lambda: True
            self.stays = True
        self.run_(during)
        self.assertEqual((self.escapes, self.told), ([], []))

    def test_the_end_stops_the_order(self):
        def during(agent):
            append(self.path, self.order)
            self.until(lambda: self.turns)
            time.sleep(.5)
            self.assertEqual(self.escapes, [])
            self.active_id = ""
            self.until(lambda: self.told)
        self.run_(during)
        self.assertIn("Full system access", self.turns[0])
        self.assertEqual((self.escapes, self.told), ([1], [dict(channel="one", grant="g1", number=101, result="stopped")]))

    def test_the_same_with_the_rules_of_a_channel(self):
        """The first task of a session brings the rules along: the order still arrives, once, and is guarded."""
        for number, rules in enumerate((["one"], ["one", "two"], ["one", "two", "three"])):
            with self.subTest(rules=len(rules)):
                self.rules, self.active_id = rules, "g1"
                self.test_the_end_stops_the_order()
                self.assertIn(rules[-1], self.turns[0])

    def test_the_owners_message_is_not_touched(self):
        def during(agent):
            append(self.path, dict(channel="one", sender="Host", text="Host: @bot build", selection_version="v1"))
            self.until(lambda: self.turns)
            self.active_id = ""
            time.sleep(1)
        self.run_(during)
        self.assertEqual((self.escapes, self.told), ([], []))

    PLAIN = dict(channel="one", sender="Alex", selection_version="v1", others=True, prompt="PLAIN REQUEST")

    def joined(self, *entries, then=lambda agent: None):
        def during(agent):
            append(self.path, self.order)
            self.until(lambda: self.turns)
            for n, entry in enumerate(entries):
                append(self.path, entry)
                self.until(lambda: len(self.turns) == n + 2)
            self.active_id = ""
            self.until(lambda: self.told)
            then(agent)
        self.run_(during)

    def test_no_message_of_anybody_else_keeps_the_order_alive(self):
        """The holder's own ordinary message, another member's, an agent's: the turn stops, and they come again."""
        after = lambda agent: self.until(lambda: len(self.turns) == 5)
        self.joined(self.PLAIN, dict(self.PLAIN, sender="Eve", prompt="FROM EVE"), then=after)
        self.assertEqual((self.escapes, [t["result"] for t in self.told]), ([3], ["stopped"]))
        for n, words in ((1, "PLAIN REQUEST"), (2, "FROM EVE"), (3, "PLAIN REQUEST"), (4, "FROM EVE")):
            self.assertIn(words, self.turns[n])
            self.assertNotIn("Alex has Full system access", self.turns[n])

    def test_the_holder_keeps_the_agent_busy_before_the_order(self):
        """An ordinary request runs, the order and one more wait behind it: also this turn is not the owner's."""
        def during(agent):
            append(self.path, self.PLAIN)
            self.until(lambda: self.turns)
            append(self.path, self.order)
            append(self.path, self.PLAIN)
            self.until(lambda: len(self.turns) == 3)
            self.active_id = ""
            self.until(lambda: self.told)
        self.run_(during)
        self.assertEqual([t["result"] for t in self.told], ["stopped"])

    def test_the_owner_stops_it_anyway(self):
        host = dict(channel="one", sender="Host", text="Host: @bot build", selection_version="v1")

        def then(agent):
            time.sleep(.5)
            self.assertEqual((self.escapes, len(self.told)), ([], 1))
            self.anyway = True
            self.until(lambda: len(self.told) == 2)
            time.sleep(.5)
        self.joined(self.PLAIN, host, then=then)
        self.assertEqual((self.escapes, [t["result"] for t in self.told]), ([3], ["mixed", "stopped"]))
        self.assertEqual([("PLAIN" in t) for t in self.turns], [False, True, False, True])  # the owner's is not sent again

    def test_a_request_of_the_owner_that_is_done_keeps_nothing(self):
        """Owner's request, finished; then the holder's ordinary one and the order in one turn."""
        def during(agent):
            append(self.path, dict(channel="one", sender="Host", text="Host: @bot build", selection_version="v1"))
            self.until(lambda: self.turns)
            self.until(lambda: agent.seen > 1)
            agent.busy = False
            self.until(lambda: not guards())
            append(self.path, self.PLAIN)
            self.until(lambda: len(self.turns) == 2)
            append(self.path, self.order)
            append(self.path, self.PLAIN)
            self.until(lambda: len(self.turns) == 4)
            self.active_id = ""
            self.until(lambda: self.told)
        self.run_(during)
        self.assertEqual([t["result"] for t in self.told], ["stopped"])

    def test_a_finished_order_is_not_named(self):
        def during(agent):
            for n in (101, 102):
                append(self.path, dict(self.order, system_message=n))
            self.until(lambda: self.turns)
            self.until(lambda: agent.seen > 1)  # the first look is written down by then, however slow the computer is
            agent.busy = False
            self.until(lambda: len(self.turns) == 2)
            self.active_id = ""
            self.until(lambda: self.told)
        self.run_(during)
        self.assertEqual([(t["number"], t["result"]) for t in self.told], [(102, "stopped")])

    def test_the_owners_message_during_the_order_is_not_stopped_with_it(self):
        def during(agent):
            append(self.path, self.order)
            self.until(lambda: self.turns)
            append(self.path, dict(channel="one", sender="Host", text="Host: @bot build", selection_version="v1"))
            self.until(lambda: len(self.turns) == 2)
            self.active_id = ""
            self.until(lambda: self.told)
        self.run_(during)
        self.assertEqual((self.escapes, [t["result"] for t in self.told if t["result"] != "done"]), ([], ["mixed"]))


class OddEntries(_Delivery):
    """A line that is JSON, but not what the app writes, never keeps the next message from the agent."""

    def test_each_field_with_each_kind_of_value(self):
        good = dict(channel="one", sender="Host", text="Host: @bot build", selection_version="v1")
        whole = good | dict(job_id=1, prompt="p", pending_id=1, pending_ids=[1], pending_room="room1", deadline_events={}, queued_at=1,
                            member_ticket="t", system_grant="g1", system_from="user1", system_message=101)
        self.enterContext(patch.object(wrapper, "_wait_for_message"))
        self.enterContext(patch.object(wrapper, "_report_rule_sync"))
        self.enterContext(patch.object(wrapper, "SETTLE", 0))
        for key in whole:
            for odd in (None, True, 5, -1, 2**70, 1.5, "x", "", [], [[]], [{}], ["x", None], {}, {"1": 1}, {"1": [1]}):
                with self.subTest(key=key, odd=odd):
                    for base in (good, {k: v for k, v in good.items() if k != "selection_version"}):
                        self.next_one_arrives(base | {key: odd}, good)

    def next_one_arrives(self, bad, good):
        for left in self.path.parent.glob("bot_queue.jsonl*"):
            left.unlink()
        append(self.path, bad)
        append(self.path, dict(good, prompt="THE GOOD ONE"))
        seen, looks, stop = [], [], threading.Event()

        def rules(*args, **kwargs):
            looks.append(1)
            if len(looks) > 6:
                stop.set()
            return dict(epoch=1, rules=["one", "two"], room="room1", role="", task=dict(agent="bot", host="Host"))

        def deliver(prompt):
            seen.append(prompt)
            if "THE GOOD ONE" in prompt:
                stop.set()
            return True
        timer = threading.Timer(5, stop.set)
        timer.start()
        with patch.object(wrapper, "_fetch_active_rules", side_effect=rules):
            wrapper._queue_watcher(lambda: ("bot", self.path), deliver, stop_event=stop, server_port=0, get_token_fn=lambda: "test-token")
        timer.cancel()
        self.assertTrue(any("THE GOOD ONE" in p for p in seen), (bad, len(looks)))
        self.assertLessEqual(len(list(self.path.parent.glob("*.damaged-*"))), 1)


class Behind(unittest.TestCase):
    def test_an_order_does_not_hold_back_what_others_wrote(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "q"
            append(path, dict(system_grant="g1"))
            with pickup(path) as snapshot:
                other = lambda: snapshot.waits(1, lambda e: e.get("system_grant") != "g1")
                self.assertFalse(other())
                append(path, dict(system_grant="g1"))
                self.assertFalse(other())
                append(path, dict(text="stop"))
                self.assertTrue(other())


class WithoutAnswer(unittest.TestCase):
    def test_one_missed_answer_stops_nothing_a_long_silence_does(self):
        said, reports, stops = [None], [], []

        class Terminal:
            working = staticmethod(lambda: True)
            interrupt = staticmethod(lambda: stops.append(1) or True)
        with patch.multiple(order_guard, LOOK=.02, GONE=.6, LATE=.2):
            OrderGuard(Terminal, lambda e: said[0], lambda e, r: reports.append(r)).begin(dict(system_grant="g", system_message=1), True).set()
            time.sleep(.2)
            self.assertEqual(stops, [])
            said[0] = True
            time.sleep(.6)
            self.assertEqual(stops, [])
            said[0] = None
            time.sleep(1.2)
        self.assertEqual((stops, reports), ([1], ["stopped"]))


class SlowToBegin(unittest.TestCase):
    """The hand-over is done, but the agent begins much later: a slow computer or a slow agent."""

    def run_(self, begins, ends, late=2, other=False):
        reports, stops, busy, start, again = [], [], [False], time.monotonic(), []
        self.again = again

        class Terminal:
            @staticmethod
            def working():
                if begins and not stops and time.monotonic() - start > begins:
                    busy[0] = True
                return busy[0]

            @staticmethod
            def interrupt():
                stops.append(1)
                busy[0] = False
                return True
        with patch.multiple(order_guard, LOOK=.05, LATE=late):
            guard = OrderGuard(Terminal, lambda e: time.monotonic() - start < ends, lambda e, r: r in reports or reports.append(r), again=again.extend)
            guard.begin(dict(system_grant="g"), True).set()
            if other:
                guard.other([dict(others=True)] if other == "member" else [{}])
            end = time.monotonic() + 30
            while guards() and time.monotonic() < end:
                time.sleep(.02)
                if reports == ["mixed"]:
                    busy[0], begins = False, None  # the owner's request is done
        self.assertEqual((guards(), guard.entries), ([], []))
        return stops, reports

    def test_it_ends_before_the_agent_begins(self):
        self.assertEqual(self.run_(begins=1, ends=.3), ([1], ["stopped"]))

    def test_it_ends_after_a_late_begin(self):
        self.assertEqual(self.run_(begins=1, ends=1.6), ([1], ["stopped"]))

    def test_a_turn_that_nobody_saw_begin_is_told(self):
        self.assertEqual(self.run_(begins=None, ends=.2, late=.6), ([], ["failed"]))

    def test_a_late_begin_can_be_somebody_elses(self):
        self.assertEqual(self.run_(begins=1, ends=.3, other=True), ([], ["mixed", "done"]))
        self.assertEqual(self.run_(begins=1, ends=.3, other="member"), ([1], ["stopped"]))
        self.assertEqual(self.again, [dict(others=True)])

    def test_the_owners_request_is_not_forgotten_behind_many_others(self):
        reports, busy = [], [True]

        class Terminal:
            working = staticmethod(lambda: busy[0])
            interrupt = staticmethod(self.fail)
        holds = [True]
        with patch.multiple(order_guard, LOOK=.05):
            guard = OrderGuard(Terminal, lambda e: holds[0], lambda e, r: None if r in reports else reports.append(r))
            guard.begin(dict(system_grant="g"), True).set()
            guard.other([{}])
            for n in range(2000):
                guard.other([dict(others=True, n=n)])
            self.assertEqual(len(guard.turn), 2001)
            holds[0] = False
            time.sleep(1)
            self.assertEqual(reports, ["mixed"])
            busy[0] = False
            end = time.monotonic() + 30
            while guards() and time.monotonic() < end:
                time.sleep(.02)
        self.assertEqual((guards(), reports, guard.turn), ([], ["mixed", "done"], []))

    def test_messages_of_others_wait_for_a_full_disk(self):
        reports, busy, tries = [], [True], []

        class Terminal:
            working = staticmethod(lambda: busy[0])
            interrupt = staticmethod(lambda: busy.__setitem__(0, False) or True)

        def again(entries):
            tries.append([e["n"] for e in entries])
            if len(tries) == 1:
                raise OSError("disk is full")
            return entries[1:] if len(tries) == 2 else []
        with patch.multiple(order_guard, LOOK=.05, AGAIN=.05):
            guard = OrderGuard(Terminal, lambda e: False, lambda e, r: reports.append(r), again=again)
            given = guard.begin(dict(system_grant="g"), True)
            guard.other([dict(others=True, n=1), dict(others=True, n=2)])
            given.set()
            end = time.monotonic() + 30
            while guards() and time.monotonic() < end:
                time.sleep(.02)
        self.assertEqual((guards(), reports, tries), ([], ["stopped"], [[1, 2], [1, 2], [2]]))
        with tempfile.TemporaryDirectory() as folder, patch.object(wrapper, "append", side_effect=[None, OSError]):
            self.assertEqual(wrapper._again(0, "", Path(folder) / "q", [dict(n=1), dict(n=2), dict(n=3)]), [dict(n=2), dict(n=3)])
        with tempfile.TemporaryDirectory() as folder, patch("urllib.request.urlopen", side_effect=OSError):  # its ticket could not be renewed
            queue, member = Path(folder) / "q", dict(member_ticket="t")
            self.assertEqual(wrapper._again(0, "", queue, [member, dict(n=2)]), [member])
            self.assertEqual([json.loads(line) for line in queue.read_text().splitlines()], [dict(n=2)])

    def test_an_order_that_was_finished_is_not_named(self):
        """The next one begins before the look of the first has seen its end."""
        reports, busy, holds = [], [False], [True]

        class Terminal:
            working = staticmethod(lambda: busy[0])
            interrupt = staticmethod(lambda: busy.__setitem__(0, False) or True)
        with patch.multiple(order_guard, LOOK=.2, LATE=1):
            guard = OrderGuard(Terminal, lambda e: holds[0], lambda e, r: reports.append((e["system_message"], r)))
            for n in (1, 2):
                entry = dict(system_grant="g", system_message=n)
                guard.begin(entry, guard.wait_idle(entry)).set()
                busy[0] = True
                time.sleep(.5)
                busy[0] = n == 2
            holds[0] = False
            end = time.monotonic() + 30
            while guards() and time.monotonic() < end:
                time.sleep(.02)
        self.assertEqual((guards(), reports), ([], [(2, "stopped")]))

    def test_two_orders_of_one_person_in_one_turn_stop_together(self):
        reports, busy, holds = [], [True], [True]

        class Terminal:
            working = staticmethod(lambda: busy[0])
            interrupt = staticmethod(lambda: busy.__setitem__(0, False) or True)
        with patch.multiple(order_guard, LOOK=.05, LATE=1):
            guard = OrderGuard(Terminal, lambda e: holds[0], lambda e, r: reports.append((e["system_message"], r)))
            for n in (1, 2):
                guard.begin(dict(system_grant="g", system_message=n), n == 1).set()
            time.sleep(.3)
            holds[0] = False
            end = time.monotonic() + 30
            while guards() and time.monotonic() < end:
                time.sleep(.02)
        self.assertEqual((guards(), sorted(reports)), ([], [(1, "stopped"), (2, "stopped")]))


class WithoutATerminal(unittest.TestCase):
    def test_no_thread_stays_for_each_order(self):
        with patch.multiple(order_guard, LOOK=.02, WAIT=.5):
            guard = OrderGuard(lambda prompt: True, lambda e: True, self.fail)
            for n in range(50):
                guard.begin(dict(system_grant="g", system_message=n), guard.wait_idle({})).set()
            end = time.monotonic() + 30
            while guards() and time.monotonic() < end:
                time.sleep(.05)
        self.assertEqual((guard.entries, guards()), ([], []))

    def test_the_owner_is_told_that_it_goes_on(self):
        reports = []
        with patch.multiple(order_guard, LOOK=.02):
            OrderGuard(lambda prompt: True, lambda e: False, lambda e, r: reports.append(r)).begin(dict(system_grant="g"), False).set()
            time.sleep(.5)
        self.assertEqual(reports, ["failed"])


class OwnersCard(base.SystemFixture):
    async def test_only_for_an_order_that_there_was(self):
        grant = await self.given()
        self.assertTrue(workspace_use.access().system_order("alpha", self.member, 7, "codex", grant["id"]))
        await self.end()
        who = [{"name": "codex"}]
        with patch("wingsdesk.server.security._resolve_authenticated_agent", lambda request: who[0]):
            async def tell(**more):
                body = dict(channel="alpha", grant=grant["id"], number=7, result="failed") | more
                return (await self.client.post("/api/rules/system-stopped", json=body)).json()["ok"]
            for wrong in (dict(number=8), dict(grant="x"), dict(result="fine"), dict(channel="beta"), dict(number="7"), dict(grant=None)):
                self.assertFalse(await tell(**wrong), wrong)
            self.assertTrue(await tell())
            who[0] = None
            self.assertFalse(await tell())
        stop, = (await self.client.get("/api/workspace-use?channel=alpha")).json()["workspaces"][0]["system_stops"]
        self.assertEqual((stop["member"], stop["agent"], stop["number"], stop["result"]), (self.member, "codex", 7, "failed"))

    async def test_the_button(self):
        grant = await self.given()
        self.assertTrue(workspace_use.access().system_order("alpha", self.member, 7, "codex", grant["id"]))
        await self.end()
        events = []
        self.enterContext(patch.object(workspace_use.access(), "announce", side_effect=lambda e: events.append(e) or asyncio.sleep(0)))
        self.enterContext(patch("wingsdesk.server.security._resolve_authenticated_agent", lambda request: {"name": "codex"}))

        async def tell(result):
            return (await self.client.post("/api/rules/system-stopped", json=dict(channel="alpha", grant=grant["id"], number=7, result=result))).json()

        async def press(headers=None, **more):
            body = dict(channel="alpha", grant=grant["id"], number=7, agent="codex") | more
            return (await self.client.post("/api/workspace-use/system-stop", json=body, headers=headers)).status_code

        async def shown():
            return [s["result"] for s in (await self.client.get("/api/workspace-use?channel=alpha")).json()["workspaces"][0]["system_stops"]]
        self.assertEqual(await press(), 404)
        for _ in range(3):
            self.assertEqual(await tell("mixed"), dict(ok=True, stop=False))
        self.assertEqual(len(events), 1)  # not one for each question
        for wrong in (dict(number=8), dict(agent="claude"), dict(grant="0" * 32)):
            self.assertEqual(await press(**wrong), 404)
        for wrong in (dict(number="7"), dict(number=2**70), dict(grant=None), dict(agent=[])):
            self.assertEqual(await press(**wrong), 422)
        self.assertIn(await press(headers=base.CLOSED), (401, 403))
        self.assertEqual(await press(), 200)
        self.assertEqual((await press(), await shown()), (404, ["stopping"]))
        self.assertEqual(await tell("mixed"), dict(ok=True, stop=True))
        await tell("stopped")
        self.assertEqual(await shown(), ["stopped"])

    async def test_the_card_stays_while_it_runs_and_without_a_disk(self):
        grant = await self.given()
        self.assertTrue(workspace_use.access().system_order("alpha", self.member, 7, "codex", grant["id"]))
        await self.end()
        room, me, _ = workspace_use.access().who("alpha")
        real = base.ws.database(workspace_use.access().folder)
        self.addCleanup(real.close)

        class Full:
            """A disk without space: it reads, and writes nothing."""
            def __getattr__(self, name):
                return getattr(real, name)

            def __enter__(self):
                raise sqlite3.OperationalError("database or disk is full")

            def __exit__(self, *error):
                pass
        shown = lambda db: [s["result"] for s in system_access.stops(db, room, me)]
        say = lambda db, result: system_access.stopped(db, grant["id"], "alpha", 7, "codex", result)
        now = time.time()
        for db in (real, Full()):
            with real:
                real.execute("DELETE FROM system_stops")
            self.assertEqual(say(db, "mixed"), "new")
            for minutes in range(1, 200, 5):
                with patch("time.time", return_value=now + minutes * 60):
                    self.assertEqual((say(db, "mixed"), shown(db)), ("", ["mixed"]))
            with patch("time.time", return_value=now + 200 * 60):
                self.assertFalse(system_access.stop_anyway(db, "other", me, grant["id"], 7, "codex"))
                self.assertTrue(system_access.stop_anyway(db, room, me, grant["id"], 7, "codex"))
                self.assertEqual((say(db, "mixed"), shown(db)), ("stop", ["stopping"]))
                self.assertEqual((say(db, "stopped"), shown(db)), ("new", ["stopped"]))
            self.assertEqual(bool(system_access.unsaved), db is not real)
        self.assertEqual((say(real, "stopped"), shown(real), system_access.unsaved), ("new", ["stopped"], {}))


class WholeWay(base.SystemFixture):
    """The wrapper's own loop against the app's own routes: order, End, warning, button, stop."""

    async def test_it(self):
        grant = await self.given()
        self.assertTrue(workspace_use.access().system_order("alpha", self.member, 7, "codex", grant["id"]))
        loop, stop, turns, escapes = asyncio.get_running_loop(), threading.Event(), [], []
        self.enterContext(patch("wingsdesk.server.security._resolve_authenticated_agent", lambda request: {"name": "codex"}))

        def urlopen(request, **kwargs):
            url = urlsplit(request.full_url)
            answer = asyncio.run_coroutine_threadsafe(self.client.request(
                request.get_method(), url.path + ("?" + url.query if url.query else ""), content=request.data), loop).result(20)
            if answer.status_code != 200:
                raise OSError(answer.status_code)
            return BytesIO(answer.content)

        class Agent:
            busy = False
            working = lambda me: me.busy

            def __call__(me, prompt):
                turns.append(prompt)
                me.busy = True
                return True

            def interrupt(me):
                escapes.append(len(turns))
                me.busy = False
                return True
        queue = Path(self.enterContext(tempfile.TemporaryDirectory())) / "codex_queue.jsonl"
        self.enterContext(patch("urllib.request.urlopen", urlopen))
        self.enterContext(patch.object(order_guard, "LOOK", .05))
        self.enterContext(patch.object(wrapper, "_report_rule_sync"))
        self.enterContext(patch.object(wrapper, "_fetch_active_rules", side_effect=lambda *a, **k: dict(
            epoch=1, rules=["one", "two"], room="room1", role="", task=dict(agent="codex", host="Host"))))
        thread = threading.Thread(target=wrapper._queue_watcher, args=(lambda: ("codex", queue), Agent()), kwargs=dict(
            stop_event=stop, server_port=0, get_token_fn=lambda: "t"))
        thread.start()

        async def until(what):
            end = time.monotonic() + 20
            while not await what() and time.monotonic() < end:
                await asyncio.sleep(.05)
            self.assertTrue(await what())

        async def card():
            return [s["result"] for s in (await self.client.get("/api/workspace-use?channel=alpha")).json()["workspaces"][0]["system_stops"]]

        async def handed(n):
            await until(lambda: asyncio.sleep(0, len(turns) == n))
        try:
            append(queue, dict(channel="alpha", sender="Asha", prompt="ORDER", system_grant=grant["id"], system_from=self.member, system_message=7, others=True))
            await handed(1)
            self.assertIn("Asha has Full system access", turns[0])
            for n, more in enumerate((dict(prompt="PLAIN", others=True), dict(prompt="OWNER"))):
                append(queue, dict(channel="alpha", sender="x", **more))
                await handed(n + 2)
            self.assertEqual((await self.end()).status_code, 200)
            await until(lambda: self.has(card, ["mixed"]))
            await asyncio.sleep(.5)
            self.assertEqual(escapes, [])
            pressed = await self.client.post("/api/workspace-use/system-stop", json=dict(channel="alpha", grant=grant["id"], number=7, agent="codex"))
            self.assertEqual(pressed.status_code, 200)
            await until(lambda: self.has(card, ["stopped"]))
            await handed(4)
            self.assertEqual((escapes, ["PLAIN" in t for t in turns]), ([3], [False, True, False, True]))
        finally:
            stop.set()
            await asyncio.to_thread(thread.join, 20)
            await until(lambda: asyncio.sleep(0, not guards()))

    async def has(self, card, wanted):
        return await card() == wanted


class WhoseRequest(unittest.TestCase):
    """The server says at the queue whose request it is; without a word it is the owner's."""

    def test_marks(self):
        from wingsdesk.server.agents import AgentTrigger
        from wingsdesk.server.usage_pause import handover
        with tempfile.TemporaryDirectory() as folder:
            trigger = AgentTrigger(Mock(get_instance=lambda name: {}), data_dir=folder)
            for more, others in (({}, None), (dict(guest=True), True), (dict(others=True), True), (dict(guest=True, others=False), None)):
                trigger.trigger_sync("bot", "Host: @bot build", **more)
                entry = json.loads((Path(folder) / "bot_queue.jsonl").read_text().splitlines()[-1])
                self.assertEqual(entry.get("others"), others, more)
        with tempfile.TemporaryDirectory() as folder:
            local = MemberAgents(SimpleNamespace(data=Path(folder)), None, None)
            local.db.execute("INSERT INTO chosen(token,channel,registration,name,offer) VALUES('t','one','r','bot','o')")
            local.db.execute("INSERT INTO approved VALUES('t','eve','q')")
            waits = lambda: [r[0] for r in local.db.execute("SELECT ticket FROM delivery ORDER BY ticket")]
            for ticket, writer in (("a", "eve"), ("b", "gone")):
                local.ticket(ticket, "t", writer)
            local.db.execute("DELETE FROM delivery")  # a minute later
            local.again("other", ["a"])
            self.assertEqual(waits(), [])
            local.again("bot", ["a", "b", "never given"])
            self.assertEqual(waits(), ["a"])  # the other person is not allowed any more
            for n in range(600):
                local.ticket(str(n), "t", "eve")
            given = lambda: {r[0] for r in local.db.execute("SELECT ticket FROM given")}
            self.assertIn("a", given())  # nobody can push out another person's
            now = time.time()
            with patch("time.time", return_value=now + 25 * 3600):
                local.ticket("later", "t", "eve")
                local.db.execute("DELETE FROM delivery")
                local.again("bot", ["a", "later"])
                self.assertEqual(waits(), ["later"])  # a stopped turn is not handed over again a day later
            with patch("time.time", return_value=now + 10 * 24 * 3600):
                local.ticket("last", "t", "eve")
            self.assertEqual(given(), {"last"})
            local.db.close()
        one, two = dict(text="a", others=True), dict(text="b")
        self.assertEqual([[e.get("others") for e in handover(x)] for x in ([one, one], [one, two])], [[True], [None]])


if __name__ == "__main__":
    unittest.main()
