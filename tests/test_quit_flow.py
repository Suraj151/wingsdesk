"""Quit stops agents: the decisions, without a window."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from wingsdesk.desktop import quit_flow as qf
from wingsdesk.desktop.agents import control_path

A = "a" * 32
B = "b" * 32
C = "c" * 32


class Room:
    """Fake sessions, busy check and stop. `states[(name, token)]` is a list: each check takes the next value."""

    def __init__(self, sessions, states, *, snapshot=None, fail=(), stuck=()):
        self.list = list(sessions)
        self.states = {k: list(v) for k, v in states.items()}
        self.snap = {"sessions": []} if snapshot is None else snapshot
        self.fail, self.stuck = set(fail), set(stuck)
        self.stopped, self.checks, self.snapshots = [], [], 0
        self.on_check = None

    def room_snapshot(self, client):
        self.snapshots += 1
        if isinstance(self.snap, Exception):
            raise self.snap
        return self.snap

    def check_activity(self, directory, name, expected, snapshot):
        self.checks.append((name, expected))
        if self.on_check:
            self.on_check(name, expected)
        values = self.states[(name, expected)]
        value = values.pop(0) if len(values) > 1 else values[0]
        if isinstance(value, Exception):
            raise value
        return value

    def sessions(self, directory):
        return list(self.list)

    def stop(self, directory, name, token):
        if name in self.fail:
            return "Unable to request a stop. Check the agent terminal."
        self.stopped.append((name, token))
        if name not in self.stuck:
            self.list.remove((name, token))
        return ""

    def live(self, directory, name, token):
        return (name, token) in self.list

    def flow(self):
        return qf.QuitFlow(Path("/nonexistent"), object(), activity=self, sessions=self.sessions, stop=self.stop,
                           live=self.live, wait=1, sleep=lambda s: None, clock=_Clock())


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 0.3
        return self.t


IDLE = ("idle", "idle for 20 s")
BUSY = ("busy", "running tests in the background")


class Asker:
    def __init__(self, *answers):
        self.answers, self.dialogs = list(answers), []

    def __call__(self, dialog):
        self.dialogs.append(dialog)
        return self.answers.pop(0) if self.answers else "cancel"


class DecideTests(unittest.TestCase):
    def test_all_idle_stops_each_after_a_fresh_check_and_quits_without_asking(self):
        room = Room([("claude", A), ("codex", B)], {("claude", A): [IDLE], ("codex", B): [IDLE]})
        ask = Asker()
        self.assertEqual(qf.decide(room.flow(), ask), qf.QUIT)
        self.assertEqual(ask.dialogs, [])
        self.assertEqual(room.stopped, [("claude", A), ("codex", B)])
        # one check each to decide, one more each right before its stop, each stop with a fresh room snapshot
        self.assertEqual(room.checks, [("claude", A), ("codex", B), ("claude", A), ("codex", B)])
        self.assertEqual(room.snapshots, 3)

    def test_nothing_running_quits(self):
        self.assertEqual(qf.decide(Room([], {}).flow(), Asker()), qf.QUIT)

    def test_one_busy_asks_and_names_it_with_its_reason(self):
        room = Room([("claude", A), ("codex", B)], {("claude", A): [IDLE], ("codex", B): [BUSY]})
        ask = Asker("cancel")
        self.assertEqual(qf.decide(room.flow(), ask), qf.CANCEL)
        self.assertEqual(room.stopped, [])
        d = ask.dialogs[0]
        self.assertEqual(d.details, ("@codex: running tests in the background",))
        self.assertEqual([k for k, _ in d.buttons], ["stop", "keep", "cancel"])
        self.assertEqual([l for _, l in d.buttons], ["Stop agents and quit", "Keep running in background", "Cancel"])
        self.assertEqual(d.default, "cancel")

    def test_unknown_or_broken_status_counts_as_busy(self):
        for state in (("unknown", "status not checked yet"), ("sleeping", "?"), RuntimeError("boom"), "no-snap"):
            room = Room([("claude", A)], {("claude", A): [IDLE if state == "no-snap" else state]})
            if state == "no-snap":
                room.snap = None   # the room status could not be read at all
            ask = Asker("cancel")
            self.assertEqual(qf.decide(room.flow(), ask), qf.CANCEL, state)
            self.assertEqual(len(ask.dialogs), 1, state)
            self.assertEqual(room.stopped, [])

    def test_snapshot_that_raises_is_unknown(self):
        room = Room([("claude", A)], {("claude", A): [IDLE]}, snapshot=OSError("down"))
        ask = Asker("cancel")
        qf.decide(room.flow(), ask)
        self.assertIn("@claude: room status could not be read", ask.dialogs[0].details)

    def test_turning_busy_right_before_the_stop_brings_the_dialog(self):
        # claude: idle when deciding, busy at the check right before its stop (a new request during quit)
        room = Room([("claude", A), ("codex", B)], {("claude", A): [IDLE, BUSY], ("codex", B): [IDLE]})
        ask = Asker("cancel")
        self.assertEqual(qf.decide(room.flow(), ask), qf.CANCEL)
        self.assertEqual(room.stopped, [("codex", B)])   # the idle one is stopped, claude is not
        self.assertEqual(ask.dialogs[0].details, ("@claude: running tests in the background",))

    def test_session_started_during_quit_is_not_stopped_unasked(self):
        room = Room([("claude", A)], {("claude", A): [IDLE], ("codex", C): [BUSY]})

        def appear(name, token):
            if len(room.checks) == 2 and ("codex", C) not in room.list:
                room.list.append(("codex", C))
        room.on_check = appear
        ask = Asker("cancel")
        self.assertEqual(qf.decide(room.flow(), ask), qf.CANCEL)
        self.assertEqual(room.stopped, [("claude", A)])
        self.assertEqual(len(ask.dialogs), 1)
        self.assertIn("@codex: running tests in the background", ask.dialogs[0].details)

    def test_stop_agents_and_quit_stops_busy_ones_too(self):
        room = Room([("claude", A), ("codex", B)], {("claude", A): [BUSY], ("codex", B): [IDLE]})
        self.assertEqual(qf.decide(room.flow(), Asker("stop")), qf.QUIT)
        self.assertEqual(room.stopped, [("claude", A), ("codex", B)])

    def test_keep_running_stops_nothing(self):
        room = Room([("claude", A)], {("claude", A): [BUSY]})
        self.assertEqual(qf.decide(room.flow(), Asker("keep")), qf.KEEP)
        self.assertEqual(room.stopped, [])

    def test_failed_stop_names_the_agent_and_offers_try_again(self):
        room = Room([("claude", A), ("codex", B)], {("claude", A): [BUSY], ("codex", B): [IDLE]}, fail={"claude"})
        ask = Asker("stop", "retry", "keep")
        self.assertEqual(qf.decide(room.flow(), ask), qf.KEEP)
        failed = ask.dialogs[1]
        self.assertEqual(failed.text, "Could not stop @claude.")
        self.assertEqual([l for _, l in failed.buttons], ["Try again", "Keep running in background", "Cancel"])
        self.assertEqual(failed.default, "cancel")
        self.assertEqual(ask.dialogs[2].text, "Could not stop @claude.")   # tried again: only claude
        self.assertEqual(room.stopped, [("codex", B)])

    def test_try_again_succeeds(self):
        room = Room([("claude", A)], {("claude", A): [BUSY]}, fail={"claude"})

        def ask(dialog):
            if dialog.buttons[0][0] == "retry":
                room.fail.clear()
                return "retry"
            return "stop"
        self.assertEqual(qf.decide(room.flow(), ask), qf.QUIT)
        self.assertEqual(room.stopped, [("claude", A)])

    def test_a_stop_that_never_ends_counts_as_failed(self):
        room = Room([("claude", A)], {("claude", A): [IDLE]}, stuck={"claude"})
        ask = Asker("cancel")
        self.assertEqual(qf.decide(room.flow(), ask), qf.CANCEL)
        self.assertEqual(ask.dialogs[0].details, ("@claude: it did not stop within 1 seconds",))

    def test_team_host_is_told_teammates_disconnect(self):
        room = Room([("claude", A)], {("claude", A): [IDLE]}, snapshot={"hosting": True})
        ask = Asker("cancel")
        self.assertEqual(qf.decide(room.flow(), ask), qf.CANCEL)   # asks even when every agent is idle
        self.assertIn(qf.HOSTING, ask.dialogs[0].details)
        self.assertEqual(room.stopped, [])
        room = Room([("claude", A)], {("claude", A): [BUSY]})
        ask = Asker("cancel")
        qf.decide(room.flow(), ask)
        self.assertNotIn(qf.HOSTING, ask.dialogs[0].details)

    def test_unsaved_edits_are_warned_first(self):
        room = Room([("claude", A)], {("claude", A): [BUSY]}, snapshot={"hosting": True})
        ask = Asker("cancel")
        qf.decide(room.flow(), ask, unsaved=True)
        self.assertEqual(ask.dialogs[0].details[0], qf.UNSAVED)
        room = Room([("claude", A)], {("claude", A): [IDLE]})   # idle agents, but text would be lost: ask
        ask = Asker("cancel")
        self.assertEqual(qf.decide(room.flow(), ask, unsaved=True), qf.CANCEL)
        self.assertEqual(ask.dialogs[0].details, (qf.UNSAVED,))
        self.assertEqual(room.stopped, [])

    def test_agents_started_elsewhere_are_named_never_stopped(self):
        room = Room([("claude", A)], {("claude", A): [IDLE]})
        seen = []
        ask = Asker("stop")
        self.assertEqual(qf.decide(room.flow(), ask, others=lambda own: seen.append(own) or ["@gemini: working"]),
                         qf.QUIT)
        self.assertEqual(seen[0], {"claude"})
        self.assertIn("@gemini: working", ask.dialogs[0].details)
        self.assertEqual(room.stopped, [("claude", A)])

    def test_a_dialog_that_fails_or_answers_oddly_is_cancel(self):
        def boom(dialog):
            raise RuntimeError("no dialog")
        for ask in (boom, lambda d: None, lambda d: "retry"):
            room = Room([("claude", A)], {("claude", A): [BUSY]})
            self.assertEqual(qf.decide(room.flow(), ask), qf.CANCEL)
            self.assertEqual(room.stopped, [])

    def test_a_session_that_ended_by_itself_is_not_stopped_again(self):
        room = Room([("claude", A)], {("claude", A): [IDLE]})

        def ends(name, token):
            if len(room.checks) == 1:
                room.list.clear()
        room.on_check = ends
        self.assertEqual(qf.decide(room.flow(), Asker()), qf.QUIT)
        self.assertEqual(room.stopped, [])

    def test_endless_changes_end_in_cancel(self):
        room = Room([("claude", A)], {("claude", A): [IDLE, BUSY] * 50})
        self.assertEqual(qf.decide(room.flow(), Asker(), rounds=3), qf.CANCEL)
        self.assertEqual(room.stopped, [])


class RealFilesTests(unittest.TestCase):
    """app_sessions and stop_session against the real registry and control files."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="wd-quit-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        rows = {"claude": {"name": "claude", "base": "claude", "token": A},
                "codex": {"name": "codex", "base": "codex", "token": B}}
        (self.dir / "registry.json").write_text(json.dumps({"instances": rows}))
        control_path(self.dir, A).touch()   # only claude was started by this app

    def test_only_sessions_with_this_apps_stop_control_count(self):
        self.assertEqual(qf.app_sessions(self.dir), [("claude", A)])

    def test_a_symlinked_control_is_ignored(self):
        control_path(self.dir, B).symlink_to(self.dir / "registry.json")
        self.assertEqual(qf.app_sessions(self.dir), [("claude", A)])

    def test_stop_requests_the_exact_session(self):
        self.assertNotEqual(qf.stop_session(self.dir, "claude", C), "")   # another session: nothing sent
        self.assertFalse(control_path(self.dir, C).with_suffix(".stop").exists())
        self.assertEqual(qf.stop_session(self.dir, "claude", A), "")
        self.assertTrue(control_path(self.dir, A).with_suffix(".stop").is_file())
        self.assertTrue(qf.still_live(self.dir, "claude", A))
        self.assertFalse(qf.still_live(self.dir, "claude", C))


class DialogWindowTests(unittest.TestCase):
    """The real Qt dialog on an offscreen screen: labels, Cancel as the default and Esc, each button's answer."""

    @classmethod
    def setUpClass(cls):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from qtpy import QtWidgets
        except Exception as exc:   # no Qt in this Python
            raise unittest.SkipTest(f"Qt not available: {exc}")
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def run_dialog(self, dialog, act):
        from qtpy import QtCore, QtWidgets
        seen = {}

        def poke():
            box = QtWidgets.QApplication.activeModalWidget()
            if box is None:
                QtCore.QTimer.singleShot(20, poke)
                return
            seen["buttons"] = [b.text() for b in box.buttons()]
            seen["default"] = box.defaultButton().text()
            seen["escape"] = box.escapeButton().text()
            seen["text"], seen["info"] = box.text(), box.informativeText()
            act(box)
        QtCore.QTimer.singleShot(0, poke)
        return qf.show_dialog(None, dialog), seen

    def test_buttons_default_and_escape(self):
        from qtpy import QtCore, QtGui, QtWidgets
        dialog = qf.agent_dialog([qf.Check("codex", B, "busy", "running tests")], hosting=True, unsaved=True)

        def escape(box):
            QtWidgets.QApplication.sendEvent(box, QtGui.QKeyEvent(QtCore.QEvent.Type.KeyPress, QtCore.Qt.Key.Key_Escape,
                                                                  QtCore.Qt.KeyboardModifier.NoModifier))
        answer, seen = self.run_dialog(dialog, escape)
        self.assertEqual(answer, "cancel")
        self.assertEqual(sorted(seen["buttons"]), sorted(["Stop agents and quit", "Keep running in background", "Cancel"]))
        self.assertEqual((seen["default"], seen["escape"]), ("Cancel", "Cancel"))
        self.assertEqual(seen["info"].splitlines(), [qf.UNSAVED, "@codex: running tests", qf.HOSTING])

    def test_each_button_answers(self):
        for label, key in (("Stop agents and quit", "stop"), ("Keep running in background", "keep"), ("Cancel", "cancel")):
            dialog = qf.agent_dialog([qf.Check("codex", B, "busy", "running tests")])
            answer, _ = self.run_dialog(dialog, lambda box: next(b for b in box.buttons() if b.text() == label).click())
            self.assertEqual(answer, key)
        dialog = qf.failed_dialog([(qf.Check("claude", A, "busy", "x"), "it did not stop within 10 seconds")])
        answer, seen = self.run_dialog(dialog, lambda box: next(b for b in box.buttons() if b.text() == "Try again").click())
        self.assertEqual(answer, "retry")
        self.assertEqual(seen["text"], "Could not stop @claude.")
        self.assertEqual(seen["default"], "Cancel")


if __name__ == "__main__":
    unittest.main()
