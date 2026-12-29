"""Command palette logic and a disposable full application smoke test."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock

from wingsdesk.desktop.actions import ACTIONS, Action, search, script, save_download

ROOT = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8300/?desktop=1"


class QuickActions(unittest.TestCase):
    def test_download_save_and_refusal(self):
        req = Mock()
        choose = Mock(return_value=str(ROOT / "selected.zip"))
        req.url.return_value.toString.return_value = "blob:http://127.0.0.1:8300/test"
        req.suggestedFileName.return_value = "../unsafe/folder/example.zip"
        save_download(req, URL, choose)
        choose.assert_called_once_with("example.zip")
        req.setDownloadFileName.assert_called_once_with("selected.zip")
        req.accept.assert_called_once()
        choose.return_value = ""
        save_download(req, URL, choose)
        req.cancel.assert_called_once()
        req.url.return_value.toString.return_value = "blob:http://127.0.0.1:83001/test"
        save_download(req, URL, choose)
        self.assertEqual(choose.call_count, 2)
        self.assertEqual(req.cancel.call_count, 2)
        req.accept.assert_called_once()

    def test_search(self):
        self.assertEqual([a.label for a in search(" Review  CODE ")], ["Draft a code review request"])
        self.assertEqual([a.control for a in search("approval")], ["approvals-toggle"])
        self.assertEqual([a.control for a in search("agent")], ["overview-toggle"])
        self.assertEqual(search("nonexistent"), [])
        self.assertEqual(len(search("")), len(ACTIONS))

    def test_current_session_commands(self):
        from wingsdesk.desktop.actions import commands, command_script
        from wingsdesk.desktop.ui import Agent, Snapshot
        snap = Snapshot([Agent("one", "One", "active"), Agent("two", "Two", "offline")], True)
        self.assertEqual(commands(snap, "switch"), ["/switch @one"])
        self.assertEqual(len(commands(snap, "")), 6)
        self.assertIn("AgentCommands?.handle", command_script("/status @one", URL))
        self.assertIn("AgentsPanel?.focus", command_script("/permissions @one", URL))
        with self.assertRaises(ValueError):
            command_script("/unexpected @one", URL)

    def test_whitelist_and_markup(self):
        page = (ROOT / "static/index.html").read_text(encoding="utf-8")
        for action in ACTIONS:
            self.assertIn('id="' + action.control + '"', page)
            self.assertNotEqual(action.control, "send")
        with self.assertRaises(ValueError):
            script(Action("Unexpected", "send"), URL)

    @unittest.skipUnless(shutil.which("node"), "requires node for DOM stub")
    def test_appends_without_sending_and_rejects_other_origin(self):
        code = script(search("review")[0], URL)
        prelude = """
        const assert = require('node:assert/strict');
        const location = {origin:'http://127.0.0.1:8300', pathname:'/'};
        const input = {id:'input',value:'existing',focus(){},setSelectionRange(){},
                       dispatchEvent(e){assert.equal(e.type,'input')}};
        const document = {getElementById:()=>input,querySelector:()=>null};
        """
        subprocess.run(["node", "-e", prelude + f"""
          assert.equal({code},true);
          assert.equal(input.value,{json.dumps("existing " + search("review")[0].text)});
          const original=input.value;
          location.origin='http://127.0.0.1:8301';
          assert.equal({code},false);
          assert.equal(input.value,original);
        """], check=True, timeout=10)

    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_real_room_and_window(self):
        p = subprocess.run([sys.executable, "qa/desktop_room.py"], cwd=ROOT, capture_output=True,
                           text=True, timeout=90, env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --disable-gpu-compositing"))
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        self.assertIn("PASS desktop room", p.stdout)


if __name__ == "__main__":
    unittest.main()
