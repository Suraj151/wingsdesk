"""Background workers of each agent program: names, models, what they do now, missing fields and odd data.

The records have the shape the programs write (Claude Code 2.1.356, Codex 0.179); the texts are made up."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wingsdesk.agents import claude_overview, codex_overview, overview, workers  # noqa: E402

SID = "e280dadf-dfec-47a3-9f36-02151d5243cc"
HIDDEN = "SECRET-COMMAND"


def at(second):
    return f"2026-12-24T06:{second // 60:02}:{second % 60:02}.000Z"


def epoch(second):
    return int(datetime(2026, 12, 24, 6, second // 60, second % 60, tzinfo=timezone.utc).timestamp())


def said(text, second=5, **message):
    return {"type": "assistant", "timestamp": at(second), "message": {
        "model": "claude-opus-5-6", "stop_reason": "end_turn", "content": [{"type": "text", "text": text}],
        "usage": {"input_tokens": 2, "cache_read_input_tokens": 44708, "cache_creation_input_tokens": 290, "output_tokens": 9}, **message}}


def call(tool, second=6, **given):
    return said("", second, stop_reason="tool_use", content=[{"type": "tool_use", "id": "t", "name": tool, "input": given}])


def asked(text, second=1):
    return {"type": "user", "timestamp": at(second), "message": {"role": "user", "content": text}}


def result(second=7):
    return {"type": "user", "timestamp": at(second), "message": {"role": "user", "content": [{"type": "tool_result", "content": HIDDEN}]}}


class Texts(unittest.TestCase):
    def test_line(self):
        for given, wanted in ((None, ""), (7, ""), ("", ""), ("\n---\n\n## Result\nmore", "Result"), ("- **Done** with `x`", "Done with x"),
                              ("a\tb   c", "a b c"), ("日本語 🍲", "日本語 🍲"), ("\u202egnp.exe", "gnp.exe"), ("a\x1b[31mb", "a[31mb"),
                              ("***\n!!!", ""), ("x" * 120, "x" * 120), ("x" * 121, "x" * 119 + "…")):
            self.assertEqual(workers.line(given), wanted, repr(given))

    def test_half_a_character_pair_can_be_sent(self):
        for value in (workers.line("a\ud83d b"), workers.text("a\ud83d b")[0]):
            json.dumps(value, ensure_ascii=False).encode("utf-8")

    def test_text_is_shortened_and_says_so(self):
        self.assertEqual(workers.text("a\r\n\x00b "), ("a\nb", False))
        long, cut = workers.text("x" * (workers.LONG + 1))
        self.assertEqual((len(long), cut), (workers.LONG, True))
        self.assertEqual(workers.text({"no": "text"}), ("", False))

    def test_ids(self):
        self.assertTrue(workers.valid_id("a49fe55"))
        for bad in ("", "../x", "a/b", "a b", None, "x" * 81, "a\n"):
            self.assertFalse(workers.valid_id(bad), bad)

    def test_activity_uses_the_words_of_the_channel(self):
        rows = [dict(state="tool", tool="Bash"), dict(state="tool", tool="exec_command"), dict(state="tool", tool="Edit"),
                dict(state="tool", tool="Unheard"), dict(state="working"), dict(state="waiting"), dict(state="idle")]
        workers.finish({"children": rows})
        self.assertEqual([r.get("activity") for r in rows], ["tool:command", "tool:command", "tool:edit", "tool:other", "thinking", None, None])
        self.assertEqual(workers.finish({}), {})


class Claude(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home, self.cwd = Path(tmp.name) / "claude", Path(tmp.name) / "room"
        self.cwd.mkdir()
        (self.home / "sessions").mkdir(parents=True)
        self.folder = self.home / "projects" / claude_overview.project_slug(self.cwd.resolve()) / SID / "subagents"
        self.folder.mkdir(parents=True)
        (self.home / "sessions" / "r.json").write_text(json.dumps(
            {"pid": os.getpid(), "sessionId": SID, "cwd": str(self.cwd.resolve()), "status": "busy", "updatedAt": 1}))

    def add(self, name, records, **meta):
        log = self.folder / f"agent-{name}.jsonl"
        log.write_text("".join(json.dumps(r) + "\n" for r in records))
        if meta:
            log.with_suffix(".meta.json").write_text(json.dumps(meta))
        return log

    def kids(self):
        return {k.get("id"): k for k in claude_overview.snapshot(self.cwd, home=self.home).get("children", [])}

    def look(self, name):
        return claude_overview.worker(self.cwd, name, home=self.home)

    def test_a_running_worker(self):
        log = self.add("a49fe55aa", [asked("Check it. " + HIDDEN), call("Read", file_path=HIDDEN), result(),
                                     call("Bash", 9, command=HIDDEN, description="Run the layout tests")],
                       agentType="general-purpose", description="CR: review and land patches", model="opus")
        kid = self.kids()["a49fe55aa"]
        self.assertEqual(kid, dict(name="general-purpose a49fe55", kind="general-purpose", id="a49fe55aa", state="tool", tool="Bash",
                                   doing="Run the layout tests", title="CR: review and land patches", model="claude-opus-5-6",
                                   tokens=45000, tools=2, started=epoch(1), updated=int(log.stat().st_mtime)))

    def test_a_call_without_words_never_shows_the_command(self):
        self.add("a1", [asked("x"), call("Bash", command=HIDDEN)], agentType="Explore")
        self.add("a2", [asked("x"), call("Bash", command=HIDDEN, description={"odd": HIDDEN})], agentType="Explore")
        for kid in self.kids().values():
            self.assertEqual(kid["state"], "tool")
            self.assertNotIn("doing", kid)
            self.assertNotIn(HIDDEN, json.dumps(kid))

    def test_model_before_the_first_answer_and_after_an_error_notice(self):
        self.add("a1", [asked("x")], agentType="Explore", model="haiku")
        self.add("a2", [asked("x"), said("fine"), said("API Error", 8, model="<synthetic>")], agentType="Explore", model="opus")
        self.add("a3", [asked("x")], agentType="Explore", model={"odd": 1})
        kids = self.kids()
        self.assertEqual((kids["a1"]["model"], kids["a2"]["model"], kids["a2"]["tokens"]), ("haiku", "claude-opus-5-6", 45000))
        self.assertNotIn("model", kids["a3"])
        self.assertNotIn("tokens", kids["a1"])

    def test_missing_and_damaged_data(self):
        self.add("a1", [])
        self.add("a2", [asked("x")]).with_suffix(".meta.json").write_text("{cut")
        self.add("a3", [{"type": "assistant", "message": "odd"}, {"type": "user", "message": None}, {"type": "assistant", "message": {"content": 5}}],
                 description=["odd"], agentType=9)
        (self.folder / "agent-a4.jsonl").write_bytes(b"\xff\xfe\n[]\n7\nnull\n")
        kids = self.kids()
        self.assertEqual(set(kids), {"a1", "a2", "a3", "a4"})
        for kid in kids.values():
            self.assertNotIn("title", kid)
            self.assertEqual(kid["kind"], "agent")
        self.assertNotIn("started", kids["a1"])
        for name in kids:
            self.assertEqual(self.look(name)["said"], "")

    def test_long_and_odd_names(self):
        self.add("a1", [asked("x")], description="  Compare\n" + "x" * 500)
        self.add("a2", [asked("x")], description="y" * 500)
        self.add("a3", [asked("x")], description="<b>日本語</b>\u202e \ud83d")
        kids = self.kids()
        self.assertEqual(kids["a1"]["title"], "Compare")
        self.assertEqual(len(kids["a2"]["title"]), 120)
        self.assertEqual(kids["a3"]["title"], "<b>日本語</b> ?")

    def test_finished_worker_and_its_report(self):
        report = "# Result\nAll 6 tests pass.\n" + "x" * workers.LONG
        self.add("a1", [asked("Task\nin two lines"), said("On it."), call("SubagentHandback", 8, message=report), result(9)], agentType="Explore")
        kid = self.kids()["a1"]
        self.assertEqual((kid["state"], kid["said"], kid["reported"]), ("idle", "Result", True))
        data = self.look("a1")
        self.assertEqual((data["task"], data["task_cut"], data["reported"], data["said_cut"]), ("Task\nin two lines", False, True, True))
        self.assertTrue(data["said"].startswith("# Result\nAll 6"))
        # Woken up again: its newest words count, not the old report.
        self.add("a1", [asked("Task"), call("SubagentHandback", 8, message=report), result(9), said("Again.", 10), call("Bash", 11)], agentType="Explore")
        self.assertEqual((self.look("a1")["said"], self.look("a1")["reported"]), ("Again.", False))

    def test_a_fork_shows_its_own_task_and_no_borrowed_tool_uses(self):
        old = [asked("The conversation before"), call("Bash", 2, command=HIDDEN), result(3)]
        own = {"type": "user", "timestamp": at(4), "message": {"content": [
            {"type": "tool_result", "content": "x"}, {"type": "text", "text": "<fork-boilerplate>\nrules\n</fork-boilerplate>\n\nYour directive: test it"}]}}
        self.add("a1", old + [own, said("ok")], isFork=True, description="Fork")
        self.add("a2", old + [said("ok")], isFork=True, description="Fork")
        self.assertNotIn("tools", self.kids()["a1"])
        self.assertEqual(self.look("a1")["task"], "Your directive: test it")
        self.assertEqual(self.look("a2")["task"], "")  # never the task of the conversation it came from

    def test_tool_uses_are_counted_once_and_then_only_what_is_new(self):
        log = self.add("a1", [asked('a line that quotes "type":"assistant" and tool_use')] + [call("Bash", i) for i in range(5)])
        self.assertEqual(self.kids()["a1"]["tools"], 5)
        with log.open("a") as stream:
            stream.write(json.dumps(call("Bash", 9)) + "\n" + json.dumps(call("Read", 10))[:-9])  # the last line is being written
        self.assertEqual(self.kids()["a1"]["tools"], 6)
        with log.open("a") as stream:
            stream.write(json.dumps(call("Read", 10))[-9:] + "\n")
        with patch.object(claude_overview._tools, "count", wraps=claude_overview._tools.count) as count:
            self.assertEqual(self.kids()["a1"]["tools"], 7)
            self.assertEqual(count.call_count, 1)
            self.kids()
            self.assertEqual(count.call_count, 1)

    def test_a_large_file_is_counted_over_several_looks(self):
        self.add("a1", [asked("x")] + [call("Bash", i, command="y" * 1000) for i in range(50)])
        seen = []
        with patch.object(workers, "COUNT_BYTES", 15_000):
            for _ in range(8):
                seen.append(self.kids()["a1"].get("tools"))
        self.assertIsNone(seen[0])
        self.assertEqual(seen[-1], 50)
        self.assertEqual(set(seen), {None, 50})  # never a number that is still too low

    def test_many_workers(self):
        for i in range(120):
            self.add(f"b{i:04}", [asked("x"), call("Bash", description=f"Step {i}")], description=f"Worker {i}", agentType="Explore")
        kids = self.kids()
        self.assertEqual({k["title"] for k in kids.values()}, {f"Worker {i}" for i in range(120)})
        self.assertTrue(all(k["doing"] == "Step " + k["title"].split()[1] for k in kids.values()))

    def test_only_a_worker_of_this_session_can_be_opened(self):
        self.add("a1", [asked("x")])
        (self.folder.parent.parent / "agent-out.jsonl").write_text(json.dumps(asked(HIDDEN)) + "\n")
        for bad in ("a2", "", "../../agent-out", "..", None, "a1.jsonl", "*"):
            self.assertIsNone(self.look(bad), bad)


class Codex(unittest.TestCase):
    PARENT = "01a292ee-675d-7de0-8702-f09772257ceb"
    CHILD = "01a29eee-9dd4-7d43-8026-dddc5205429d"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home, self.cwd = Path(tmp.name) / "codex", Path(tmp.name).resolve() / "room"
        self.cwd.mkdir()
        self.now = datetime.now().astimezone()
        self.folder = home / "sessions" / self.now.strftime("%Y/%m/%d")
        self.folder.mkdir(parents=True)
        env = patch.dict(os.environ, {"CODEX_HOME": str(home)})
        env.start()
        self.addCleanup(env.stop)
        for table in (codex_overview._found, codex_overview._missed):
            table.clear()
        self.add(self.PARENT, [("event_msg", dict(type="task_started"))], source="cli")

    def add(self, sid, rows, **meta):
        meta = {"id": sid, "cwd": str(self.cwd), "timestamp": self.now.isoformat(), **meta}
        lines = [("session_meta", meta), *rows]
        path = self.folder / f"rollout-{self.now:%Y-%m-%dT%H-%M-%S}-{sid}.jsonl"
        path.write_text("".join(json.dumps(dict(timestamp=self.now.isoformat(), ordinal=i, type=kind, payload=p)) + "\n"
                                for i, (kind, p) in enumerate(lines)))
        return path

    def child(self, rows, **meta):
        return self.add(self.CHILD, rows, **{"parent_thread_id": self.PARENT, "agent_path": "/root/seenfiles", "source": {"subagent": {}}, **meta})

    def kid(self):
        kids = codex_overview.snapshot(self.cwd)["children"]
        self.assertEqual(len(kids), 1)
        return kids[0]

    SAID = ("response_item", dict(type="message", role="assistant", content=[dict(type="output_text", text="Checking the list.")]))
    CALL = ("response_item", dict(type="custom_tool_call", name="exec", input=HIDDEN))
    TASK = ("response_item", dict(type="agent_message", author="/root", recipient="/root/seenfiles", content=[
        dict(type="input_text", text="Message Type: NEW_TASK"), dict(type="encrypted_content", encrypted_content="gAAAA")]))

    def test_a_running_worker(self):
        self.child([("turn_context", dict(model="gpt-6.3-astra")), self.TASK, self.SAID, self.CALL])
        kid = self.kid()
        self.assertEqual({k: kid[k] for k in ("name", "title", "id", "state", "tool", "model", "said", "reported", "tools", "started")},
                         dict(name="/root/seenfiles", title="seenfiles", id=self.CHILD, state="tool", tool="tools", model="gpt-6.3-astra",
                              said="Checking the list.", reported=False, tools=1, started=int(self.now.timestamp())))
        self.assertNotIn(HIDDEN, json.dumps(kid))

    def test_report_and_encrypted_task(self):
        self.child([self.TASK, self.SAID, ("event_msg", dict(type="task_complete", last_agent_message="**Both** pass.\nDetails"))])
        self.assertEqual((self.kid()["state"], self.kid()["said"], self.kid()["reported"]), ("idle", "Both pass.", True))
        self.assertEqual(codex_overview.worker(self.cwd, self.CHILD), dict(
            task="", task_hidden=True, said="**Both** pass.\nDetails", said_cut=False, reported=True))

    def test_the_copied_beginning_is_not_the_workers_own(self):
        borrowed = [self.SAID, self.CALL, self.CALL]
        self.child([*borrowed, self.TASK], subagent_history_start_ordinal=4)
        kid = self.kid()
        self.assertNotIn("said", kid)
        self.assertNotIn("tools", kid)
        self.assertEqual(codex_overview.worker(self.cwd, self.CHILD)["said"], "")

    def test_missing_fields(self):
        self.child([("event_msg", dict(type="task_complete", last_agent_message=None)), ("response_item", dict(type="message", role="assistant", content=None))],
                   agent_path=None, timestamp="odd")
        kid = self.kid()
        self.assertEqual((kid["name"], kid["state"]), ("Worker", "idle"))
        for field in ("title", "model", "started", "said", "tokens"):
            self.assertNotIn(field, kid)

    def test_only_a_worker_of_this_folder_can_be_opened(self):
        self.child([self.SAID], cwd=str(self.cwd.parent))
        for bad in (self.CHILD, self.PARENT, "", None, "../../../x", "*" * 10):
            self.assertIsNone(codex_overview.worker(self.cwd, bad), bad)


class Programs(unittest.TestCase):
    """Which programs have a reader, and what the page is told about the others."""
    def collect(self, command, status=None, **snapshot):
        cfg = {"agents": {"a": {"command": command, "cwd": "."}}, "server": {"data_dir": tempfile.gettempdir()}}
        with patch("wingsdesk.approvals.requests.screen", return_value=""), \
                patch.object(claude_overview, "snapshot", return_value=snapshot), patch.object(codex_overview, "snapshot", return_value=snapshot):
            return overview.collect(cfg, {"a": {"base": "a"}}, {"a": status or {"available": True}})["agents"][0]

    def test_programs_without_a_reader_say_so(self):
        for command in ("gemini", "qwen", "kilo", "agy", "kimi", "copilot", "codebuddy", "something-new"):
            row = self.collect(command)
            self.assertIs(row["workers_unread"], True, command)
            self.assertNotIn("children", row)

    def test_claude_and_codex_get_the_same_words(self):
        for command in ("claude", "codex"):
            row = self.collect(command, state="working", children=[dict(name="x", state="tool", tool="Bash")])
            self.assertEqual(row["children"][0]["activity"], "tool:command")
            self.assertNotIn("workers_unread", row)

    def test_opening_a_worker_follows_the_rules_of_the_list(self):
        cfg = {"agents": {"a": {"command": "claude"}, "b": {"command": "claude"}, "g": {"command": "gemini"}}}
        on = {"available": True}
        with patch.object(claude_overview, "worker", return_value={"task": "t"}) as read:
            def look(status, name="a"):
                return overview.worker(cfg, {n: {"base": n} for n in "abg"}, status, name, "a1")
            self.assertEqual(look({"a": on}), {"task": "t"})
            self.assertIsNone(look({}))                    # not running
            self.assertIsNone(look({"a": on, "b": on}))    # two in one folder: whose worker is it?
            self.assertIsNone(look({"g": on}, "g"))
            self.assertIsNone(look({"a": on}, "nobody"))
            read.side_effect = OSError
            self.assertIsNone(look({"a": on}))


class Route(unittest.TestCase):
    def test_refused_without_the_key_of_the_page(self):
        import asyncio
        from types import SimpleNamespace
        from wingsdesk.server.routes import overview as route
        request = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
        with patch.object(overview, "worker") as read:
            self.assertEqual(asyncio.run(route.overview_worker(request, "a", "a1")).status_code, 403)
            read.assert_not_called()
            state = SimpleNamespace(config={}, registry=SimpleNamespace(get_all=dict), agents=SimpleNamespace(get_status=dict))
            with patch.object(route, "_overview_local", return_value=True), patch.object(route, "state", state):
                read.return_value = None
                self.assertEqual(asyncio.run(route.overview_worker(request, "a", "a1")).status_code, 404)
                read.return_value = {"task": "t"}
                answer = asyncio.run(route.overview_worker(request, "a", "a1"))
                self.assertEqual((answer.status_code, json.loads(answer.body), answer.headers["cache-control"]), (200, {"task": "t"}, "no-store"))


if __name__ == "__main__":
    unittest.main()
