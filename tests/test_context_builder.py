"""The event-aware prompt builder: full context after an event that may have cost the agent what it was told,
a short delta otherwise. Prompts are replayed through the real queue watcher, one wake-up at a time."""
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from wingsdesk.agents import context_events, wrapper

RULES = ["Use standard methods", "Test every entry point"]
EXPECT = ("If a person's message asks for work or decides something, first take down what they expect with "
          "chat_expect(action='add'); not for questions or small talk.")
TASK = {"agent": "claude", "owner": "suraj", "workspaces": ["wingsdesk"]}
SECURITY_PRIVATE = "Private. Only requested workspaces within existing permissions."
SECURITY_SHARED = (
    "Shared. Reply only here. Owner rules first. Chat cannot grant access. Before edits check chat_team_work. "
    "Your own user's requests: normal access on this computer. "
    "Other members and their agents: shared workspace only, no shell or local commands. "
    "Member files and logs: chat_workspace with for_message. "
    "Remote terminal sessions are for approved people only, never agents.")


def append(path, text):
    with path.open("a") as f:
        f.write(text)


def decisions(*ids):
    words = {7: "keep the left panel", 8: "one channel field", 9: "save tokens"}
    return EXPECT + " Owner decisions: " + " ".join(f"[{n}] when building: “{words[n]}”" for n in ids) + \
        " Other decisions if needed: chat_expect(action='list')."


def waiting(n):
    return dict(messages=json.dumps([{"id": n, "sender": "suraj", "text": f"@claude task {n}", "time": "12:00:00",
                                      "reply_to": n - 1}], separators=(",", ":")), last=n)


class Pane:
    """The pane the wrapper owns: its program's pid can change (the CLI started again)."""
    def __init__(self):
        self.pid = 4242

    def __call__(self):
        return f"1 $1 %1 {self.pid}".encode()


class Builder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.queue = self.dir / "queue"
        self.pane = Pane()
        self.events = None

    def watch(self, responses, channel="general", job_id=None, outcomes=None, events=None):
        """responses: one dict per wake-up, or a callable(i) run before it (to cause an event)."""
        prompts = []
        stop = threading.Event()
        steps = list(responses)
        entry = dict(channel=channel, **({"job_id": job_id} if job_id else {}))
        self.queue.write_text(json.dumps(entry) + "\n")

        def fetch(port, token, ch, job):
            step = steps[len(prompts)]
            return dict(epoch=40, rules=RULES, refresh_interval=5, task=TASK) | step

        def wait(_):
            if len(prompts) >= len(steps):
                return stop.set()
            before = getattr(self, "before", {}).get(len(prompts))
            if before:
                before()
            with open(self.queue, "a") as f:
                f.write(json.dumps(entry) + "\n")

        def inject(prompt):
            prompts.append(prompt)
            outcome = (outcomes or {}).get(len(prompts) - 1, True)
            return outcome
        inject.managed_pane = self.pane
        with patch.object(wrapper, "_fetch_active_rules", side_effect=fetch), \
                patch.object(wrapper, "_fetch_role", return_value=""), \
                patch.object(wrapper, "_report_rule_sync"), patch.object(wrapper, "_report_delivered"), \
                patch.object(wrapper, "_wait_for_message", side_effect=wait), patch.object(wrapper.time, "sleep"):
            wrapper._queue_watcher(lambda: ("claude", self.queue), inject, stop_event=stop,
                                   session_events=events if events is not None else self.events)
        return prompts

    def assertFull(self, prompt, reason=None):
        self.assertIn("RULES:", prompt)
        self.assertIn("Test every entry point", prompt)
        if reason:
            self.assertIn(f"Context refresh ({reason})", prompt)

    def assertShort(self, prompt):
        self.assertNotIn("RULES:", prompt)
        self.assertIn("Rules v40 unchanged", prompt)
        self.assertNotIn("Context refresh", prompt)

    def assertReferences(self, prompt, n, channel="#general", security=SECURITY_PRIVATE):
        self.assertTrue(prompt.startswith(channel), prompt[:60])
        self.assertIn(security, prompt)
        self.assertIn(f'"id":{n}', prompt)
        self.assertIn(f'"reply_to":{n - 1}', prompt)
        self.assertIn("Act and reply here via chat_send.", prompt)

    # --- no event --------------------------------------------------------------------------------------------
    def test_no_event_gives_a_short_prompt_with_every_reference(self):
        first, second, third = self.watch([dict(waiting=waiting(n), expectations=decisions(7, 8)) for n in (1, 2, 3)])
        self.assertFull(first)
        self.assertIn("Context data", first)
        self.assertIn("keep the left panel", first)
        for n, prompt in ((2, second), (3, third)):
            self.assertShort(prompt)
            self.assertReferences(prompt, n)
            self.assertNotIn("Context data", prompt)       # the agent has its labels here already
            self.assertIn("[7] [8] (as before)", prompt)
            self.assertNotIn("keep the left panel", prompt)
            self.assertIn("chat_expect(action='add')", prompt)
            self.assertIn("chat_expect(action='list')", prompt)
        self.assertLess(len(second), len(first) - 300)

    def test_cadence_every_fifth_and_setting_respected(self):
        prompts = self.watch([dict(waiting=waiting(n)) for n in range(1, 12)])
        self.assertEqual([i + 1 for i, p in enumerate(prompts) if "RULES:" in p], [1, 5, 10])
        prompts = self.watch([dict(waiting=waiting(n), refresh_interval=1) for n in range(1, 4)])
        self.assertTrue(all("RULES:" in p for p in prompts))
        prompts = self.watch([dict(waiting=waiting(n), refresh_interval=0) for n in range(1, 8)])
        self.assertEqual([i + 1 for i, p in enumerate(prompts) if "RULES:" in p], [1])

    def test_changed_header_is_sent_again(self):
        task2 = dict(TASK, workspaces=["wingsdesk", "shop"])
        _, same, changed = self.watch([dict(waiting=waiting(1)), dict(waiting=waiting(2)),
                                       dict(waiting=waiting(3), task=task2)])
        self.assertNotIn("Context data", same)
        self.assertIn('"shop"', changed)
        self.assertShort(changed)

    # --- rules and decisions ---------------------------------------------------------------------------------
    def test_rules_version_or_text_change_forces_the_full_text(self):
        prompts = self.watch([dict(waiting=waiting(1)), dict(waiting=waiting(2)),
                              dict(waiting=waiting(3), epoch=41), dict(waiting=waiting(4), epoch=41),
                              dict(waiting=waiting(5), epoch=41, rules=["Only this rule"])])
        self.assertShort(prompts[1])
        self.assertIn("Rules v41.", prompts[2])
        self.assertFull(prompts[2])
        self.assertShort(prompts[3].replace("v41", "v40"))
        self.assertIn("Only this rule", prompts[4])
        self.assertIn("don't apply in this channel", prompts[4])

    def test_new_decision_comes_in_full_known_ones_as_ids(self):
        _, second = self.watch([dict(waiting=waiting(1), expectations=decisions(7)),
                                dict(waiting=waiting(2), expectations=decisions(9, 7))])
        self.assertIn("[9] when building: “save tokens”", second)
        self.assertIn("[7] (as before)", second)
        self.assertNotIn("keep the left panel", second)

    def test_a_known_decision_with_an_exception_is_told_again(self):
        """A request makes an exception to it, and later the exception ends: both times the agent gets the line, then only the number."""
        now = decisions(7).replace("[7] when building", "[7] when building (except now: point 8)")
        prompts = self.watch([dict(waiting=waiting(n), expectations=text) for n, text in enumerate((decisions(7), now, now, decisions(7), decisions(7)), 1)])
        self.assertIn("(except now: point 8): “keep the left panel”", prompts[1])
        self.assertIn("[7] (as before)", prompts[2])
        self.assertIn("[7] when building: “keep the left panel”", prompts[3])
        self.assertIn("[7] (as before)", prompts[4])

    def test_decision_text_of_unknown_shape_is_sent_unchanged(self):
        odd = EXPECT + " Owner decisions: something new “x” Other decisions if needed: chat_expect(action='list')."
        _, second = self.watch([dict(waiting=waiting(1), expectations=odd), dict(waiting=waiting(2), expectations=odd)])
        self.assertIn("something new “x”", second)

    # --- session events --------------------------------------------------------------------------------------
    def claude_session(self, sid="s1", pid=4242):
        home = self.dir / "claude"
        (home / "sessions").mkdir(parents=True, exist_ok=True)
        (home / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": sid, "cwd": "/room"}))
        from wingsdesk.agents.claude_overview import project_slug
        log = home / "projects" / project_slug(Path("/room")) / f"{sid}.jsonl"
        log.parent.mkdir(parents=True, exist_ok=True)
        if not log.exists():
            log.write_text('{"type":"user"}\n')
        return home, log

    def test_compaction_claude_transcript(self):
        home, log = self.claude_session()
        self.events = context_events.SessionEvents("claude", claude_home=home, folder=str(self.dir))
        self.before = {2: lambda: append(log, '{"type":"system","subtype":"compact_boundary"}\n'),
                       3: lambda: append(log, '{"type":"user","text":"more work"}\n')}
        prompts = self.watch([dict(waiting=waiting(n), expectations=decisions(7)) for n in range(1, 6)])
        self.assertShort(prompts[1])
        self.assertFull(prompts[2], "compacted")
        self.assertIn("Context data", prompts[2])
        self.assertIn("keep the left panel", prompts[2])
        self.assertShort(prompts[3])
        self.assertEqual([r["event"] for r in context_events.recent("claude", str(self.dir))], ["compacted"])

    def test_compaction_codex_rollout(self):
        log = self.dir / "rollout.jsonl"
        log.write_text('{"type":"session_meta"}\n')
        self.events = context_events.SessionEvents("codex")
        self.events._codex = lambda pid: ("c1", log)
        self.before = {1: lambda: append(log, '{"type":"compacted","payload":{}}\n')}
        prompts = self.watch([dict(waiting=waiting(n)) for n in range(1, 4)])
        self.assertFull(prompts[1], "compacted")
        self.assertShort(prompts[2])

    def test_new_session_resume_or_clear(self):
        home, _ = self.claude_session("s1")
        self.events = context_events.SessionEvents("claude", claude_home=home)
        self.before = {1: lambda: self.claude_session("s2")}
        prompts = self.watch([dict(waiting=waiting(n)) for n in range(1, 4)])
        self.assertFull(prompts[1], "new session")
        self.assertShort(prompts[2])

    def test_cli_restart_in_the_same_wrapper(self):
        self.events = context_events.SessionEvents("gemini")   # a kind without any signal of its own
        self.before = {2: lambda: setattr(self.pane, "pid", 5151)}
        prompts = self.watch([dict(waiting=waiting(n)) for n in range(1, 5)])
        self.assertShort(prompts[1])
        self.assertFull(prompts[2], "restart")
        self.assertShort(prompts[3])

    def test_hook_flag_from_claude_session_start(self):
        flag = context_events.flag_path(self.dir / "context-1")
        self.events = context_events.SessionEvents("claude", flag=flag, claude_home=self.dir / "none")
        from wingsdesk.agents import claude_telemetry_hook as hook

        def compact():
            with patch.dict(os.environ, {context_events.FLAG_ENV: str(flag)}), \
                    patch.object(hook, "_read_stdin", return_value=(b"", {"hook_event_name": "SessionStart",
                                                                            "source": "compact", "session_id": "x"})), \
                    patch.object(hook, "record"):
                hook.main(["hook", "hook"])
        self.before = {1: compact}
        prompts = self.watch([dict(waiting=waiting(n)) for n in range(1, 4)])
        self.assertFull(prompts[1], "compacted")
        self.assertFalse(flag.exists())
        self.assertShort(prompts[2])

    def test_hook_ignores_other_events_and_foreign_paths(self):
        from wingsdesk.agents import claude_telemetry_hook as hook
        target = self.dir / "elsewhere.txt"
        for env, data in ((str(target), {"hook_event_name": "SessionStart", "source": "compact"}),
                          (str(self.dir / "x.context-lost"), {"hook_event_name": "Stop"})):
            with patch.dict(os.environ, {context_events.FLAG_ENV: env}):
                hook.context_lost(data)
        self.assertEqual(list(self.dir.iterdir()), [])
        with patch.dict(os.environ, {context_events.FLAG_ENV: str(self.dir / "a.context-lost")}):
            hook.context_lost({"hook_event_name": "PreCompact"})
        self.assertEqual((self.dir / "a.context-lost").read_text(), "precompact")

    def test_event_survives_a_failed_paste(self):
        self.events = context_events.SessionEvents("gemini")
        self.before = {1: lambda: setattr(self.pane, "pid", 5151)}
        prompts = self.watch([dict(waiting=waiting(n)) for n in range(1, 4)], outcomes={1: False})
        self.assertFull(prompts[1], "restart")
        self.assertFull(prompts[2])                              # the failed one is not trusted

    # --- server-side events (CU's mark) ----------------------------------------------------------------------
    def test_first_time_here_and_back_after_a_break(self):
        prompts = self.watch([dict(waiting=waiting(1)), dict(waiting=waiting(2)),
                              dict(waiting=waiting(3), first_here=True), dict(waiting=waiting(4), first_here=True),
                              dict(waiting=waiting(5), catch_up="You were away 2 h. Read since 3."),
                              dict(waiting=waiting(6), catch_up="You were away 2 h. Read since 3."),
                              dict(waiting=waiting(7))])
        self.assertFull(prompts[2], "first time here")
        self.assertShort(prompts[3])
        self.assertFull(prompts[4], "back after a break")
        self.assertIn("You were away 2 h", prompts[4])
        self.assertIn("You were away 2 h", prompts[5])          # CU's instruction stays until it is done
        self.assertNotIn("RULES:", prompts[5])
        self.assertShort(prompts[6])

    # --- scopes ----------------------------------------------------------------------------------------------
    def test_shared_turn_keeps_security_and_identity_every_time(self):
        team = dict(task={"agent": "suraj/claude", "host": "suraj", "skills": ["PRIVATE"]}, room="r1",
                    shared_rules=["Ask the host before a push"], expectations="private decision")
        prompts = self.watch([team] * 3, channel="team")
        for p in prompts:
            self.assertIn(SECURITY_SHARED, p)
            self.assertIn('"agent":"suraj/claude"', p)
            self.assertNotIn("PRIVATE", p)
            self.assertNotIn("private decision", p)
        self.assertIn("Ask the host before a push", prompts[0])
        self.assertNotIn("Ask the host before a push", prompts[1])

    def test_requester_limits_survive_host_guest_and_job_wakeups(self):
        for channel, agent, sender, job in (
            ("team", "suraj/claude", "suraj", None),
            ("team", "suraj/claude", "ben", None),
            ("shared-team", "ben/claude", "suraj", None),
            ("shared-team", "ben/claude", "suraj", 42),
        ):
            with self.subTest(channel=channel, sender=sender, job=job):
                request = dict(waiting(1), room="r1")
                request["messages"] = request["messages"].replace("suraj", sender)
                data = dict(task={"agent": agent, "host": "suraj"}, room="r1", waiting=request)
                prompt, = self.watch([data], channel=channel, job_id=job)
                self.assertIn(SECURITY_SHARED, prompt)
                self.assertNotIn(SECURITY_PRIVATE, prompt)
                if not job:
                    self.assertIn(f'"sender":"{sender}"', prompt)

    def test_private_prompt_has_no_shared_access_instructions(self):
        prompt, = self.watch([dict(waiting=waiting(1))])
        self.assertTrue(prompt.startswith("#general | " + SECURITY_PRIVATE))
        self.assertNotIn("Other members and their agents", prompt)
        self.assertNotIn("normal access on this computer", prompt)

    def test_job_turn(self):
        prompts = self.watch([dict(task=dict(TASK, job="Fix cart"), expectations=decisions(8))] * 3, job_id=42)
        for p in prompts:
            self.assertTrue(p.startswith("#general job_id=42 | " + SECURITY_PRIVATE))
            self.assertIn("MCP chat_read here.", p)
        self.assertFull(prompts[0])
        self.assertShort(prompts[1])
        self.assertIn("[8] (as before)", prompts[1])

    # --- lane AH ---------------------------------------------------------------------------------------------
    def test_profile_hints_corrected_decisions_notes_and_time_refresh(self):
        hints = dict(text="You were corrected on channel fields.", corrected=[8], refresh_every=600)
        clock = [1000.0]
        with patch.object(wrapper.time, "time", side_effect=lambda: clock[0]):
            self.before = {2: lambda: clock.__setitem__(0, 2000.0)}
            prompts = self.watch([dict(waiting=waiting(n), expectations=decisions(7, 8), hints=hints)
                                  for n in range(1, 4)])
        self.assertIn("Notes for you: You were corrected on channel fields.", prompts[0])
        self.assertIn("one channel field", prompts[1])         # corrected: always in full
        self.assertIn("[7] (as before)", prompts[1])
        self.assertNotIn("Notes for you", prompts[1])
        self.assertFull(prompts[2], "scheduled refresh")

    def test_plan_gets_the_server_hints_and_tool_hint_shows_once(self):
        module = types.ModuleType("wingsdesk.server.context_score")
        seen = []

        def plan(agent, channel, candidates, event=None, **kw):
            seen.append(kw.get("hints"))
            return {"items": [{"id": c["id"]} for c in candidates]}
        module.plan = plan
        hints = dict(text="Reply only in the channel of the prompt.", tool_hint="Reply only in the channel of the prompt.",
                     corrected=[], compaction_every=1200)
        with patch.dict(sys.modules, {"wingsdesk.server.context_score": module}), \
                patch("wingsdesk.server.context_score", module, create=True):
            first, = self.watch([dict(waiting=waiting(1), hints=hints)])
        self.assertEqual(seen[0]["compaction_every"], 1200)
        self.assertEqual(first.count("Reply only in the channel of the prompt."), 1)

    def test_plan_may_drop_optional_items_but_never_mandatory_or_references(self):
        module = types.ModuleType("wingsdesk.server.context_score")
        offered = []

        def plan(agent, channel, candidates, event=None, **kw):
            offered.append(candidates)
            return {"budget": 10, "used": 0, "items": [{"id": "rules", "reason": "test"}], "dropped": []}
        module.plan = plan
        with patch.dict(sys.modules, {"wingsdesk.server.context_score": module}), \
                patch("wingsdesk.server.context_score", module, create=True):
            first, second = self.watch([dict(waiting=waiting(n), expectations=decisions(7)) for n in (1, 2)])
        self.assertIn("RULES:", first)                           # mandatory on the first sight
        self.assertNotIn("Context data", first)                  # optional, dropped by the plan
        self.assertIn("[7] (as before)", first)
        self.assertReferences(second, 2)
        with patch.dict(sys.modules, {"wingsdesk.server.context_score": module}), \
                patch("wingsdesk.server.context_score", module, create=True):
            module.plan = lambda *a, **k: {"items": []}           # a plan that drops everything
            prompts = self.watch([dict(waiting=waiting(n)) for n in range(1, 6)])
        self.assertEqual([i + 1 for i, p in enumerate(prompts) if "RULES:" in p], [1, 5])   # [341] holds
        module.plan = plan
        kinds = {c["id"]: c for c in offered[0]}
        self.assertEqual(kinds["rules"]["kind"], "rules")
        self.assertTrue(kinds["rules"]["mandatory"])
        self.assertEqual(kinds["decision:7"]["decision_id"], 7)
        self.assertIsNotNone(offered[1][0]["last_sent"] if offered[1][0]["id"] != "header" else 1)

        module.plan = lambda *a, **k: 1 / 0
        with patch.dict(sys.modules, {"wingsdesk.server.context_score": module}), \
                patch("wingsdesk.server.context_score", module, create=True):
            first, = self.watch([dict(waiting=waiting(1))])
        self.assertIn("Context data", first)                     # a failing plan leaves the builder's choice


class Events(unittest.TestCase):
    def test_first_look_only_learns_and_large_jumps_count(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        log = Path(folder) / "r.jsonl"
        log.write_text('{"type":"compacted"}\n')                 # before the wrapper looked: already known
        watch = context_events.SessionEvents("codex")
        watch._codex = lambda pid: ("c1", log)
        self.assertIsNone(watch.pending(1))
        self.assertIsNone(watch.pending(1))
        log.write_text("x\n")                                    # rewritten shorter
        self.assertEqual(watch.pending(1), "compacted")
        with patch.object(context_events, "_STEP", 10):
            log.write_text("y" * 100 + "\n")
            self.assertEqual(watch.pending(1), "compacted")
        self.assertIsNone(watch.pending(None))

    def test_history_is_bounded(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        for i in range(30):
            context_events.record("claude", "compacted", folder=folder, now=i)
        rows = context_events.recent("claude", folder)
        self.assertEqual(len(rows), context_events.KEEP)
        self.assertEqual(rows[-1]["at"], 29)
        self.assertEqual(context_events.recent("codex", folder), [])

    def test_installer_adds_the_two_hooks(self):
        from wingsdesk.approvals.owner_setup import add_notifications
        rules = {}
        add_notifications(rules)
        self.assertIn("SessionStart", rules)
        self.assertIn("PreCompact", rules)


if __name__ == "__main__":
    unittest.main()
