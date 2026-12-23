"""Only temporary CLI histories, no live sessions or real prompts."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from wingsdesk.desktop import agents
from wingsdesk.desktop import sessions
from wingsdesk.agents.claude_overview import project_slug


class Sessions(unittest.TestCase):
    def test_old_launch_explains_agent_only_restart(self):
        for provider in ("codex", "claude"):
            row = {"base": provider, "token": "a" * 32}
            with patch.object(agents, "live_instances", return_value={provider: row}), \
                    patch.object(sessions, "pick") as picker, \
                    self.assertRaises(sessions.RestartAgentRequired) as error:
                sessions.request_switch(self.root, provider, provider, row["token"], None)
            self.assertIn("Start " + provider.capitalize(), str(error.exception))
            self.assertIn("@" + provider, str(error.exception))
            picker.assert_not_called()

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, CODEX_HOME=str(self.root), CLAUDE_CONFIG_DIR=str(self.root)))
        self.folder = self.root / "my room"
        self.folder.mkdir()
        self.sid = str(uuid4())
        self.token = "a" * 32
        self.control = agents.StopControl(self.root, lambda: self.token)
        self.addCleanup(self.control.close)

    def codex(self, sid, **kw):
        f = self.root / "sessions/2026/12/18" / ("rollout-12-" + sid + ".jsonl")
        f.parent.mkdir(parents=True, exist_ok=True)
        meta = dict(id=sid, source="cli", cwd=str(self.folder))
        meta.update(kw)
        f.write_text(json.dumps(dict(type="session_meta",payload=meta))+"\n")
        return f

    def claude(self, sid, **kw):
        f = self.root / "projects" / project_slug(self.folder) / (sid + ".jsonl")
        f.parent.mkdir(parents=True, exist_ok=True)
        row = dict(type="user", sessionId=sid, cwd=str(self.folder),message=dict(content="Local title"))
        row.update(kw)
        f.write_text(json.dumps(row)+"\n")
        return f

    def test_scope_and_arguments(self):
        for provider in sessions.PROVIDERS:
            create = getattr(self, provider)
            create(self.sid)
            create(str(uuid4()), cwd=str(self.root))
            create(str(uuid4()), **({"source":"exec"} if provider=="codex" else {"isSidechain":True}))
            self.assertEqual([x["id"] for x in sessions.history(provider,self.folder)], [self.sid])
            self.assertEqual(sessions.resume_args(provider,self.folder,self.sid),
                             ["resume" if provider=="codex" else "--resume",self.sid])
            for bad in ("--help",str(uuid4()),"../other"):
                with self.assertRaises(ValueError):
                    sessions.resume_args(provider,self.folder,bad)

    def test_index_and_lock(self):
        f = self.codex(self.sid)
        db = sqlite3.connect(self.root / "state_5.sqlite")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE threads(rollout_path,id,title,cwd,source,archived,updated_at)")
        db.execute("INSERT INTO threads VALUES(?,?,?,?,'cli',0,1)",(str(f),self.sid,"Hello",str(self.folder)))
        db.commit()
        self.assertEqual(sessions.history("codex",self.folder)[0]["title"],"Hello")
        db.execute("UPDATE threads SET archived=1")
        db.commit()
        self.assertEqual(sessions.history("codex", self.folder), [])
        db.execute("UPDATE threads SET archived=0")
        db.commit()
        if os.name != "nt":
            import fcntl
            lock = self.root / "thread-writer-locks" / (self.sid+".lock")
            lock.parent.mkdir()
            with lock.open("wb") as stream:
                fcntl.flock(stream,fcntl.LOCK_EX)
                with self.assertRaisesRegex(ValueError,"already open"):
                    sessions.validate("codex",self.folder,self.sid)

    def test_live_claude(self):
        self.claude(self.sid)
        live = self.root / "sessions"
        live.mkdir()
        (live / "session.json").write_text(json.dumps(dict(pid=os.getpid(), sessionId=self.sid)))
        with self.assertRaisesRegex(ValueError,"already open"):
            sessions.validate("claude",self.folder,self.sid)

    def test_resume_only_converts_selected_writable_folders(self):
        self.codex(self.sid)
        paths = ['a "quoted" path', 'b/é']
        args = ["--model", "test", "--add-dir", paths[0], "--add-dir", paths[1]]
        run = Mock()
        sessions.run_managed(run, dict(extra_args=args, start_watcher=Mock()),
                             self.control, "codex", self.folder, self.sid)
        actual = run.call_args.kwargs["extra_args"]
        self.assertEqual(actual[0], "-c")
        key, value = actual[1].split("=", 1)
        self.assertEqual(key, "sandbox_workspace_write.writable_roots")
        self.assertEqual(json.loads(value), paths)
        self.assertEqual(actual[2:], ["--model", "test", "resume", self.sid])
        self.assertEqual(args.count("--add-dir"), 2)

    def test_switch_reuses_watcher_and_options(self):
        self.codex(self.sid)
        watcher = Mock()
        calls = []
        def run(**kwargs):
            calls.append(kwargs["extra_args"])
            kwargs["start_watcher"](lambda text: text)
            self.assertFalse(kwargs["stop_requested"]())
            ticket = self.control.path.with_suffix(".sessions")
            if len(calls) == 1:
                ticket.with_suffix(".switch").write_text(ticket.read_text()+":"+self.sid)
                self.assertTrue(kwargs["stop_requested"]())
            else:
                self.assertEqual(watcher.call_args.args[0]("hello"), "hello")
        sessions.run_managed(run, dict(extra_args=["--model","test"],start_watcher=watcher),
                             self.control,"codex",self.folder,"")
        self.assertEqual(calls,[["--model","test"],["--model","test","resume",self.sid]])
        watcher.assert_called_once()
        self.assertFalse(list(self.root.glob("*.sessions")))

    def test_marker_names_the_running_session_through_a_switch_and_goes_at_exit(self):
        self.codex(self.sid)
        marker = self.root / ("cli-session-" + "c" * 32)
        seen = []
        def run(**kwargs):
            seen.append(marker.read_text("ascii"))
            self.assertFalse(kwargs["stop_requested"]())
            if len(seen) == 1:
                ticket = self.control.path.with_suffix(".sessions")
                ticket.with_suffix(".switch").write_text(ticket.read_text() + ":" + self.sid)
                self.assertTrue(kwargs["stop_requested"]())
        sessions.run_managed(run, dict(extra_args=[], start_watcher=Mock()),
                             self.control, "codex", self.folder, "", marker=marker)
        self.assertEqual(seen, ["", self.sid])   # "New session", then the switched-to ID
        self.assertFalse(marker.exists())
        self.assertFalse(list(self.root.glob(".cli-session-*")))

    def test_stale_or_untrusted_request_preserves_child(self):
        switch = sessions.Switch(self.control,"codex",self.folder)
        self.addCleanup(switch.close)
        self.assertFalse(switch.requested())
        for request in ("wrong:", switch.ticket.read_text()+":--other",switch.ticket.read_text()+":"+self.sid):
            switch.ticket.with_suffix(".switch").write_text(request)
            self.assertFalse(switch.requested())
            self.assertIsNone(switch.next_session)

    @unittest.skipUnless(os.getenv("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_picker(self):
        from qtpy import QtCore, QtWidgets
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.claude(self.sid)
        def select():
            dialog = app.activeModalWidget()
            table = dialog.findChild(QtWidgets.QTreeWidget)
            if table.topLevelItemCount() == 0:
                QtCore.QTimer.singleShot(20, select)
                return
            table.setCurrentItem(table.topLevelItem(0))
            for b in dialog.findChildren(QtWidgets.QPushButton):
                if b.text() == "Resume selected":
                    b.click()
                    return
            dialog.reject()
        QtCore.QTimer.singleShot(80, select)
        self.assertEqual(sessions.pick(None,"claude",self.folder),self.sid)
