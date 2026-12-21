"""Only synthetic Codex rollouts are used here."""
import json
import os
from datetime import datetime, timezone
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
        encoded = json.dumps(out)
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
        self.assertLessEqual(set(out["children"][0]), {"name", "state", "updated"})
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
