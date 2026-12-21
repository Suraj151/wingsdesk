"""The page's "Start an agent…" button only opens the app's own menu: nothing starts without a click there."""
import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
class StartMenu(unittest.TestCase):
    def test_the_button_opens_the_menu_and_starts_nothing(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from qtpy import QtTest, QtWidgets
        from wingsdesk.desktop import agents
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        ui = SimpleNamespace(quitting=False, data_dir=Path("/nonexistent"))
        menu = QtWidgets.QMenu()
        start = menu.addMenu("Start agent")
        chosen = []
        start.addAction("Claude…").triggered.connect(lambda: chosen.append(1))
        with patch.object(agents, "live_instances", return_value={}), patch.object(agents.subprocess, "Popen") as popen:
            agents.add_stop_menu(menu, ui, start)
            page = threading.Thread(target=ui.stop_bridge.start_menu.emit)  # the page calls from another thread
            page.start(); page.join()
            QtTest.QTest.qWait(100)
            self.assertTrue(start.isVisible())
            start.hide()
            ui.quitting = True
            ui.stop_bridge.start_menu.emit()
            QtTest.QTest.qWait(50)
            self.assertFalse(start.isVisible())
            popen.assert_not_called()
        self.assertEqual(chosen, [])
        app.processEvents()


if __name__ == "__main__":
    unittest.main()
