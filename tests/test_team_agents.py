import unittest
from concurrent.futures import ThreadPoolExecutor

from wingsdesk.team.agents import TeamAgents


class TeamAgentsTests(unittest.TestCase):
    def setUp(self):
        self.picker = TeamAgents()
        self.instances = {
            name: dict(identity_id=str(i), name=name, state="active", label=name.title(),
                       epoch=1, registered_at=10, token="private")
            for i, name in enumerate(("codex", "codex-2"))
        }
        self.status = {name: dict(available=True, busy=True, role="private")
                       for name in self.instances}
        self.args = self.instances, self.status

    def test_picker_is_private_and_per_room(self):
        self.assertEqual(self.picker.shared(*self.args), [])
        self.assertEqual(self.picker.options(*self.args), [
            dict(name="codex", label="Codex", shared=False),
            dict(name="codex-2", label="Codex-2", shared=False)])
        rows = self.picker.select(*self.args, ["codex-2"])
        self.assertEqual([r["shared"] for r in rows], [False, True])
        self.assertEqual(self.picker.shared(*self.args), ["codex-2"])
        self.assertEqual(TeamAgents().shared(*self.args), [])
        self.picker.select(*self.args, [])
        self.assertEqual(self.picker.shared(*self.args), [])

    def test_replacement_before_or_after_selection(self):
        self.picker.options(*self.args)
        self.picker.select(*self.args, ["codex"])
        self.instances["codex"]["identity_id"] = "replacement"
        with self.assertRaises(ValueError):
            self.picker.select(*self.args, ["codex"])
        self.assertEqual(self.picker.shared(*self.args), [])
        self.picker.options(*self.args)
        self.picker.select(*self.args, ["codex"])
        self.instances["codex"]["epoch"] += 1
        self.assertEqual(self.picker.shared(*self.args), [])

    def test_offline_does_not_auto_resume(self):
        self.picker.options(*self.args)
        self.picker.select(*self.args, ["codex"])
        self.status["codex"]["available"] = False
        self.assertEqual(self.picker.shared(*self.args), [])
        self.status["codex"]["available"] = True
        self.assertEqual(self.picker.shared(*self.args), [])
        with self.assertRaises(ValueError):
            self.picker.select(*self.args, ["codex"])

    def test_invalid_requests_are_atomic(self):
        with self.assertRaises(ValueError):
            self.picker.select(*self.args, ["codex"])
        self.picker.options(*self.args)
        self.picker.select(*self.args, ["codex"])
        for bad in ("codex", None, ["codex-2", "unknown"], [{}]):
            with self.assertRaises(ValueError):
                self.picker.select(*self.args, bad)
            self.assertEqual(self.picker.shared(*self.args), ["codex"])
        self.instances["codex"]["state"] = "pending"
        del self.instances["codex-2"]["identity_id"]
        self.assertEqual(self.picker.options(*self.args), [])

    def test_concurrent_selections(self):
        self.picker.options(*self.args)
        def choose(name):
            rows = self.picker.select(*self.args, [name])
            return [row["name"] for row in rows if row["shared"]]
        names = list(self.instances) * 30
        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(list(pool.map(choose, names)), [[n] for n in names])
