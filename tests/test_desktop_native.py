"""Native UI regression tests with no live actions."""
import os
import time
import unittest
from unittest.mock import patch

@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6 import QtWidgets, QtCore, QtWebEngineWidgets
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.widgets, cls.core = QtWidgets, QtCore
        from wingsdesk.desktop.theme import FileDialog
        cls.files = FileDialog

    def click(self, name):
        def act():
            box = self.app.activeModalWidget()
            self.labels = [b.text() for b in box.findChildren(self.widgets.QPushButton)]
            for b in box.findChildren(self.widgets.QPushButton):
                if b.text().replace("&", "") == name:
                    b.click()
                    return
            box.reject()
        self.core.QTimer.singleShot(30, act)

    def test_private_review_is_above_pairing_window(self):
        from wingsdesk.desktop.review import review
        seen = []
        def inspect():
            dialog = self.app.activeModalWidget()
            seen.append(bool(dialog.windowFlags() & self.core.Qt.WindowType.WindowStaysOnTopHint))
            dialog.reject()
        self.core.QTimer.singleShot(40, inspect)
        result = review(dict(provider="codex", tool="Bash", detail="synthetic", deadline=time.monotonic()+5))
        self.assertEqual(result, "deny")
        self.assertEqual(seen, [True])

    def test_private_chat(self):
        import json
        from wingsdesk.desktop.review import readable
        detail = json.dumps({"tool_input": {"message": "first\nsecond", "channel": "general",
                                             "reply_to": 42, "image_path": "/example", "extra": True}})
        rendered = readable(detail, "mcp__agentchattr__chat_send")
        for line in ("Message\nfirst\nsecond", "Channel\ngeneral", "Reply to\n42",
                     "Image\n/example", '"extra": true'):
            self.assertIn(line, rendered)
        self.assertNotIn("tool_input", rendered)

    def test_full_review(self):
        from wingsdesk.desktop.review import review
        data = dict(provider="codex", tool="Mock", detail="inert test data", deadline=time.monotonic()+10)
        for label, expected in [("Deny","deny"),("Use terminal","defer"),("Allow once","allow"),("Close","deny")]:
            self.click(label)
            self.assertEqual(review(data),expected)

    def test_private_layout(self):
        import json
        from wingsdesk.desktop.review import review
        command = "echo '<b>literal</b>'\nprintf done"
        detail = json.dumps({"cwd": "/sample", "tool_input": {"command": command, "timeout": 30}})
        observed = []
        def inspect():
            dialog = self.app.activeModalWidget()
            try:
                body = dialog.findChild(self.widgets.QPlainTextEdit)
                observed.append((body.isReadOnly(), body.toPlainText()))
                for toggle in dialog.findChildren(self.widgets.QCheckBox):
                    if toggle.text() == "Original JSON":
                        toggle.click()
                        observed.append(body.toPlainText())
                observed.append(any(b.isDefault() for b in dialog.findChildren(self.widgets.QPushButton)))
            finally:
                dialog.reject()
        self.core.QTimer.singleShot(40, inspect)
        data = dict(provider="codex", tool="Bash", detail=detail, deadline=time.monotonic()+5)
        self.assertEqual(review(data), "deny")
        self.assertTrue(observed[0][0])
        for text in ("Working folder\n/sample", "Command\n" + command, '"timeout": 30'):
            self.assertIn(text, observed[0][1])
        self.assertEqual(observed[1:], [detail, False])
        data["deadline"] = time.monotonic()-1
        self.assertEqual(review(data), "deny")

    def test_codex_project_is_optional_and_per_launch(self):
        from pathlib import Path
        from types import SimpleNamespace
        from wingsdesk.desktop import agents as da
        ui = SimpleNamespace(window=SimpleNamespace(native=None), data_dir=Path("/fixture"),
                             server_url="http://localhost:8300", snapshot=SimpleNamespace(ok=True, agents=[]))
        menu = self.widgets.QMenu()
        da.add_agents(menu, ui)
        start_menu = next(m for m in menu.findChildren(self.widgets.QMenu) if m.title() == "Start agent")
        calls = []
        def click_next():
            box = self.app.activeModalWidget()
            calls.append(box.informativeText())
            label = "Add project folder…" if len(calls) == 1 else "Start agent"
            button = next((b for b in box.buttons() if b.text().replace("&", "") == label), None)
            if not button:
                box.reject()
                return
            if len(calls) == 1:
                self.core.QTimer.singleShot(30, click_next)
            button.click()
        plans = [(ui.data_dir, mode, "default") for mode in ("auto-review", "workspace-write") for _ in range(2)]
        with patch.object(da, "plan", side_effect=plans), \
             patch.object(self.files, "getExistingDirectory", return_value=str(da.ROOT)), \
             patch.object(da, "terminal", return_value=(["mock"], 0)) as terminal, \
             patch.object(da.subprocess, "Popen") as launch:
            for _ in range(2):
                self.core.QTimer.singleShot(30, click_next)
                next(a for a in start_menu.actions() if a.text() == "Codex…").trigger()
            self.assertEqual(launch.call_count, 2)
            self.assertEqual([c.args for c in terminal.call_args_list], [("codex", da.ROOT), ("codex", None)])
            self.assertIn("approve or deny", calls[0])
            self.assertIn("You review requests", calls[2])
            self.assertIn(str(da.ROOT), calls[1])
            self.assertNotIn("Additional writable folder", calls[2])

    def test_conflict_choices(self):
        from wingsdesk.desktop.rooms import Conflict, choose
        for label, value in [("Use Running Room","reuse"),("Start Separately","separate"),("Retry","retry"),("Cancel",None)]:
            self.click(label)
            self.assertEqual(choose(Conflict("Synthetic room", "tag")), value)
        self.click("Cancel")
        self.assertIsNone(choose(Conflict("Unknown server")))
        self.assertNotIn("Use Running Room", self.labels)

    def test_additional_folders_review_and_cancel(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from wingsdesk.desktop import agents as da
        with TemporaryDirectory() as td:
            base = Path(td).resolve()
            docs, src = base / "docs", base / "src"
            docs.mkdir()
            src.mkdir()
            observed = []
            def choose():
                dialog = self.app.activeModalWidget()
                table = dialog.findChild(self.widgets.QTableWidget)
                buttons = {b.text().replace("&", ""): b for b in dialog.findChildren(self.widgets.QPushButton)}
                try:
                    for _ in range(3):
                        buttons["Add folder…"].click()
                    observed.append((table.rowCount(), table.item(0, 1).checkState()))
                    table.item(0, 1).setCheckState(self.core.Qt.CheckState.Checked)
                    table.selectRow(1)
                    buttons["Remove"].click()
                    buttons["Cancel" if cancel else "Done"].click()
                finally:
                    if dialog.isVisible():
                        dialog.reject()
            for cancel in (False, True):
                with patch.object(self.files, "getExistingDirectory",
                                  side_effect=[str(src), str(docs), str(docs)]):
                    self.core.QTimer.singleShot(30, choose)
                    result = da.edit_folders(None, [], None, base / "room")
                    self.assertEqual(result, [] if cancel else [(src, True)])
            self.assertEqual(observed, [(2, self.core.Qt.CheckState.Unchecked)] * 2)
