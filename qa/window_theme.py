"""Run with desktop Python and QT_QPA_PLATFORM=offscreen. Uses no live room."""
import os
from pathlib import Path
import sys
import tempfile
import time

os.environ["HOME"] = tempfile.mkdtemp()  # the chosen colours are remembered there

from qtpy import QtCore, QtWidgets
from PySide6.QtWebEngineWidgets import QWebEngineView

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from wingsdesk.desktop.theme import KEYS, Dialog, MessageBox, Theme, colors, contrast


def main():
    app = QtWidgets.QApplication([])
    window = QtWidgets.QMainWindow()
    try:
        exercise(app, window)
    finally:
        # This test pumps events manually. close() alone leaves the view and
        # its page alive until interpreter teardown, possibly past their profile.
        if hasattr(window, "webview"):
            window.webview.stop()
        app.closeAllWindows()
        window.deleteLater()
        app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
    print('Six themes, accent, dialogs, frame visibility and maximize/restore passed', flush=True)


def exercise(app, window):
    window.setWindowFlag(QtCore.Qt.WindowType.FramelessWindowHint)
    window.setWindowTitle('WingsDesk')
    window.webview = QWebEngineView(window)
    window.setCentralWidget(window.webview)
    window.resize(850, 420)
    for name in ['Workspace', 'View', 'Help']:
        window.menuBar().addMenu(name).addAction('Test')
    window.show()
    theme = Theme(window, QtWidgets.QDialog(window))
    css = ''.join((ROOT / 'static' / f'{name}.css').read_text() for name in ['style', 'desktop'])
    window.webview.setHtml(f'<html data-theme="solarized"><style>{css}</style><body>test</body></html>', QtCore.QUrl('http://127.0.0.1:1/'))

    def wait(check):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            app.processEvents()
            if check():
                return
            time.sleep(.01)
        raise AssertionError(theme.current)

    wait(lambda: theme.current[0] == '#00232c')
    assert not colors('red; border:0' + '|#000000' * (len(KEYS) - 1))
    assert theme.bar.isVisible() and theme.max_button.isVisible()
    assert window.webview.y() == theme.margin, 'no row is kept for the old title bar'
    box = MessageBox(MessageBox.Icon.Question, 'Title', 'Text', parent=window)
    for button in ('Ok', 'Cancel'):
        box.addButton(getattr(box.StandardButton, button))
    form = Dialog()  # no parent: it must follow the theme just the same
    form.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
    form.setWindowTitle('Form')
    layout = QtWidgets.QVBoxLayout(form)
    label, field, off = QtWidgets.QLabel('Label'), QtWidgets.QLineEdit('Field'), QtWidgets.QPushButton('Off')
    for w in (label, field, off):
        layout.addWidget(w)
    layout.addWidget(QtWidgets.QListWidget())
    box.show(), form.show()

    def follows():
        c = dict(zip(KEYS, theme.current))
        for dialog in (box, form):
            image = dialog.grab().toImage()
            assert image.pixelColor(4, image.height() - 4).name() == c['header'], (dialog, image.pixelColor(4, image.height() - 4).name())
            assert dialog.windowFlags() & QtCore.Qt.WindowType.FramelessWindowHint
        assert field.grab().toImage().pixelColor(field.width() - 12, 8).name() == c['field']
        for text, behind in (('text', 'header'), ('strong', 'header'), ('strong', 'field'), ('on_accent', 'accent')):
            assert contrast(c[text], c[behind]) >= 4.5, (text, behind, contrast(c[text], c[behind]))
    assert all(grip.isVisible() for grip in theme.grips)
    for name, color in [('solarized', '#00232c'), ('light', '#ffffff'), ('midnight', '#0a0b12'),
                        ('dimmed', '#1c2128'), ('nord', '#292e39'), ('default', '#14141f')]:
        window.webview.page().runJavaScript(
            f"document.documentElement.dataset.theme='{name}';document.documentElement.dataset.accent='teal'")
        theme.changed.emit()
        wait(lambda: theme.current[0] == color and theme.current[5] == '#0f766e')
        assert theme.bar.grab().toImage().pixelColor(2, 2).name() == color
        assert theme.controls.grab().toImage().pixelColor(2, 2).name() == color
        follows()
    theme.max_button.click()
    wait(window.isMaximized)
    assert not any(grip.isVisible() for grip in theme.grips)
    theme.max_button.click()
    wait(lambda: not window.isMaximized())


if __name__ == '__main__':
    main()
