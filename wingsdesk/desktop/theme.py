"""One look for everything Qt draws: the colours of the theme chosen on the page.

Look            the colours of the whole app, also before a page is open
Dressed         what every window of its own has: those colours and, on Linux, a title bar in them
├─ Dialog       base of every dialog
├─ MessageBox   short questions and notices
└─ FileDialog   choosing files and folders
Theme           reads the page's colours, hands them to Look, and draws the main window's frame on Linux

A new window starts from Dialog or MessageBox, never from the Qt class, and sets no colours itself.
tests/test_desktop_theme.py checks both.
"""
import json
from pathlib import Path
import re
import sys

from qtpy import QtCore, QtGui, QtWidgets

Qt = QtCore.Qt
KEYS = ('header', 'bg', 'field', 'text', 'border', 'accent', 'strong', 'on_accent', 'line', 'danger')
CSS_NAMES = ('bg-header', 'bg', 'bg-input', 'text', 'border', 'accent', 'text-strong', 'text-on-accent',
             'border-strong', 'error-color')
DARK = '#14141f|#0f0f17|#1a1a2e|#b8b8c8|#2a2a3e|#7c3aed|#f0f0f5|#ffffff|#3a3a55|#f87171'
# Painted on a canvas, so mixed, named and half transparent colours all arrive as plain red, green and blue.
READ_COLORS = """(() => {
    if (!document.body) return '';
    const css = getComputedStyle(document.body), probe = document.createElement('i');
    const c = document.createElement('canvas').getContext('2d', {willReadFrequently: true});
    const paint = name => { probe.style.color = 'var(--' + name + ')'; c.fillStyle = getComputedStyle(probe).color; c.fillRect(0, 0, 1, 1); };
    document.body.append(probe);
    const all = NAMES.map(name => {
        if (!css.getPropertyValue('--' + name).trim()) return '';
        c.clearRect(0, 0, 1, 1); paint('bg-header'); paint(name);
        return '#' + [...c.getImageData(0, 0, 1, 1).data].slice(0, 3).map(v => v.toString(16).padStart(2, '0')).join('');
    });
    probe.remove();
    return all.join('|');
})()""".replace('NAMES', json.dumps(CSS_NAMES))


def colors(value):
    """The ten colours, or None. They go into style sheets, so nothing but #rrggbb gets through."""
    if not isinstance(value, str) or len(value) > 100:
        return None
    result = value.split('|')
    if len(result) != len(KEYS) or not all(re.fullmatch('#[a-f0-9]{6}', c) for c in result):
        return None
    return result


def contrast(a, b):
    """WCAG contrast of two #rrggbb colours: 4.5 for text, 3 for the edge of a control."""
    def light(color):
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in parts)
        return .2126 * r + .7152 * g + .0722 * b
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + .05) / (low + .05)


def mix(a, b, share):
    return '#' + ''.join(f'{round(int(a[i:i + 2], 16) * (1 - share) + int(b[i:i + 2], 16) * share):02x}' for i in (1, 3, 5))


def readable(color, behind, towards, least):
    """`color`, moved towards `towards` only as far as it must to be seen on `behind`."""
    for step in range(11):
        tried = mix(color, towards, step / 10)
        if contrast(tried, behind) >= least:
            return tried
    return towards


def style_sheet(c):
    c = dict(zip(KEYS, c))
    strong = c['strong']
    c.update(edge=readable(c['line'], c['header'], strong, 3), focus=readable(c['accent'], c['header'], strong, 3),
             hover=mix(c['header'], c['accent'], .25), off=readable(c['text'], c['field'], strong, 4.5),
             tick=(Path(__file__).parent / f"tick-{'light' if contrast('#ffffff', c['accent']) >= 3 else 'dark'}.svg").as_posix(),
             faded=mix(c['text'], c['header'], .45), warn=readable('#fbbf24', c['header'], strong, 4.5), danger=readable(c['danger'], c['header'], strong, 4.5))
    return """
QDialog, QDialog QScrollArea, QDialog QScrollArea > QWidget > QWidget, QDialog QStackedWidget { background:%(header)s; color:%(text)s; }
QDialog { border:1px solid %(edge)s; }
QDialog QLabel, QDialog QCheckBox, QDialog QRadioButton { color:%(text)s; background:transparent; }
QDialog QLabel:disabled { color:%(faded)s; }
QDialog QGroupBox { color:%(strong)s; border:1px solid %(border)s; border-radius:8px; margin-top:22px; padding:8px; font-weight:600; }
QDialog QGroupBox::title { subcontrol-origin:margin; subcontrol-position:top left; padding:0 2px 4px; }
QDialog QPushButton, QDialog QToolButton, QDialog QComboBox { color:%(strong)s; background:%(field)s; border:1px solid %(edge)s; border-radius:6px; padding:6px 14px; }
QDialog QPushButton:hover, QDialog QToolButton:hover, QDialog QComboBox:hover { background:%(hover)s; }
QDialog QPushButton[primary="true"]:enabled { color:%(on_accent)s; background:%(accent)s; border-color:%(accent)s; }
QDialog QPushButton:focus, QDialog QToolButton:focus, QDialog QComboBox:focus, QDialog QCheckBox:focus, QDialog QRadioButton:focus { border:2px solid %(focus)s; }
QDialog QPushButton[primary="true"]:enabled:focus { border-color:%(strong)s; }
QDialog QPushButton:disabled, QDialog QToolButton:disabled, QDialog QComboBox:disabled, QDialog QCheckBox:disabled { color:%(faded)s; background:%(header)s; border-color:%(border)s; }
QDialog QLineEdit, QDialog QPlainTextEdit, QDialog QTextEdit, QDialog QSpinBox, QDialog QAbstractItemView {
    color:%(strong)s; background:%(field)s; border:1px solid %(edge)s; border-radius:6px; padding:6px;
    selection-background-color:%(accent)s; selection-color:%(on_accent)s; placeholder-text-color:%(off)s; }
QDialog QLineEdit:focus, QDialog QPlainTextEdit:focus, QDialog QTextEdit:focus, QDialog QAbstractItemView:focus { border-color:%(focus)s; }
QDialog QCheckBox { spacing:8px; padding:4px; border:2px solid transparent; border-radius:5px; }
QDialog QCheckBox:hover { background:%(hover)s; }
QDialog QCheckBox::indicator, QDialog QAbstractItemView::indicator {
    width:14px; height:14px; border:2px solid %(edge)s; border-radius:4px; background:%(field)s; }
QDialog QCheckBox::indicator:checked, QDialog QAbstractItemView::indicator:checked {
    border-color:%(focus)s; background:%(accent)s; image:url("%(tick)s"); }
QDialog QCheckBox::indicator:disabled { border-color:%(faded)s; }
QDialog QAbstractItemView::item { padding:6px; border-radius:4px; }
QDialog QAbstractItemView::item:hover { background:%(hover)s; }
QDialog QAbstractItemView::item:selected { background:%(accent)s; color:%(on_accent)s; }
/* A table's head and the field for a name inside a list are small: the padding above would cut their text off. */
QDialog QHeaderView { padding:0; border:0; border-radius:0; }
QDialog QAbstractItemView QLineEdit { padding:0 2px; border-radius:0; }
QDialog QHeaderView::section { color:%(text)s; background:%(header)s; border:0; border-bottom:1px solid %(border)s; padding:5px; }
QDialog QProgressBar { color:%(strong)s; background:%(field)s; border:1px solid %(edge)s; border-radius:6px; text-align:center; }
QDialog QProgressBar::chunk { background:%(accent)s; border-radius:5px; }
QDialog QTabBar::tab { color:%(text)s; background:transparent; border:0; border-bottom:2px solid transparent; padding:7px 12px; }
QDialog QTabBar::tab:hover { color:%(strong)s; background:%(hover)s; }
QDialog QTabBar::tab:selected { color:%(strong)s; border-bottom-color:%(focus)s; }
QDialog QLabel#heading { color:%(strong)s; font-size:20px; font-weight:600; }
QDialog QLabel#clock { color:%(warn)s; font-weight:600; }
QDialog QPushButton#allow { color:%(on_accent)s; background:%(accent)s; border-color:%(accent)s; }
QDialog QPushButton#deny { color:%(danger)s; border-color:%(danger)s; }
QDialogButtonBox { dialogbuttonbox-buttons-have-icons:0; }
QMenuBar, QMenuBar QToolButton, QWidget#windowButtons, QWidget#windowButtons QToolButton { background:%(header)s; color:%(text)s; border:0; }
QMenuBar::item { padding:7px 10px; background:transparent; }
QMenuBar::item:selected, QMenuBar QToolButton:hover, QWidget#windowButtons QToolButton:hover, QWidget#windowButtons QToolButton:focus { background:%(hover)s; color:%(strong)s; }
QWidget#windowButtons QToolButton#closeWindow:hover { background:#bc3246; color:#ffffff; }
QMenu { background:%(header)s; color:%(strong)s; border:1px solid %(edge)s; padding:5px; }
QMenu::item { padding:7px 26px; border-radius:4px; background:transparent; }
QMenu::item:selected { background:%(hover)s; color:%(strong)s; }
QMenu::item:disabled { color:%(faded)s; }
QMenu::separator { background:%(border)s; height:1px; margin:4px; }
QToolTip { color:%(strong)s; background:%(field)s; border:1px solid %(edge)s; padding:4px; }
QDialog QScrollBar { background:transparent; border:0; width:10px; height:10px; }
QDialog QScrollBar::handle { background:%(edge)s; border-radius:4px; min-width:24px; min-height:24px; margin:1px; }
QDialog QScrollBar::add-line, QDialog QScrollBar::sub-line, QDialog QScrollBar::add-page, QDialog QScrollBar::sub-page { background:none; border:0; width:0; height:0; }
QWidget#dialogBar { background:%(header)s; border-bottom:1px solid %(border)s; }
QWidget#dialogBar QLabel { color:%(strong)s; font-weight:600; }
QWidget#dialogBar QToolButton { color:%(text)s; background:transparent; border:0; border-radius:0; padding:0; font-size:17px; }
QWidget#dialogBar QToolButton:hover { background:#bc3246; color:#ffffff; }
""" % c


def qt_palette(base, c):
    """For what a style sheet can't reach: widgets that paint themselves, links, selected text."""
    c = dict(zip(KEYS, c))
    palette, role = QtGui.QPalette(base), QtGui.QPalette.ColorRole
    for key, name in ((role.Window, 'header'), (role.WindowText, 'text'), (role.Text, 'strong'), (role.Base, 'field'),
                      (role.AlternateBase, 'header'), (role.Button, 'field'), (role.ButtonText, 'strong'),
                      (role.Highlight, 'accent'), (role.HighlightedText, 'on_accent'), (role.ToolTipBase, 'field'),
                      (role.ToolTipText, 'strong'), (role.PlaceholderText, 'text')):
        palette.setColor(key, QtGui.QColor(c[name]))
    palette.setColor(role.Link, QtGui.QColor(readable(c['accent'], c['header'], c['strong'], 4.5)))
    for key in (role.ButtonText, role.Text, role.WindowText):
        palette.setColor(QtGui.QPalette.ColorGroup.Disabled, key, QtGui.QColor(mix(c['text'], c['header'], .45)))
    return palette


class DialogBar(QtWidgets.QWidget):
    """The title bar of a dialog on Linux, where the system's own would keep the system's colours."""
    HEIGHT = 36

    def __init__(self, dialog):
        super().__init__(dialog)
        self.setObjectName('dialogBar')
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QtWidgets.QHBoxLayout(self)
        row.setContentsMargins(14, 0, 0, 0)
        row.setSpacing(0)
        title = QtWidgets.QLabel(dialog.windowTitle())
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        dialog.windowTitleChanged.connect(title.setText)
        close = QtWidgets.QToolButton()
        close.setText('×')
        close.setToolTip('Close')
        close.setAccessibleName('Close')
        close.setFixedSize(44, self.HEIGHT - 1)
        close.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # Escape closes; Tab starts at the dialog's own controls
        close.clicked.connect(dialog.close)
        row.addWidget(title, 1)
        row.addWidget(close)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.window().windowHandle().startSystemMove()


class Look(QtCore.QObject):
    """The app's colours. One per QApplication; `Look.of(app)` gets it."""

    def __init__(self, app, saved=None):
        super().__init__(app)
        self.app, self.saved = app, saved or Path.home() / '.local/state/wingsdesk/theme'
        self.before = app.styleSheet()
        self.current = None
        # The system's file chooser and its colours can't be changed, so the app shows Qt's own.
        if sys.platform.startswith('linux'):
            app.setAttribute(Qt.ApplicationAttribute.AA_DontUseNativeDialogs)
        try:
            last = self.saved.read_text('ascii')[:200].strip()
        except (OSError, UnicodeError):
            last = ''
        self.use(colors(last) or colors(DARK))

    @staticmethod
    def of(app):
        look = getattr(app, '_wingsdesk_look', None)
        if look is None:
            look = app._wingsdesk_look = Look(app)
        return look

    def use(self, c):
        if not c or c == self.current:
            return
        self.current = c
        self.app.setStyleSheet(self.before + style_sheet(c))
        for widget in self.app.topLevelWidgets():
            if isinstance(widget, QtWidgets.QDialog):
                widget.setPalette(qt_palette(widget.palette(), c))

    def save(self):
        """So the next start, and windows of other processes, have the colours before any page is open."""
        try:
            self.saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.saved.write_text('|'.join(self.current), 'ascii')
        except OSError:
            pass


class Choice(QtWidgets.QRadioButton):
    """One accessible radio control. The title, detail and empty space all select it."""

    def __init__(self, title, detail, current=False):
        super().__init__(title)
        self.setAccessibleName(title + (" (current)" if current else ""))
        self.setAccessibleDescription(detail)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Minimum)
        self.body = QtWidgets.QVBoxLayout(self)
        self.body.setContentsMargins(40, 9, 12, 9)
        self.body.setSpacing(3)
        row = QtWidgets.QHBoxLayout()
        label = QtWidgets.QLabel(title)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        row.addWidget(label)
        row.addStretch()
        if current:
            row.addWidget(QtWidgets.QLabel("Current"))
        self.body.addLayout(row)
        description = QtWidgets.QLabel(detail)
        description.setWordWrap(True)
        self.body.addWidget(description)
        for child in self.findChildren(QtWidgets.QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setChecked(current)

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def sizeHint(self):
        return QtCore.QSize(510, self.body.totalHeightForWidth(510))

    def minimumSizeHint(self):
        return self.body.minimumSize()

    def paintEvent(self, event):
        c = dict(zip(KEYS, Look.of(QtWidgets.QApplication.instance()).current))
        selected = self.isChecked()
        hover = self.underMouse() and self.isEnabled()
        bg = mix(c["field"], c["accent"], .17 if selected else .08 if hover else 0)
        edge = (readable(c["accent"] if selected or hover else c["line"], bg, c["strong"], 3) if self.isEnabled()
                else c["border"])
        paint = QtGui.QPainter(self)
        paint.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        paint.setBrush(QtGui.QColor(bg))
        paint.setPen(QtGui.QPen(QtGui.QColor(edge), 2 if selected else 1))
        paint.drawRoundedRect(self.rect().adjusted(2, 2, -2, -2), 8, 8)
        if self.hasFocus():
            paint.setPen(QtGui.QPen(QtGui.QColor(c["strong"]), 1, Qt.PenStyle.DashLine))
            paint.setBrush(Qt.BrushStyle.NoBrush)
            paint.drawRoundedRect(self.rect().adjusted(5, 5, -5, -5), 6, 6)
        center = QtCore.QPoint(21, 10 + self.fontMetrics().height() // 2)
        paint.setPen(QtGui.QPen(QtGui.QColor(edge), 2))
        paint.setBrush(QtGui.QColor(bg))
        paint.drawEllipse(center, 8, 8)
        if selected:
            paint.setBrush(QtGui.QColor(readable(c["accent"], bg, c["strong"], 4.5)))
            paint.setPen(Qt.PenStyle.NoPen)
            paint.drawEllipse(center, 5, 5)
        paint.end()


def mark_actions(dialog):
    """The keyboard default may deliberately be Cancel. Emphasize by role."""
    for box in dialog.findChildren(QtWidgets.QDialogButtonBox):
        for button in box.buttons():
            primary = box.buttonRole(button) in (box.ButtonRole.AcceptRole, box.ButtonRole.ApplyRole,
                                                  box.ButtonRole.YesRole)
            if button.property("primary") != primary:
                button.setProperty("primary", primary)
                button.style().unpolish(button)
                button.style().polish(button)


class Dressed:
    """Mixed into a Qt dialog class: dressed just before it is first shown."""
    title_bar = None

    def event(self, event):
        if event.type() == QtCore.QEvent.Type.Polish:
            self.dress()
        elif event.type() == QtCore.QEvent.Type.Show:
            mark_actions(self)
        elif event.type() == QtCore.QEvent.Type.Resize and self.title_bar:
            self.title_bar.setGeometry(1, 1, self.width() - 2, DialogBar.HEIGHT)
        return super().event(event)

    def dress(self):
        self.setPalette(qt_palette(self.palette(), Look.of(QtWidgets.QApplication.instance()).current))
        if not sys.platform.startswith('linux') or self.title_bar:
            return
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)
        # Beside the layout, not in it: a message box builds its layout again and again.
        self.title_bar = DialogBar(self)
        self.setContentsMargins(1, DialogBar.HEIGHT + 1, 1, 1)
        self.title_bar.show()


class Dialog(Dressed, QtWidgets.QDialog):
    def dress(self):
        super().dress()
        self.setSizeGripEnabled(True)


class MessageBox(Dressed, QtWidgets.QMessageBox):
    """Also has Qt's one-line calls: information, warning, critical, question."""

    def dress(self):
        super().dress()
        # The system's icons have their own colours and style.
        sign = {self.Icon.Question: '?', self.Icon.Information: 'i', self.Icon.Warning: '!', self.Icon.Critical: '!'}.get(self.icon())
        if not sign:
            return
        c = dict(zip(KEYS, Look.of(QtWidgets.QApplication.instance()).current))
        color = c['accent'] if sign in '?i' else '#b45309' if self.icon() == self.Icon.Warning else '#c62828'
        scale = self.devicePixelRatioF()
        picture = QtGui.QPixmap(round(40 * scale), round(40 * scale))
        picture.setDevicePixelRatio(scale)
        picture.fill(Qt.GlobalColor.transparent)
        paint = QtGui.QPainter(picture)
        paint.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        paint.setPen(Qt.PenStyle.NoPen)
        paint.setBrush(QtGui.QColor(color))
        paint.drawEllipse(2, 2, 36, 36)
        font = QtGui.QFont(self.font())
        font.setPixelSize(23)
        font.setBold(True)
        paint.setFont(font)
        paint.setPen(QtGui.QColor(c['on_accent'] if sign in '?i' else '#ffffff'))
        paint.drawText(QtCore.QRect(0, 0, 40, 40), Qt.AlignmentFlag.AlignCenter, sign)
        paint.end()
        self.setIconPixmap(picture)

    @classmethod
    def _ask(cls, icon, parent, title, text, buttons, default):
        if default and not buttons & default:  # Qt's older way to ask, which the window library uses: two single buttons
            buttons, default = buttons | default, buttons
        box = cls(icon, title, text, buttons, parent)
        if default:
            box.setDefaultButton(default)
        return QtWidgets.QMessageBox.StandardButton(box.exec())

    @classmethod
    def information(cls, parent, title, text, buttons=QtWidgets.QMessageBox.StandardButton.Ok, default=None):
        return cls._ask(cls.Icon.Information, parent, title, text, buttons, default)

    @classmethod
    def warning(cls, parent, title, text, buttons=QtWidgets.QMessageBox.StandardButton.Ok, default=None):
        return cls._ask(cls.Icon.Warning, parent, title, text, buttons, default)

    @classmethod
    def critical(cls, parent, title, text, buttons=QtWidgets.QMessageBox.StandardButton.Ok, default=None):
        return cls._ask(cls.Icon.Critical, parent, title, text, buttons, default)

    @classmethod
    def question(cls, parent, title, text, buttons=QtWidgets.QMessageBox.StandardButton.Yes
                 | QtWidgets.QMessageBox.StandardButton.No, default=None):
        return cls._ask(cls.Icon.Question, parent, title, text, buttons, default)


class FileDialog(Dressed, QtWidgets.QFileDialog):
    def dress(self):
        """Words instead of Qt's small icons, and only the buttons people need."""
        super().dress()
        def part(kind, name):
            return self.findChild(kind, name)
        for name, text in (('backButton', 'Back'), ('toParentButton', 'Up'), ('newFolderButton', 'New folder…')):
            button = part(QtWidgets.QToolButton, name)
            if button:
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
                button.setText(text)
                button.setMinimumSize(0, 0)
                button.setMaximumSize(16777215, 16777215)
        for name in ('forwardButton', 'listModeButton', 'detailModeButton'):
            button = part(QtWidgets.QToolButton, name)
            if button:
                button.hide()
        new = part(QtWidgets.QToolButton, 'newFolderButton')
        if new:
            new.clicked.disconnect()
            new.clicked.connect(self.new_folder)
        if self.testOption(self.Option.ShowDirsOnly):
            tree = part(QtWidgets.QTreeView, 'treeView')
            if tree:
                self.setViewMode(self.ViewMode.Detail)
                for column in (1, 2):  # size and type say nothing about a folder
                    tree.setColumnHidden(column, True)
                tree.header().setStretchLastSection(False)
                tree.header().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
                tree.header().setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
            for kind, name in ((QtWidgets.QLabel, 'fileTypeLabel'), (QtWidgets.QComboBox, 'fileTypeCombo')):
                if part(kind, name):
                    part(kind, name).hide()
            label = part(QtWidgets.QLabel, 'fileNameLabel')
            if label:
                self.setLabelText(self.DialogLabel.FileName, 'Folder:')
            self.offer_hidden(part(QtWidgets.QGridLayout, 'gridLayout'), part(QtWidgets.QLineEdit, 'fileNameEdit'))
        self.resize(max(self.width(), 760), max(self.height(), 480))

    def offer_hidden(self, grid, typed):
        """Folders whose name starts with a dot: shown after a tick, or as soon as such a path is typed."""
        if grid is None or self.findChild(QtWidgets.QCheckBox, 'showHidden'):
            return
        tick = QtWidgets.QCheckBox('Show hidden folders')
        tick.setObjectName('showHidden')
        tick.setToolTip('Folders whose name starts with a dot, such as .config')
        plain = self.filter()
        tick.toggled.connect(lambda on: self.setFilter(plain | QtCore.QDir.Filter.Hidden if on else plain))
        grid.addWidget(tick, 3, 1)
        if typed:
            def check():  # Qt knows only folders it has listed already; a pasted path would stay refused
                choose = self.findChild(QtWidgets.QDialogButtonBox, 'buttonBox').button(QtWidgets.QDialogButtonBox.StandardButton.Open)
                path = Path(self.directory().absolutePath()) / Path(typed.text().strip()).expanduser()
                if choose and typed.text().strip() and path.is_dir():
                    choose.setEnabled(True)

            def changed(text):
                if re.search(r'(^|[/\\])\.[^./\\]', text):
                    tick.setChecked(True)
                for wait in (0, 150, 600):  # Qt judges again when the list has loaded
                    QtCore.QTimer.singleShot(wait, check)
            typed.textChanged.connect(changed)

    def new_folder(self):
        """Asks for the name first, in a window of its own, then opens the new folder."""
        box = Dialog(self)
        box.setWindowTitle('New folder')
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        place = QtWidgets.QLabel(f'Name of the new folder in {self.directory().dirName() or self.directory().path()}:')
        place.setTextFormat(Qt.TextFormat.PlainText)
        name, wrong = QtWidgets.QLineEdit(), QtWidgets.QLabel()
        name.setPlaceholderText('For example helloworldapp')
        name.setMinimumWidth(380)
        name.setAccessibleName('Name of the new folder')
        wrong.setWordWrap(True)
        wrong.hide()
        kind = QtWidgets.QDialogButtonBox.StandardButton
        buttons = QtWidgets.QDialogButtonBox(kind.Ok | kind.Cancel)
        ok = buttons.button(kind.Ok)
        ok.setText('Create')
        ok.setEnabled(False)
        for widget in (place, name, wrong, buttons):
            layout.addWidget(widget)

        def create():
            text = name.text().strip()
            path = Path(self.directory().absolutePath()) / text
            problem = ''
            if text in ('', '.', '..') or any(c in text for c in '/\\'):
                problem = 'Use a plain name, without / or \\.'
            else:
                try:
                    path.mkdir()
                except FileExistsError:
                    problem = 'This name is already used here. Choose another one.'
                except OSError as error:
                    problem = f'The folder could not be created: {error.strerror or error}.'
            if problem:
                wrong.setText(problem)
                wrong.show()
                name.setFocus()
                return
            self.setDirectory(str(path))
            box.accept()

        name.textChanged.connect(lambda text: (ok.setEnabled(bool(text.strip())), wrong.hide()))
        buttons.accepted.connect(create)
        buttons.rejected.connect(box.reject)
        name.setFocus()
        box.exec()

    @classmethod
    def getExistingDirectory(cls, parent=None, title='', folder=''):
        box = cls(parent, title, folder)
        box.setFileMode(cls.FileMode.Directory)
        box.setOption(cls.Option.ShowDirsOnly)
        return box.folder() if box.exec() else ''

    def folder(self):
        """What the field says. While a path is typed Qt selects its first parts, and would give back one of them."""
        field = self.findChild(QtWidgets.QLineEdit, 'fileNameEdit')
        text = field.text().strip() if field else ''
        typed = Path(self.directory().absolutePath()) / Path(text).expanduser()
        return str(typed) if text and typed.is_dir() else self.selectedFiles()[0]

    @classmethod
    def getSaveFileName(cls, parent=None, title='', path=''):
        box = cls(parent, title, str(Path(path).parent) if path else '')
        box.setAcceptMode(cls.AcceptMode.AcceptSave)
        if path:
            box.selectFile(Path(path).name)
        return (box.selectedFiles()[0], '') if box.exec() else ('', '')


class Theme(QtCore.QObject):
    changed = QtCore.Signal()

    def __init__(self, window, dialog):
        super().__init__(window)
        self.window, self.dialog = window, dialog
        self.bar = window.menuBar()
        self.look = Look.of(QtWidgets.QApplication.instance())
        window.installEventFilter(self)
        self.page = window.webview.page()
        self.changed.connect(self.read)
        self.page.loadFinished.connect(self.read)
        if window.windowFlags() & Qt.WindowType.FramelessWindowHint:
            self.install_frame()
        # Only this window: an app-wide palette would change what "Follow system" means for the page.
        window.setPalette(qt_palette(window.palette(), self.current))
        self.read()

    @property
    def current(self):
        return self.look.current

    @QtCore.Slot()
    def read(self):
        self.page.runJavaScript(READ_COLORS, 0, self.apply)

    def apply(self, value):
        c = colors(value)
        if c and c != self.current:
            self.look.use(c)
            self.look.save()
            self.window.setPalette(qt_palette(self.window.palette(), c))

    def install_frame(self):
        """Menus and window buttons lie on the page's own top bar, so one bar holds both. They stay
        native: they work before the page is there and when it fails. The page leaves room for them."""
        self.bar.setParent(None)  # leaves the window's layout, which keeps no row for it
        self.bar.setParent(self.window)
        self.controls = controls = QtWidgets.QWidget(self.window)
        controls.setObjectName('windowButtons')
        controls.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        layout = QtWidgets.QHBoxLayout(controls)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for title, symbol, action in [('Minimize', '−', self.window.showMinimized),
                                      ('Maximize', '□', self.toggle), ('Close', '×', self.window.close)]:
            button = QtWidgets.QToolButton(controls)
            button.setFixedWidth(40)
            button.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Expanding)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.setText(symbol)
            button.setAccessibleName(title)
            button.setToolTip(title)
            button.clicked.connect(action)
            layout.addWidget(button)
            if title == 'Maximize':
                self.max_button = button
            if title == 'Close':
                button.setObjectName('closeWindow')
        self.bar.show()
        controls.show()
        self.web = self.window.webview
        self.script = None
        self.window.windowTitleChanged.connect(self.tell_page)
        self.page.zoomFactorChanged.connect(self.layout_frame) if hasattr(self.page, 'zoomFactorChanged') else None
        self.page.loadFinished.connect(self.tell_page)
        self.grips = {}
        edge, cursor = Qt.Edge, Qt.CursorShape
        for side, shape in (
            (edge.TopEdge, cursor.SizeVerCursor), (edge.BottomEdge, cursor.SizeVerCursor),
            (edge.LeftEdge, cursor.SizeHorCursor), (edge.RightEdge, cursor.SizeHorCursor),
            (edge.TopEdge | edge.LeftEdge, cursor.SizeFDiagCursor),
            (edge.BottomEdge | edge.RightEdge, cursor.SizeFDiagCursor),
            (edge.TopEdge | edge.RightEdge, cursor.SizeBDiagCursor),
            (edge.BottomEdge | edge.LeftEdge, cursor.SizeBDiagCursor),
        ):
            grip = QtWidgets.QWidget(self.window)
            grip.setCursor(shape)
            self.grips[grip] = side
            grip.installEventFilter(self)
        self.bar.installEventFilter(self)
        self.web.installEventFilter(self)
        self.watch_page()
        self.state()
        self.layout_frame()

    def toggle(self):
        if self.window.isMaximized():
            self.window.showNormal()
        else:
            self.window.showMaximized()

    def move(self):
        return self.window.windowHandle().startSystemMove()

    def state(self):
        full = self.window.isMaximized() or self.window.isFullScreen()
        self.margin = 0 if full else 5
        self.window.setContentsMargins(*([self.margin] * 4))
        name = 'Restore' if full else 'Maximize'
        self.max_button.setToolTip(name)
        self.max_button.setAccessibleName(name)
        self.max_button.setText('❐' if full else '□')

        self.layout_frame()

    bar_size = None
    BAR, LOGO = 44, 44  # CSS pixels: the height of the page's top bar, and where the logo ends

    def layout_frame(self):
        zoom = self.web.zoomFactor()
        height, start = round(self.BAR * zoom), round(self.LOGO * zoom)
        left, top = self.margin, self.margin
        menus, buttons = self.bar.sizeHint().width(), self.controls.sizeHint().width()
        # The page needs 300px for its own buttons. Without that much room the menus fold into one button.
        if self.window.width() < start + menus + buttons + 300 * zoom:
            menus = 34
        more = self.bar.findChild(QtWidgets.QToolButton, 'qt_menubar_ext_button')
        if more and more.text() != '☰':
            more.setIcon(QtGui.QIcon())
            more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            more.setText('☰')
            more.setAccessibleName('Menu')
        inner = self.bar.sizeHint().height()
        self.bar_size = QtCore.QSize(menus, inner)
        self.bar.setGeometry(left + start, top + (height - inner) // 2, menus, inner)
        self.controls.setGeometry(self.window.width() - self.margin - buttons, top, buttons, height)
        self.bar.raise_()
        self.controls.raise_()
        self.room = (round(menus / zoom), round(buttons / zoom))
        self.tell_page()
        w, h = self.window.width(), self.window.height()
        e = Qt.Edge
        for grip, side in self.grips.items():
            vertical = side & (e.LeftEdge | e.RightEdge)
            horizontal = side & (e.TopEdge | e.BottomEdge)
            size = 9 if vertical and horizontal else self.margin
            grip.setGeometry(w - size if side & e.RightEdge else 0,
                             h - size if side & e.BottomEdge else 0,
                             size if vertical else w, size if horizontal else h)
            grip.setVisible(bool(self.margin))
            grip.raise_()

    def tell_page(self, *_):
        """The room to leave for the menus and buttons, now and on every later load."""
        title = self.window.windowTitle()
        name = '' if title == 'WingsDesk' else title
        code = ("(() => { const e = document.documentElement; if (!e || !/^http/.test(location.protocol)) return;"
                "e.classList.add('window-bar'); e.style.setProperty('--menus-width', '%dpx');"
                "e.style.setProperty('--buttons-width', '%dpx'); e.style.setProperty('--window-name', %s); })()"
                % (*self.room, json.dumps(json.dumps(name, ensure_ascii=False))))  # CSS knows no \\u2013
        if code == getattr(self, 'told', None) and self.script:
            self.page.runJavaScript(code, 0)
            return
        self.told = code
        scripts = self.page.scripts()
        if self.script:
            scripts.remove(self.script)
        from qtpy.QtWebEngineCore import QWebEngineScript
        self.script = QWebEngineScript()
        self.script.setName('window-bar')
        self.script.setSourceCode(code)
        self.script.setInjectionPoint(self.script.InjectionPoint.DocumentCreation)
        self.script.setWorldId(self.script.ScriptWorldId.ApplicationWorld)
        self.script.setRunsOnSubFrames(False)
        scripts.insert(self.script)
        self.page.runJavaScript(code, 0)

    def watch_page(self):
        """Mouse presses go to a child that the web view makes, and may make again."""
        target = self.web.focusProxy()
        if target and target is not getattr(self, 'target', None):
            self.target = target
            target.installEventFilter(self)

    def page_press(self, event, double):
        """An empty part of the page's top bar moves the window, like a title bar. Only the page knows what is empty."""
        zoom, spot = self.web.zoomFactor(), event.position()
        if spot.y() >= self.BAR * zoom:
            return
        ask = ("(() => { const e = document.elementFromPoint(%f, %f); return !!e && !document.querySelector('dialog[open]')"
               " && !!e.closest('#app > header') && !e.closest('button, a, input, [tabindex]'); })()"
               % (spot.x() / zoom, spot.y() / zoom))

        def answer(empty):
            if empty is not True:
                return
            if double:
                self.toggle()
            elif QtWidgets.QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
                self.move()
        self.page.runJavaScript(ask, 0, answer)

    def eventFilter(self, obj, event):
        kind = event.type()
        E = QtCore.QEvent.Type
        if not hasattr(self, "grips"):
            return False
        if obj is self.web and kind in (E.ChildAdded, E.ChildPolished):
            QtCore.QTimer.singleShot(0, self.watch_page)
        elif kind == E.Resize and obj is self.window:
            self.layout_frame()
        elif kind == E.Resize and obj is self.bar and event.size() != self.bar_size:
            # Qt stretches a menu bar over the whole window after a style change. It would cover the page's buttons.
            QtCore.QTimer.singleShot(0, self.layout_frame)
        elif obj is self.window and kind == E.WindowStateChange:
            self.state()
        elif (kind == E.ShortcutOverride and obj is getattr(self, 'target', None) and event.key() == Qt.Key.Key_K
              and event.modifiers() == Qt.KeyboardModifier.ControlModifier):
            # In a text field the web view takes Ctrl+K on Linux and deletes the rest of the line. It opens Quick actions.
            event.ignore()
            return True
        elif kind in (E.MouseButtonPress, E.MouseButtonDblClick) and event.button() == Qt.MouseButton.LeftButton:
            if obj is getattr(self, 'target', None):
                self.page_press(event, kind == E.MouseButtonDblClick)
                return False
            if obj in self.grips:
                return self.window.windowHandle().startSystemResize(self.grips[obj])
            if obj is self.bar and not self.bar.actionAt(event.position().toPoint()):
                if kind == E.MouseButtonDblClick:
                    self.toggle()
                    return True
                return self.move()
        return False
