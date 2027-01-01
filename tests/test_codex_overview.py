"""Only synthetic Codex rollouts are used here."""
import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4


PROMPT = "private-prompt-canary"
CREDENTIAL = "private-token-canary"


class CodexOverviewTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"CODEX_HOME": str(self.home)}))
        from wingsdesk.agents import codex_overview
        self.overview = codex_overview
        self.cwd = self.home / "room"
        self.cwd.mkdir()
        self.now = datetime.now(timezone.utc).astimezone()
        self.folder = self.home / "sessions" / self.now.strftime("%Y/%m/%d")
        self.folder.mkdir(parents=True)

    def append(self, path, kind, **payload):
        row = {"timestamp": self.now.isoformat(), "type": kind, "payload": payload}
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row) + "\n")

    def session(self, *, cwd=None, parent=None, name="probe"):
        sid = str(uuid4())
        path = self.folder / f"rollout-{self.now:%Y-%m-%dT%H-%M-%S}-{sid}.jsonl"
        data = {"id": sid, "cwd": str(cwd or self.cwd), "source": "cli",
                "timestamp": self.now.isoformat(), "base_instructions": {"text": PROMPT}}
        if parent:
            data.update(parent_thread_id=parent, agent_path="/root/" + name,
                        source={"subagent": {"thread_spawn": {"parent_thread_id": parent,
                                                               "agent_path": "/root/" + name}}})
        self.append(path, "session_meta", **data)
        self.append(path, "event_msg", type="task_started", turn_id="a")
        return sid, path

    def snapshot(self):
        out = self.overview.snapshot(self.cwd)
        # A worker's own last message is shown to the owner (`said`); everything else stays inside.
        encoded = json.dumps({**out, "children": [{k: v for k, v in kid.items() if k != "said"} for kid in out.get("children", [])]})
        for secret in (PROMPT, CREDENTIAL, str(self.home)):
            self.assertNotIn(secret, encoded)
        return out

    def test_usage_error_survives_complete_and_clears_on_retry(self):
        _, path = self.session()
        self.append(path, "event_msg", type="error", codex_error_info="usage_limit_exceeded", message=CREDENTIAL)
        self.append(path, "event_msg", type="task_complete")
        self.assertEqual(self.snapshot()["state"], "limited")
        self.append(path, "event_msg", type="task_started")
        self.assertEqual(self.snapshot()["state"], "working")
        self.append(path, "event_msg", type="error", message="You’ve hit your usage limit. " + PROMPT)
        self.assertEqual(self.snapshot()["state"], "limited")
        self.append(path, "event_msg", type="error", codex_error_info="context_window_exceeded")
        self.assertEqual(self.snapshot()["state"], "context_full")

    def test_empty_and_other_room(self):
        self.assertEqual(self.snapshot(), {})
        other = self.home / "room-other"
        other.mkdir()
        self.session(cwd=other)
        self.assertEqual(self.snapshot(), {})

    def test_working_tool_result_idle(self):
        _, path = self.session()
        self.append(path, "event_msg", type="user_message", message=PROMPT)
        self.assertEqual(self.snapshot()["state"], "working")
        self.append(path, "response_item", type="function_call", call_id="t",
                    name="exec_command", arguments=json.dumps({"cmd": CREDENTIAL}))
        self.assertEqual(self.snapshot()["state"], "tool")
        self.append(path, "response_item", type="function_call_output", call_id="t", output=CREDENTIAL)
        self.assertEqual(self.snapshot()["state"], "working")
        self.append(path, "event_msg", type="task_complete", last_agent_message=PROMPT)
        out = self.snapshot()
        self.assertEqual(out["state"], "idle")
        self.assertIsInstance(out["updated"], (int, float))

    def test_children_filtered_by_parent_thread(self):
        parent, _ = self.session()
        _, child = self.session(parent=parent)
        self.append(child, "event_msg", type="task_complete", last_agent_message=PROMPT)
        self.session(parent=str(uuid4()), name="unrelated")
        out = self.snapshot()
        self.assertEqual(out["state"], "working")
        self.assertEqual(len(out["children"]), 1)
        kid = out["children"][0]
        self.assertIn("probe", kid["name"])
        self.assertEqual(kid["state"], "idle")
        self.assertIsInstance(kid["updated"], (int, float))

    def kids(self):
        return sorted(k["state"] for k in self.snapshot().get("children", []))

    def test_worker_lifecycle_from_recorded_events(self):
        parent, _ = self.session()
        # Startup: a fresh worker is working.
        _, a = self.session(parent=parent, name="a")
        _, b = self.session(parent=parent, name="b")
        self.assertEqual(self.kids(), ["working", "working"])
        # Waiting: an open wait call is waiting, an open command is a tool.
        self.append(a, "response_item", type="function_call", call_id="w", name="wait", arguments=CREDENTIAL)
        self.append(b, "response_item", type="function_call", call_id="x", name="exec", arguments=CREDENTIAL)
        self.assertEqual(self.kids(), ["tool", "waiting"])
        self.append(a, "response_item", type="function_call_output", call_id="w", output=CREDENTIAL)
        self.append(a, "response_item", type="function_call", call_id="v", name="wait_agent", arguments="{}")
        self.assertEqual(self.kids(), ["tool", "waiting"])
        # Completion and interruption both finish a worker.
        self.append(a, "event_msg", type="task_complete", last_agent_message=PROMPT)
        self.append(b, "event_msg", type="turn_aborted", reason="interrupted")
        self.assertEqual(self.kids(), ["idle", "idle"])
        # Reconnect / follow-up: the same worker starts a new turn and counts again.
        self.append(b, "event_msg", type="task_started", turn_id="b2")
        self.assertEqual(self.kids(), ["idle", "working"])

    def test_a_worker_that_was_cut_off_does_not_work(self):
        parent, _ = self.session()
        _, a = self.session(parent=parent, name="a")
        _, b = self.session(parent=parent, name="b")
        self.append(b, "response_item", type="function_call", call_id="x", name="exec", arguments="{}")
        self.assertEqual(self.kids(), ["tool", "working"])
        old = time.time() - 1900
        for path in (a, b):
            os.utime(path, (old, old))
        self.assertEqual(self.kids(), ["unknown", "unknown"])

    def test_known_zero_workers_is_an_empty_list(self):
        parent, _ = self.session()
        self.assertEqual(self.snapshot()["children"], [])
        _, a = self.session(parent=parent)
        self.append(a, "event_msg", type="task_complete")
        self.assertEqual(self.kids(), ["idle"])

    def test_live_session_started_days_ago_is_found(self):
        old = self.home / "sessions" / (self.now - timedelta(days=4)).strftime("%Y/%m/%d")
        old.mkdir(parents=True)
        self.folder = old
        parent, path = self.session()
        self.folder = self.home / "sessions" / self.now.strftime("%Y/%m/%d")
        self.session(parent=parent)
        out = self.snapshot()
        self.assertEqual(out["state"], "working")
        self.assertEqual([k["state"] for k in out["children"]], ["working"])

    def aged(self, days, **kw):
        """A session whose rollout sits in the folder of the day `days` ago, like a long-running one."""
        saved = self.folder, self.now
        self.now = saved[1] - timedelta(days=days)
        self.folder = self.home / "sessions" / self.now.strftime("%Y/%m/%d")
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            return self.session(**kw)
        finally:
            self.folder, self.now = saved

    def picked(self, sid, selected=0.0):
        out = self.overview.snapshot(self.cwd, session=(sid, selected))
        self.assertNotIn(PROMPT, json.dumps(out))
        return out

    def forget(self):
        for table in (self.overview._found, self.overview._missed, self.overview._adopted):
            table.clear()

    def test_known_session_is_found_at_any_age_with_its_recent_workers(self):
        for days in (0, 2, 3, 4, 6, 7, 8, 30, 400):
            with self.subTest(days=days):
                self.forget()
                sid, path = self.aged(days)
                self.session(parent=sid, name="w%d" % days)      # its worker started today
                out = self.picked(sid)
                self.assertEqual(out["state"], "working")
                self.assertEqual(len(out["children"]), 1)
                self.append(path, "event_msg", type="task_complete")
                self.assertEqual(self.picked(sid)["state"], "idle")

    def test_unknown_id_keeps_the_dated_scan(self):
        sid, _ = self.aged(3)
        self.assertEqual(self.snapshot()["state"], "working")      # no marker: scan as before
        self.forget()
        old, _ = self.aged(8)
        self.overview._identity.cache_clear()
        for path in self.home.glob("sessions/*/*/*/*%s.jsonl" % sid):
            path.unlink()
        self.assertEqual(self.snapshot(), {})                      # beyond the scan without an ID
        self.assertEqual(self.picked(old)["state"], "working")     # with the ID it is found

    def test_selected_but_missing_id_never_borrows_another_session(self):
        other, _ = self.session()
        self.session(parent=other)
        self.assertEqual(self.picked(str(uuid4())), {})
        self.assertEqual(self.snapshot()["state"], "working")      # the other session is there

    def test_cached_path_survives_a_date_change_and_is_not_searched_again(self):
        sid, _ = self.aged(9)
        self.assertEqual(self.picked(sid)["state"], "working")
        later = date.today() + timedelta(days=1)
        class Tomorrow(date):
            @classmethod
            def today(cls):
                return later
        with patch.object(self.overview, "date", Tomorrow), \
             patch.object(Path, "glob", autospec=True, side_effect=Path.glob) as glob:
            self.assertEqual(self.picked(sid)["state"], "working")
        patterns = [call.args[1] for call in glob.call_args_list]
        self.assertFalse([p for p in patterns if sid in p], patterns)   # no search for the ID

    def test_removed_file_is_searched_again_and_a_moved_one_found(self):
        sid, path = self.aged(10)
        self.assertEqual(self.picked(sid)["state"], "working")
        path.unlink()
        self.assertEqual(self.picked(sid), {})
        moved = self.home / "sessions" / "2020" / "01" / "02" / path.name
        moved.parent.mkdir(parents=True)
        self.append(moved, "session_meta", id=sid, cwd=str(self.cwd), source="cli", timestamp=self.now.isoformat())
        self.append(moved, "event_msg", type="task_started")
        self.assertEqual(self.picked(sid), {})                     # within RETRY: no new search
        self.overview._missed.clear()
        self.assertEqual(self.picked(sid)["state"], "working")

    def test_new_session_is_picked_up_once_codex_writes_it_and_old_one_is_ignored(self):
        old, _ = self.session()                                    # the session before the switch
        self.session(parent=old)
        selected = datetime.now(timezone.utc).timestamp() + 60     # chosen "New session" after it
        self.assertEqual(self.picked("", selected), {})            # no rollout yet: nothing shown
        self.now = datetime.fromtimestamp(selected + 1, timezone.utc)
        new, path = self.session()
        out = self.picked("", selected)
        self.assertEqual((out["state"], out["children"]), ("working", []))
        self.assertEqual(self.overview._adopted[self.cwd, selected], new)
        self.append(path, "event_msg", type="task_complete")
        self.assertEqual(self.picked("", selected)["state"], "idle")

    def test_switching_sessions_in_one_folder_follows_the_selected_id(self):
        a, pa = self.aged(12)
        b, pb = self.aged(1)
        self.session(parent=a, name="a1")
        self.session(parent=b, name="b1")
        self.session(parent=b, name="b2")
        self.append(pb, "event_msg", type="task_complete")
        self.assertEqual((self.picked(a)["state"], len(self.picked(a)["children"])), ("working", 1))
        self.assertEqual((self.picked(b)["state"], len(self.picked(b)["children"])), ("idle", 2))
        self.assertEqual((self.picked(a)["state"], len(self.picked(a)["children"])), ("working", 1))

    def test_overview_reads_the_wrapper_marker(self):
        from wingsdesk.agents import overview
        from wingsdesk.desktop.sessions import publish_session
        from wingsdesk.agents.launch_settings import session_marker
        old, _ = self.aged(20)
        recent, path = self.session()
        self.append(path, "event_msg", type="task_complete")
        instance = dict(base="codex", registered_at=self.now.timestamp(), identity_id="b" * 32)
        cfg = {"server": {"data_dir": str(self.home)}, "agents": {"codex": {"command": "codex", "cwd": str(self.cwd)}}}
        def row():
            return overview.collect(cfg, {"codex": instance}, {"codex": {"available": True}})["agents"][0]
        marker = session_marker(self.home, instance)
        publish_session(marker, old)
        self.overview._identity.cache_clear()
        self.assertEqual(row()["state"], "working")
        self.assertTrue(self.overview._found[old].name.endswith(f"-{old}.jsonl"))
        publish_session(marker, recent)
        self.assertEqual(row()["state"], "idle")
        publish_session(marker, str(uuid4()))
        self.assertNotIn("children", row())
        marker.write_text("../../etc", encoding="ascii")
        self.assertIn("children", row())  # a bad marker counts as none: the dated scan as before
        marker.unlink()
        self.assertIn("children", row())

    def test_usage_keeps_context_separate_from_totals_and_weekly_from_short_limit(self):
        _, path = self.session()
        reset = int(self.now.timestamp()) + 86400
        self.append(path, "turn_context", model="gpt-test", sandbox_policy={"type": "read-only"},
                    approval_policy="on-request")
        self.append(path, "event_msg", type="token_count", info={
            "model_context_window": 128000,
            "last_token_usage": {"total_tokens": 1234},
            "total_token_usage": {"total_tokens": 98765},
        }, rate_limits={
            "primary": {"used_percent": 72, "window_minutes": 300, "resets_at": reset - 300},
            "secondary": {"used_percent": 17, "window_minutes": 10080, "resets_at": reset},
        })
        out = self.snapshot()
        self.assertEqual(out["model"], "gpt-test")
        self.assertIn("read-only", out["permissions"])
        self.assertIn("on-request", out["permissions"])
        self.assertEqual(out["capacity"], 128000)
        self.assertEqual(out["tokens"], 1234)
        self.assertEqual(out["session_left"], 28)
        self.assertEqual(out["session_reset"], reset - 300)
        self.assertEqual(out["weekly_left"], 83)
        self.assertEqual(out["reset"], reset)

    def test_other_bucket_cannot_overwrite_weekly_and_session_expires_separately(self):
        _, path = self.session()
        for bucket, pct in (("codex", 39), ("other", 98)):
            self.append(path, "event_msg", type="token_count", rate_limits={
                "limit_id": bucket,
                "primary": {"used_percent": pct, "window_minutes": 10080},
                "secondary": {"used_percent": 80, "window_minutes": 300, "resets_at": 1},
            })
        out = self.snapshot()
        self.assertEqual(out["weekly_left"], 61)
        self.assertNotIn("session_left", out)
        self.assertNotIn("session_reset", out)

    def test_invalid_samples_and_fractional_percentages(self):
        _, path = self.session()
        for pct in (37.5, -1, 101, True, "10", None):
            self.append(path, "event_msg", type="token_count", info={"last_token_usage": []},
                        rate_limits={"primary": [], "secondary": {
                            "used_percent": pct, "window_minutes": 300}})
        out = self.snapshot()
        self.assertEqual(out["session_left"], 62.5)
        self.assertNotIn("weekly_left", out)

    def test_expired_weekly_data_omitted(self):
        _, path = self.session()
        self.append(path, "event_msg", type="token_count", rate_limits={
            "primary": {"used_percent": 15, "window_minutes": 10080, "resets_at": 1}
        })
        out = self.snapshot()
        self.assertNotIn("weekly_left", out)
        self.assertNotIn("reset", out)

    def test_no_transcript_text_or_credentials_in_children_or_activity(self):
        parent, path = self.session()
        self.append(path, "response_item", type="message", role="user",
                    content=[{"type": "input_text", "text": PROMPT}])
        _, child = self.session(parent=parent)
        self.append(child, "response_item", type="custom_tool_call", input=CREDENTIAL)
        out = self.snapshot()
        self.assertEqual(out["children"][0]["state"], "tool")
        self.assertLessEqual(set(out["children"][0]), {"name", "state", "updated", "id", "title", "started", "tools", "tool", "model", "tokens"})
        self.assertLessEqual(set(out), {"state", "updated", "model", "permissions", "permission_turn", "capacity",
                                        "tokens", "weekly_left", "reset", "children"})

    def test_newest_permission_is_found_behind_megabytes_of_one_long_turn(self):
        _, path = self.session()
        since = self.now.timestamp() - 1
        def turn(mode):
            self.append(path, "turn_context", turn_id=mode, approval_policy="never", sandbox_policy={"type": mode})
        def talk(megabytes):
            for _ in range(megabytes * 8):
                self.append(path, "response_item", type="message", content='"turn_context" ' + "x" * (128 << 10))
        def shown():
            return self.overview.snapshot(self.cwd, since=since).get("permissions")
        turn("danger-full-access")
        turn("workspace-write")
        talk(6)
        self.assertEqual(shown(), "workspace-write · never")
        talk(2)
        self.assertEqual(shown(), "workspace-write · never")
        turn("read-only")
        talk(2)
        self.assertEqual(shown(), "read-only · never")
        self.assertIsNone(self.overview.snapshot(self.cwd, since=since + 60).get("permissions"))

    def test_restart_uses_launch_mode_until_a_new_permission_record(self):
        from wingsdesk.agents import launch_settings, overview
        _, path = self.session()
        self.append(path, "turn_context", turn_id="previous", sandbox_policy={"type": "danger-full-access"},
                    approval_policy="never")
        self.assertIn("danger-full-access", self.snapshot()["permissions"])
        instance = dict(base="codex", registered_at=self.now.timestamp() + 1, identity_id="a"*32)
        cfg = {"server": {"data_dir": str(self.home)}, "agents": {"codex": {"command": "codex", "cwd": str(self.cwd)}}}
        def current():
            return overview.collect(cfg, {"codex": instance}, {"codex": {"available": True}})["agents"][0]
        launch_settings.save(self.home, "codex", "auto-review")
        self.assertEqual(launch_settings.launch_args(self.home, "codex", [], registration=instance), ["--approve-for-me"])
        launch_settings.save(self.home, "codex", "locked")
        self.now = datetime.fromtimestamp(instance["registered_at"] + 1, timezone.utc)
        self.append(path, "event_msg", type="task_complete")
        row = current()
        self.assertNotIn("permissions", row)
        self.assertNotIn("permission_turn", row)
        self.assertEqual((row["launch_permission"], row["preset"]), ("auto-review", "locked"))
        self.append(path, "turn_context", turn_id="next", sandbox_policy={"type": "workspace-write"},
                    approval_policy="on-request", approvals_reviewer="auto_review")
        self.assertEqual(current()["permissions"], "workspace-write · on-request · Automatic review")
        self.append(path, "turn_context", sandbox_policy={"type": "read-only"}, approval_policy="on-request")
        self.assertEqual(current()["permissions"], "read-only · on-request")

    def test_permission_turn_changes_without_exposing_the_turn_id(self):
        _, path = self.session()
        self.append(path, "turn_context", turn_id="private-one")
        before = self.snapshot()["permission_turn"]
        self.append(path, "turn_context", turn_id="private-two")
        after = self.snapshot()["permission_turn"]
        self.assertNotEqual(before, after)
        self.assertNotIn("private", before + after)

    def test_partial_ending_and_corrupt_line_preserve_completed_record(self):
        _, path = self.session()
        self.append(path, "event_msg", type="task_complete", last_agent_message=PROMPT)
        with path.open("a", encoding="utf-8") as f:
            f.write('garbage\n{"type":"event_msg","payload":')
        self.assertEqual(self.snapshot()["state"], "idle")


if __name__ == "__main__":
    unittest.main()
