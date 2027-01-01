import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wingsdesk.agents import claude_overview as co

SECRET = "SECRET-PROMPT-TEXT"
SID = "e280dadf-dfec-47a3-9f36-02151d5243cc"


def assistant(stop, *, model="claude-test", ts="2026-12-17T12:00:00Z", usage=None, text=SECRET):
    return {
        "type": "assistant",
        "timestamp": ts,
        "message": {
            "model": model,
            "stop_reason": stop,
            "usage": usage or {"input_tokens": 4, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 20, "output_tokens": 9},
            "content": [{"type": "tool_use", "name": "Bash", "input": {"command": SECRET}}, {"type": "text", "text": text}],
        },
    }


def user(ts="2026-12-17T12:00:01Z"):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": SECRET}}


class Fixture:
    def __init__(self, root: Path, cwd: Path):
        self.home = root / "claude"
        self.cwd = cwd
        (self.home / "sessions").mkdir(parents=True)
        self.project = self.home / "projects" / co.project_slug(cwd.resolve())
        self.project.mkdir(parents=True)

    def registry(self, *, status="busy", pid=None, cwd=None, updated_ms=None, sid=SID, name="r.json"):
        entry = {
            "pid": os.getpid() if pid is None else pid,
            "sessionId": sid,
            "cwd": str((cwd or self.cwd).resolve()),
            "status": status,
            "statusUpdatedAt": updated_ms if updated_ms is not None else int(time.time() * 1000),
            "updatedAt": updated_ms if updated_ms is not None else int(time.time() * 1000),
            "name": SECRET,
        }
        (self.home / "sessions" / name).write_text(json.dumps(entry))

    def transcript(self, records, sid=SID):
        path = self.project / f"{sid}.jsonl"
        path.write_text("".join(json.dumps(r) + "\n" for r in records))
        return path

    def child(self, agent_id, records, meta):
        folder = self.project / SID / "subagents"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"agent-{agent_id}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records))
        (folder / f"agent-{agent_id}.meta.json").write_text(json.dumps(meta))


class ClaudeOverviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cwd = root / "room.dir"
        self.cwd.mkdir()
        self.fx = Fixture(root, self.cwd)

    def tearDown(self):
        self.tmp.cleanup()

    def snap(self, **kw):
        return co.snapshot(self.cwd, home=self.fx.home, **kw)

    def test_slug_matches_claude_code_folder_names(self):
        self.assertEqual(co.project_slug(Path("/home/user/.local/state/wingsdesk/room")), "-home-user--local-state-wingsdesk-room")

    def test_limit_notice_is_not_a_model_or_a_token_count(self):
        self.fx.registry(status="idle")
        notice = assistant("end_turn", model="<synthetic>")
        self.fx.transcript([assistant("end_turn", model="claude-fable-5-2"), notice])
        self.assertEqual(self.snap()["model"], "claude-fable-5-2")
        resumed = self.snap(since=co._timestamp(notice) + 1)
        self.assertNotIn("model", resumed)
        self.assertNotIn("tokens", resumed)

    def test_only_a_fresh_switch_clears_a_model_specific_limit(self):
        self.fx.registry(status="idle")
        notice = assistant("end_turn", model="<synthetic>")
        at = co._timestamp(notice)
        notice.update(isApiErrorMessage=True, apiErrorType="rate_limit_error",
                      apiErrorParams=dict(limit_kind="model", limit_model="Fable"),
                      quotaLimits=dict(resetsAt=at + 600))
        self.fx.transcript([notice])
        from wingsdesk.agents.claude_telemetry_hook import statusline_fields
        fields = statusline_fields({"model": {"id": "claude-opus-5-6[1m]"}})
        data = dict(updated=at + 10, failed_at=at, failure="limited",
                    model_updated=at + 5, **fields)
        self._telemetry(data)
        out = self.snap(now=at + 10, since=at + 2)
        self.assertEqual((out["state"], out["model"], out["limit_model"]), ("idle", "claude-opus-5-6[1m]", "fable"))
        self.assertEqual(self.snap(now=at + 10, since=at + 6)["state"], "limited")
        self._telemetry(dict(data, weekly_left=0, weekly_updated=at + 8))
        self.assertNotIn("limit_model", self.snap(now=at + 10))
        self.assertEqual(self.snap(now=at + 10)["state"], "limited")

    def test_failed_turn_overrides_idle(self):
        from unittest.mock import patch
        self.fx.registry(status="idle")
        with patch.object(co, "telemetry_dir", return_value=self.fx.home):
            now = int(time.time())
            data = dict(updated=now, failure="limited", failed_at=now, weekly_left=0,
                        weekly_updated=now, reset=now + 10)
            (self.fx.home / (SID + ".json")).write_text(json.dumps(data))
            self.assertEqual(self.snap(now=now)["state"], "limited")
            self.assertEqual(self.snap(now=now+11)["state"], "idle")

    def test_no_session_returns_empty(self):
        self.assertEqual(self.snap(), {})

    def test_other_cwd_is_ignored(self):
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        self.fx.registry(cwd=other)
        self.assertEqual(self.snap(), {})

    def test_dead_process_is_ignored(self):
        self.fx.registry(pid=2**22 + 12345)
        self.assertEqual(self.snap(), {})

    def test_restarted_session_ignores_old_permissions(self):
        self.fx.registry(status="idle")
        self.fx.transcript([{"type": "permission-mode", "permissionMode": "plan", "timestamp": "2026-01-01T00:00:00Z"}])
        self.assertNotIn("permissions", self.snap(since=1767225601))
        self.assertEqual(self.snap(since=1767225599)["permissions"], "plan")

    def test_real_entries_without_a_time(self):
        """Claude Code writes no time into its permission entries, only into the messages around them."""
        old = [{"type": "user", "timestamp": "2026-01-01T00:00:00Z", "permissionMode": "plan"},
               {"type": "permission-mode", "permissionMode": "plan"}]
        self.fx.registry(status="idle")
        self.fx.transcript(old)
        self.assertNotIn("permissions", self.snap(since=1767225601))
        self.fx.transcript(old + [{"type": "user", "timestamp": "2026-01-01T00:01:00Z", "permissionMode": "auto"}])
        self.assertEqual(self.snap(since=1767225601)["permissions"], "auto")
        self.fx.transcript(old + [{"type": "system", "timestamp": "2026-01-01T00:01:00Z"},
                                  {"type": "permission-mode", "permissionMode": "acceptEdits"}])
        self.assertEqual(self.snap(since=1767225601)["permissions"], "acceptEdits")

    def test_idle_session_reports_model_tokens_permissions(self):
        self.fx.registry(status="idle", updated_ms=1797508884288)
        self.fx.transcript([
            {"type": "permission-mode", "permissionMode": "auto", "sessionId": SID},
            assistant("end_turn"),
            {"type": "system", "subtype": "turn_duration"},
        ])
        out = self.snap()
        self.assertEqual(out["state"], "idle")
        self.assertEqual(out["updated"], 1797508884)
        self.assertEqual(out["model"], "claude-test")
        self.assertEqual(out["tokens"], 1024)
        self.assertEqual(out["permissions"], "auto")
        self.assertNotIn("children", out)

    def test_busy_with_pending_tool_call_is_tool(self):
        self.fx.registry(status="busy")
        self.fx.transcript([user(), assistant("tool_use", ts="2026-12-17T12:00:02Z")])
        out = self.snap(now=co._timestamp({"timestamp": "2026-12-17T12:00:03Z"}))
        self.assertEqual(out["state"], "tool")
        self.assertEqual(out["tool"], "Bash")
        self.assertEqual(out["updated"], int(co._timestamp({"timestamp": "2026-12-17T12:00:02Z"})))

    def test_busy_after_tool_result_is_working(self):
        self.fx.registry(status="busy")
        self.fx.transcript([assistant("tool_use"), user()])
        self.assertEqual(self.snap()["state"], "working")

    def test_stale_busy_is_unknown(self):
        old = int((time.time() - co.STALE_SECONDS - 60) * 1000)
        self.fx.registry(status="busy", updated_ms=old)
        self.fx.transcript([user()])
        self.assertEqual(self.snap()["state"], "unknown")

    def test_unrecognised_status_is_unknown(self):
        self.fx.registry(status="weird")
        self.assertEqual(self.snap()["state"], "unknown")

    def test_newest_live_entry_wins(self):
        self.fx.registry(status="idle", updated_ms=1000, sid="aaaa", name="a.json")
        self.fx.registry(status="busy", updated_ms=int(time.time() * 1000), name="b.json")
        self.fx.transcript([user()])
        self.assertEqual(self.snap()["state"], "working")

    def test_bad_session_id_is_rejected(self):
        self.fx.registry(sid="../../etc/passwd")
        self.assertEqual(self.snap(), {})

    def test_children_use_role_and_short_id_and_their_own_title(self):
        self.fx.registry(status="busy")
        self.fx.transcript([user()])
        self.fx.child("a41dc71d3e2fb6ca4", [assistant("end_turn")], {"agentType": "general-purpose", "description": SECRET})
        self.fx.child("b222222222222", [assistant("tool_use")], {"agentType": "bad role; rm -rf", "description": SECRET})
        self.fx.child("c333333333333", [user()], {})
        kids = {c["name"]: c for c in self.snap()["children"]}
        self.assertEqual(kids["general-purpose a41dc71"]["state"], "idle")
        self.assertEqual(kids["agent b222222"]["state"], "tool")
        self.assertEqual(kids["agent c333333"]["state"], "working")
        self.assertEqual(kids["general-purpose a41dc71"]["title"], SECRET)
        self.assertNotIn("title", kids["agent c333333"])
        for c in kids.values():
            self.assertIsInstance(c["updated"], int)

    def test_child_that_handed_back_is_idle(self):
        self.fx.registry(status="busy")
        done = assistant("tool_use")
        done["message"]["content"] = [{"type": "tool_use", "name": "SubagentHandback", "input": {"message": "**Done.** All pass.\nMore: " + SECRET}}]
        self.fx.child("d444444444444", [assistant("tool_use"), user(), done, user()], {"agentType": "Explore"})
        out = self.snap()
        kid = out["children"][0]
        self.assertEqual((kid["state"], kid["said"], kid["reported"]), ("idle", "Done. All pass.", True))
        self.assertNotIn(SECRET, json.dumps(out))

    def test_fresh_child_without_turns_is_working(self):
        self.fx.registry(status="busy")
        self.fx.child("e555555555555", [{"type": "queue-operation"}], {"agentType": "Explore"})
        self.assertEqual(self.snap()["children"][0]["state"], "working")

    def kid(self, records, silent=0, began=None):
        """The one worker of a session: how long it has written nothing, and how long ago its program was started."""
        self.fx.registry(status="busy")
        entry = self.fx.home / "sessions" / "r.json"
        if began is not None:
            entry.write_text(json.dumps({**json.loads(entry.read_text()), "startedAt": int((time.time() - began) * 1000)}))
        self.fx.child("a111111111111", records, {"agentType": "Explore"})
        log = self.fx.project / SID / "subagents" / "agent-a111111111111.jsonl"
        os.utime(log, (time.time() - silent,) * 2)
        return self.snap()["children"][0]

    def test_a_worker_that_was_ended_does_not_work(self):
        said = user()
        for content in ("[Request interrupted by user]", [{"type": "text", "text": "[Request interrupted by user for tool use]"}]):
            said["message"]["content"] = content
            self.assertEqual(self.kid([assistant("tool_use"), said])["state"], "stopped")
        self.assertEqual(self.kid([user(), assistant("stop_sequence")])["state"], "stopped")  # its usage limit
        said["message"]["content"] = "Why does it say [Request interrupted by user]?"
        self.assertEqual(self.kid([said])["state"], "working")

    def test_a_worker_from_before_the_program_was_started_does_not_work(self):
        for records in ([user()], [assistant("tool_use")], [{"type": "queue-operation"}]):
            kid = self.kid(records, silent=120, began=60)
            self.assertEqual(kid["state"], "stopped")
            self.assertNotIn("tool", kid)
            self.assertNotEqual(self.kid(records, silent=60, began=120)["state"], "stopped")
        self.assertEqual(self.kid([assistant("end_turn")], silent=120, began=60)["state"], "idle")

    def test_a_silent_worker_is_not_called_working(self):
        self.assertEqual(self.kid([user()], silent=co.STALE_SECONDS + 60)["state"], "unknown")
        self.assertEqual(self.kid([user()], silent=co.STALE_SECONDS - 60)["state"], "working")
        self.assertEqual(self.kid([assistant("tool_use")], silent=co.STALE_SECONDS + 60)["state"], "tool")  # a long command

    def test_a_hand_back_before_a_long_note_counts(self):
        done = assistant("tool_use")
        done["message"]["content"] = [{"type": "tool_use", "name": "SubagentHandback", "input": {"message": "Done."}}]
        note = {"type": "attachment", "attachment": {"type": "prompt_snapshot", "text": "x" * (co.TAIL_BYTES // 4)}}
        self.assertEqual(self.kid([done, user(), note])["state"], "idle")

    def test_finished_children_are_capped(self):
        self.fx.registry(status="busy")
        for i in range(co.MAX_CHILDREN + 5):
            self.fx.child(f"a{i:012d}", [assistant("end_turn")], {"agentType": "Explore"})
        self.assertEqual(len(self.snap()["children"]), co.MAX_CHILDREN)

    def test_every_unfinished_child_is_listed_past_the_cap(self):
        # 20 busy, 24 waiting on their own background work, 30 finished: all 44 unfinished are listed.
        self.fx.registry(status="busy")
        wait = assistant("tool_use")
        wait["message"]["content"] = [{"type": "tool_use", "name": "Yield", "input": {}}]
        done = assistant("tool_use")
        done["message"]["content"] = [{"type": "tool_use", "name": "SubagentHandback", "input": {"message": SECRET}}]
        for i in range(30):
            self.fx.child(f"f{i:012d}", [user(), done, user()], {"agentType": "Explore"})
        for i in range(24):
            self.fx.child(f"w{i:012d}", [user(), wait], {"agentType": "Explore"})
        for i in range(20):
            self.fx.child(f"b{i:012d}", [user(), assistant("tool_use")], {"agentType": "Explore"})
        kids = self.snap()["children"]
        states = [c["state"] for c in kids]
        self.assertEqual(states.count("tool"), 20)
        self.assertEqual(states.count("waiting"), 24)
        self.assertLessEqual(len(kids), 44 + co.MAX_CHILDREN)
        self.assertEqual(len({k["id"] for k in kids}), len(kids))

    def test_scan_is_bounded(self):
        self.fx.registry(status="busy")
        for i in range(co.MAX_SCAN + 10):
            self.fx.child(f"a{i:012d}", [user()], {"agentType": "Explore"})
        self.assertEqual(len(self.snap()["children"]), co.MAX_SCAN)

    def test_no_text_or_arguments_leak(self):
        self.fx.registry(status="busy")
        self.fx.transcript([
            {"type": "last-prompt", "lastPrompt": SECRET},
            {"type": "permission-mode", "permissionMode": "auto"},
            user(),
            assistant("tool_use"),
        ])
        # Of a worker the owner sees what it says; never its task, its commands or their results.
        self.fx.child("a41dc71d3e2fb6ca4", [user(), assistant("tool_use", text="Checking.")], {"agentType": "general-purpose", "description": "Check"})
        self.assertNotIn(SECRET, json.dumps(self.snap()))

    def test_tail_read_is_bounded_and_drops_cut_line(self):
        self.fx.registry(status="idle")
        filler = [{"type": "user", "message": {"content": "x" * 1000}} for _ in range(400)]
        self.fx.transcript(filler + [assistant("end_turn", model="claude-tail")])
        records = co._tail_records(self.fx.project / f"{SID}.jsonl", 8 * 1024)
        self.assertLess(len(records), 10)
        self.assertEqual(records[-1]["message"]["model"], "claude-tail")
        self.assertEqual(self.snap()["model"], "claude-tail")

    def test_corrupt_files_are_tolerated(self):
        (self.fx.home / "sessions" / "junk.json").write_text("{not json")
        self.fx.registry(status="idle")
        path = self.fx.project / f"{SID}.jsonl"
        path.write_text("garbage\n" + json.dumps(assistant("end_turn")) + "\n{\"cut")
        out = self.snap()
        self.assertEqual(out["state"], "idle")
        self.assertEqual(out["model"], "claude-test")

    def _telemetry(self, payload):
        folder = Path(self.tmp.name) / "telemetry"
        folder.mkdir(exist_ok=True)
        (folder / f"{SID}.json").write_text(json.dumps(payload))
        os.environ["WINGSDESK_CLAUDE_TELEMETRY_DIR"] = str(folder)
        self.addCleanup(os.environ.pop, "WINGSDESK_CLAUDE_TELEMETRY_DIR", None)

    def test_opt_in_telemetry_adds_usage_and_permission_wait(self):
        self.fx.registry(status="busy")
        from datetime import datetime, timezone
        recent = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.fx.transcript([assistant("tool_use", ts=recent)])
        now = int(time.time())
        self._telemetry({"updated": now, "context_updated": now, "weekly_updated": now, "capacity": 200000, "weekly_left": 62.5, "reset": now + 86400, "waiting": "permission", "waiting_since": 1797508000})
        out = self.snap()
        self.assertEqual((out["capacity"], out["weekly_left"], out["reset"]), (200000, 62.5, now + 86400))
        self.assertEqual(out["waiting"], "permission")

    def test_permission_wait_ignored_when_idle_and_stale_telemetry_ignored(self):
        self.fx.registry(status="idle")
        self._telemetry({"updated": int(time.time()), "waiting": "permission", "waiting_since": 1, "weekly_left": 500})
        out = self.snap()
        self.assertNotIn("waiting", out)
        self.assertNotIn("weekly_left", out)
        self._telemetry({"updated": int(time.time()) - co.TELEMETRY_MAX_AGE - 10, "capacity": 200000})
        self.assertNotIn("capacity", self.snap())

    def test_hook_activity_does_not_refresh_old_usage(self):
        self.fx.registry(status="busy")
        now = int(time.time())
        old = now - co.TELEMETRY_MAX_AGE - 10
        self._telemetry({"updated": now, "context_updated": old, "weekly_updated": old, "weekly_left": 40, "capacity": 1000000})
        out = self.snap()
        self.assertNotIn("weekly_left", out)
        self.assertNotIn("capacity", out)
        self._telemetry({"updated": now, "weekly_left": 40})  # older file without usage_updated
        self.assertNotIn("weekly_left", self.snap())

    def test_weekly_dropped_after_reset(self):
        self.fx.registry(status="busy")
        now = int(time.time())
        self._telemetry({"updated": now, "context_updated": now, "weekly_updated": now, "weekly_left": 40, "reset": now - 60,
                         "session_updated": now, "session_left": 70, "session_reset": now - 1, "context_left": 30})
        out = self.snap()
        self.assertNotIn("weekly_left", out)
        self.assertNotIn("reset", out)
        self.assertNotIn("session_left", out)
        self.assertEqual(out["context_left"], 30)

    def test_context_refresh_does_not_revive_stale_weekly(self):
        self.fx.registry(status="busy")
        now = int(time.time())
        old = now - co.TELEMETRY_MAX_AGE - 10
        self._telemetry({"updated": now, "context_updated": now, "context_left": 55,
                         "weekly_updated": old, "weekly_left": 40, "reset": now + 3600,
                         "session_updated": now, "session_left": 80, "session_reset": now + 600})
        out = self.snap()
        self.assertEqual(out["context_left"], 55)
        self.assertNotIn("weekly_left", out)
        self.assertEqual((out["session_left"], out["session_reset"]), (80, now + 600))

    def test_live_room_snapshot_has_only_schema_keys(self):
        room = os.environ.get("WINGSDESK_LIVE_ROOM")
        if not room or not Path(room).exists():
            self.skipTest("set WINGSDESK_LIVE_ROOM to check a live room")
        real = Path(room)
        out = co.snapshot(real)
        allowed = {"tool", "state", "updated", "model", "permissions", "tokens", "children", "capacity", "context_left", "weekly_left", "reset", "session_left", "session_reset", "waiting", "waiting_since"}
        self.assertTrue(set(out) <= allowed, out.keys())


if __name__ == "__main__":
    unittest.main()
