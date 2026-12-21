"""Two threads change the same thing: the last news a page gets is what was saved last."""
import asyncio
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wingsdesk.server import events, state
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.session_store import SessionStore


class Page:
    def __init__(self):
        self.last = {}

    async def send_text(self, data):
        event = json.loads(data)
        self.last[event["type"]] = event["data"]


class EventOrderTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.page, folder = Page(), Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.before = state._event_loop, state.jobs, state.rules, state.schedules, state.session_store, state.session_engine, state.store, set(state.ws_clients), sys.getswitchinterval()
        state._event_loop = asyncio.get_running_loop()
        state.jobs, state.rules, state.schedules, state.session_store = (kind(str(folder / f"{kind.__name__}.json")) for kind in (JobStore, RuleStore, ScheduleStore, SessionStore))
        state.session_engine = state.store = None
        for store in (state.jobs, state.rules, state.schedules, state.session_store):
            store._save = lambda: None  # only the order counts here
        state.jobs.on_change(events._on_job_change)
        state.rules.on_change(events._on_rule_change)
        state.schedules.on_change(events._on_schedule_change)
        state.session_store.on_change(events._on_session_change)
        state.ws_clients.clear()
        state.ws_clients.add(self.page)
        sys.setswitchinterval(1e-6)

    async def asyncTearDown(self):
        state._event_loop, state.jobs, state.rules, state.schedules, state.session_store, state.session_engine, state.store, clients, interval = self.before
        state.ws_clients.clear()
        state.ws_clients.update(clients)
        sys.setswitchinterval(interval)

    async def race(self, kind, changes, saved):
        for _ in range(400):
            start = threading.Barrier(len(changes))
            def work(change):
                start.wait()
                change()
            threads = [threading.Thread(target=work, args=(c,)) for c in changes]
            for t in threads:
                t.start()
            while any(t.is_alive() for t in threads):
                await asyncio.sleep(0)
            for _ in range(5):
                await asyncio.sleep(0)
            self.assertEqual(self.page.last[kind], saved())

    async def test_jobs(self):
        job = state.jobs.create("Race", "job", "general", "asha")["id"]
        await self.race("job", [lambda s=s: state.jobs.update_status(job, s) for s in ("open", "done", "archived")], lambda: state.jobs.get(job))

    async def test_rules(self):
        rule = state.rules.propose("Race", "asha")["id"]
        await self.race("rule", [lambda: state.rules.activate(rule), lambda: state.rules.make_draft(rule), lambda: state.rules.edit(rule, text="Other")],
                        lambda: state.rules.get(rule))

    async def test_schedules(self):
        one = state.schedules.create("Race", ["claude"], interval_seconds=3600)["id"]
        await self.race("schedule", [lambda: state.schedules.toggle(one), lambda: state.schedules.update(one, "Other"), lambda: state.schedules.toggle(one)],
                        lambda: state.schedules.get(one))

    async def test_sessions(self):
        plan = {"name": "Race", "phases": [{"name": "One", "participants": ["writer"]}]}
        one = state.session_store.create("race", "general", {"writer": "claude"}, "asha", plan=plan)["id"]
        await self.race("session", [lambda: state.session_store.set_waiting(one, "claude"), lambda: state.session_store.advance_turn(one),
                                    lambda: state.session_store.set_choice(one, 7)], lambda: state.session_store.get(one))


if __name__ == "__main__":
    unittest.main()
