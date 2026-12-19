"""Pictures of the folder window, and a new folder made in it. DISPLAY=:77 python qa/folder_window.py OUT"""
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qtpy import QtCore, QtTest, QtWidgets  # noqa: E402
from wingsdesk.desktop.theme import DARK, FileDialog, Look  # noqa: E402

out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
app = QtWidgets.QApplication(sys.argv[:1])
Look.of(app).use(DARK.split("|"))
home = Path(tempfile.mkdtemp()) / "projects"
for name in ("first-app", "notes", "website"):
    (home / name).mkdir(parents=True)
(home / ".tools/app").mkdir(parents=True)
failed, state = [], {}


def step(wait, work):
    def run():
        try:
            work()
        except Exception as exc:
            failed.append(repr(exc))
            QtWidgets.QApplication.closeAllWindows()
    QtCore.QTimer.singleShot(wait, run)


def first():
    box = state["box"] = app.activeModalWidget()
    box.grab().save(str(out / "folder.png"))
    for button in box.findChildren(QtWidgets.QToolButton):
        if button.isVisible() and button.toolTip() != "Close" and button.text() != "×":
            assert button.text(), button.objectName()
            assert button.width() >= button.fontMetrics().horizontalAdvance(button.text()), button.text()
    step(700, named)
    box.findChild(QtWidgets.QToolButton, "newFolderButton").click()


def named():
    ask = app.activeModalWidget()
    assert ask is not state["box"], "no window for the name"
    field = ask.findChild(QtWidgets.QLineEdit)
    create = next(b for b in ask.findChildren(QtWidgets.QPushButton) if b.text() == "Create")
    assert not create.isEnabled()
    QtTest.QTest.keyClicks(field, "notes")
    create.click()
    assert ask.isVisible() and any("already used" in label.text() for label in ask.findChildren(QtWidgets.QLabel))
    ask.grab().save(str(out / "used.png"))
    field.clear()
    QtTest.QTest.keyClicks(field, "helloworldapp")
    app.processEvents()
    ask.grab().save(str(out / "name.png"))
    create.click()
    step(700, last)


def shown(box):
    tree = box.findChild(QtWidgets.QTreeView, "treeView")
    model, root = tree.model(), tree.rootIndex()
    return {model.index(i, 0, root).data() for i in range(model.rowCount(root))}


def hidden():
    box = state["box"] = app.activeModalWidget()
    tick = box.findChild(QtWidgets.QCheckBox, "showHidden")
    assert tick.isVisible() and not tick.isChecked() and ".tools" not in shown(box), shown(box)
    tick.click()
    step(700, seen)


def seen():
    box = state["box"]
    assert ".tools" in shown(box), shown(box)
    box.grab().save(str(out / "hidden.png"))
    box.findChild(QtWidgets.QCheckBox, "showHidden").click()
    step(700, paste)


def paste():
    box = state["box"]
    field = box.findChild(QtWidgets.QLineEdit, "fileNameEdit")
    assert not shown(box) & {".", "..", ".tools"}, shown(box)
    QtWidgets.QApplication.clipboard().setText(state["paste"])
    field.selectAll()
    field.paste()
    step(700, typed)


def typed():
    box = state["box"]
    choose = next(b for b in box.findChildren(QtWidgets.QPushButton) if b.text().replace("&", "") in ("Choose", "Open"))
    assert choose.isEnabled() and box.findChild(QtWidgets.QCheckBox, "showHidden").isChecked(), "a typed hidden folder can be chosen"
    box.grab().save(str(out / "typed.png"))
    choose.click()


def last():
    box = state["box"]
    assert (home / "helloworldapp").is_dir()
    box.grab().save(str(out / "made.png"))
    next(b for b in box.findChildren(QtWidgets.QPushButton) if b.text().replace("&", "") in ("Choose", "Open")).click()


step(1200, first)
chosen = FileDialog.getExistingDirectory(None, "Choose the project folder", str(home))
assert not failed, failed
assert Path(chosen).resolve() == (home / "helloworldapp").resolve(), chosen
for text in (str(home / ".tools/app"), ".tools/app"):
    state["paste"] = text
    step(1200, hidden)
    chosen = FileDialog.getExistingDirectory(None, "Choose the project folder", str(home))
    assert not failed, failed
    assert Path(chosen) == home / ".tools/app", chosen
print("Folder window passed")
