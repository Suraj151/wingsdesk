import os
import unittest

from wingsdesk.desktop.ui import permission_mode


class PermissionChoices(unittest.TestCase):
    def test_no_guess_from_startup_or_unknown(self):
        for value, expected in (("workspace-write · on-request", "ask"),
                                ("danger-full-access · never", "full"),
                                ("read-only · on-request", "read"),
                                ("workspace-write · on-request (at start)", None),
                                ("workspace-write · never", None),
                                (None, None)):
            self.assertEqual(permission_mode(dict(provider="codex", permissions=value)), expected)
        self.assertEqual(permission_mode(dict(provider="claude", permissions="default")), "manual")

    @unittest.skipUnless(os.environ.get("WINGSDESK_TEST_QT") == "1", "set WINGSDESK_TEST_QT=1 for Qt tests")
    def test_click_detail_and_cancel(self):
        from qtpy import QtCore, QtTest, QtWidgets
        from wingsdesk.approvals import claude_live_permissions, codex_live_permissions
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        for module, mode in ((codex_live_permissions, "ask"), (claude_live_permissions, "manual")):
            seen = []
            def inspect():
                dialog = app.activeModalWidget()
                try:
                    rows = dialog.findChildren(QtWidgets.QRadioButton)
                    box = dialog.findChild(QtWidgets.QDialogButtonBox)
                    cancel = box.button(box.StandardButton.Cancel)
                    action = next(b for b in box.buttons() if b.property("primary"))
                    seen.append(rows[0].isChecked() and not action.isEnabled() and not cancel.property("primary"))
                    row = rows[1]
                    QtTest.QTest.mouseClick(row, QtCore.Qt.MouseButton.LeftButton,
                                           pos=QtCore.QPoint(row.width()-24, row.height()-14))
                    seen.append(row.isChecked() and action.isEnabled())
                    rows[0].click()
                    seen.append(not action.isEnabled())
                finally:
                    dialog.reject()
            QtCore.QTimer.singleShot(60, inspect)
            self.assertIsNone(module.choose(None, "test", mode))
            self.assertEqual(seen, [True, True, True])
