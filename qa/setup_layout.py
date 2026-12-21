"""Exercise first-run approval layout without installing anything. Run offscreen."""
from pathlib import Path
import sys
from unittest.mock import patch
from PySide6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wingsdesk.desktop import first_run as setup


def check():
    result = []
    def simulate(progress, confirm):
        return True

    def inspect():
        dialog = real.activeModalWidget()
        if not dialog:
            QtCore.QTimer.singleShot(30, inspect)
            return
        checkboxes = dialog.findChildren(QtWidgets.QCheckBox)
        if not checkboxes or not checkboxes[0].isVisible():
            QtCore.QTimer.singleShot(30, inspect)
            return
        scroll = dialog.findChild(QtWidgets.QScrollArea)
        result.append((dialog.width(), dialog.height(), scroll.horizontalScrollBar().maximum(),
                       dialog.screen().availableGeometry().size()))
        dialog.reject()

    real = QtWidgets.QApplication
    class Application(real):
        def __init__(self, args):
            super().__init__(args)
            QtCore.QTimer.singleShot(80, inspect)
            QtCore.QTimer.singleShot(5000, self.quit)

    with patch.object(setup, 'prepare', simulate), patch.object(setup, 'offer_approvals', return_value=True), \
            patch.object(QtWidgets, 'QApplication', Application):
        setup.main()
    width, height, overflow, screen = result[0]
    assert width <= screen.width() and height <= screen.height() and not overflow, result
    print('PASS setup', width, height, 'horizontal overflow', overflow)


if __name__ == '__main__':
    check()
