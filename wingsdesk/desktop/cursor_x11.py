"""Refresh standard Qt window cursors when X11 changes the pointer size.

Qt 6.10's xcb plugin invalidates its cursor cache on Gtk/CursorThemeName,
but a new Xcursor.size alone leaves the old cursor in use. Use the same
system loader on Qt's connection. Never change global desktop resources.
"""
import ctypes as c
import logging

from qtpy import QtCore, QtGui

log = logging.getLogger(__name__)
P, U = c.c_void_p, c.c_uint32
MAP_NOTIFY, PROPERTY_NOTIFY, RESOURCE_MANAGER, CW_CURSOR = 19, 28, 23, 1 << 14
Shape = QtCore.Qt.CursorShape
NAMES = {
    Shape.ArrowCursor: b"left_ptr", Shape.PointingHandCursor: b"pointing_hand",
    Shape.IBeamCursor: b"ibeam", Shape.CrossCursor: b"cross",
    Shape.SizeHorCursor: b"ew-resize", Shape.SizeVerCursor: b"ns-resize",
    Shape.SizeBDiagCursor: b"nesw-resize", Shape.SizeFDiagCursor: b"nwse-resize",
    Shape.SplitHCursor: b"col-resize", Shape.SplitVCursor: b"row-resize",
    Shape.SizeAllCursor: b"size_all", Shape.OpenHandCursor: b"grab",
    Shape.ClosedHandCursor: b"grabbing", Shape.ForbiddenCursor: b"not-allowed",
}


class Screens(c.Structure):
    _fields_ = [("data", P), ("rem", c.c_int), ("index", c.c_int)]


class PropertyNotify(c.Structure):
    # First fields of the public xcb_property_notify_event_t.
    _fields_ = [("response_type", c.c_uint8), ("pad", c.c_uint8), ("sequence", c.c_uint16),
                ("window", U), ("atom", U)]


class X11:
    def __init__(self, app):
        self.conn = P(int(app.nativeInterface().connection()))
        if not self.conn:
            raise RuntimeError("no X11 connection")
        self.x = x = c.CDLL("libxcb.so.1")
        self.lib = lib = c.CDLL("libxcb-cursor.so.0")
        x.xcb_flush.argtypes = [P]
        x.xcb_change_window_attributes.argtypes = [P, U, U, P]
        x.xcb_free_cursor.argtypes = [P, U]
        x.xcb_get_setup.argtypes = [P]
        x.xcb_get_setup.restype = P
        x.xcb_setup_roots_iterator.argtypes = [P]
        x.xcb_setup_roots_iterator.restype = Screens
        self.screen = P(x.xcb_setup_roots_iterator(x.xcb_get_setup(self.conn)).data)
        if not self.screen:
            raise RuntimeError("no X11 screen")
        lib.xcb_cursor_context_new.argtypes = [P, P, c.POINTER(P)]
        lib.xcb_cursor_context_free.argtypes = [P]
        lib.xcb_cursor_context_free.restype = None
        lib.xcb_cursor_load_cursor.argtypes = [P, c.c_char_p]
        lib.xcb_cursor_load_cursor.restype = U
        self.ctx = P()
        self.ids = {}

    def clear(self):
        for cursor in self.ids.values():
            self.x.xcb_free_cursor(self.conn, U(cursor))
        self.ids.clear()
        if self.ctx:
            self.lib.xcb_cursor_context_free(self.ctx)
            self.ctx = P()

    def reload(self):
        self.clear()
        ctx = P()
        if self.lib.xcb_cursor_context_new(self.conn, self.screen, c.byref(ctx)) < 0 or not ctx:
            raise RuntimeError("could not load cursor theme")
        self.ctx = ctx

    def apply(self, window):
        name = NAMES.get(window.cursor().shape())
        if not name or not window.isVisible():
            return
        if name not in self.ids:
            cursor = self.lib.xcb_cursor_load_cursor(self.ctx, name)
            if not cursor:
                raise RuntimeError("could not load cursor")
            self.ids[name] = cursor
        self.x.xcb_change_window_attributes(self.conn, U(int(window.winId())), CW_CURSOR,
                                            c.byref(U(self.ids[name])))
        if self.x.xcb_flush(self.conn) <= 0:
            raise RuntimeError("X11 connection closed")


class Resources(QtCore.QAbstractNativeEventFilter):
    def __init__(self, timer, mapped):
        super().__init__()
        self.timer = timer
        self.mapped = mapped

    def nativeEventFilter(self, kind, message):
        if bytes(kind) == b"xcb_generic_event_t" and int(message):
            address = int(message)
            event = c.c_ubyte.from_address(address).value & 127
            if event == MAP_NOTIFY:
                self.mapped.start()
            if event == PROPERTY_NOTIFY and PropertyNotify.from_address(address).atom == RESOURCE_MANAGER:
                self.timer.start()
        return False


class Watch(QtCore.QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.x = X11(app)
        self.timer = QtCore.QTimer(self, singleShot=True, interval=75)
        self.timer.timeout.connect(self.refresh)
        self.mapped = QtCore.QTimer(self, singleShot=True, interval=0)
        self.mapped.timeout.connect(self.attach)
        self.events = Resources(self.timer, self.mapped)
        self.size = self.read_size()
        app.installNativeEventFilter(self.events)
        app.aboutToQuit.connect(self.stop)

    def read_size(self):
        # A new Xlib connection reads the current resources, unlike Xlib's startup cache.
        x = c.CDLL("libX11.so.6")
        cursor = c.CDLL("libXcursor.so.1")
        x.XOpenDisplay.argtypes = [c.c_char_p]
        x.XCloseDisplay.argtypes = [P]
        cursor.XcursorGetDefaultSize.argtypes = [P]
        x.XOpenDisplay.restype = P
        display = P(x.XOpenDisplay(None))
        if not display:
            raise RuntimeError("cannot read X11 cursor size")
        try:
            return cursor.XcursorGetDefaultSize(display)
        finally:
            x.XCloseDisplay(display)

    def stop(self):
        self.timer.stop()
        self.app.removeNativeEventFilter(self.events)
        self.mapped.stop()
        for window in self.app.allWindows():
            window.removeEventFilter(self)
        self.x.clear()

    def refresh(self):
        try:
            size = self.read_size()
            if size == self.size:
                return
            self.size = size
            self.x.reload()
            self.attach()
        except Exception as exc:
            self.stop()
            log.warning("Using Qt cursors: %s", exc)

    def attach(self):
        if not self.x.ctx:
            return
        try:
            # Filter only QWindows. An application-wide Python QObject filter also
            # wraps WebEngine internals during construction and can recurse.
            for window in self.app.allWindows():
                window.installEventFilter(self)
                self.x.apply(window)
        except Exception as exc:
            self.stop()
            log.warning("Using Qt cursors: %s", exc)

    def eventFilter(self, obj, event):
        if isinstance(obj, QtGui.QWindow) and event.type() in (QtCore.QEvent.CursorChange, QtCore.QEvent.Show):
            try:
                self.x.apply(obj)
            except Exception as exc:
                self.stop()
                log.warning("Using Qt cursors: %s", exc)
        return False


def install(app):
    if app.platformName() == "xcb" and not hasattr(app, "_cursor_watch"):
        try:
            app._cursor_watch = Watch(app)
        except Exception as exc:
            log.warning("Using Qt cursors: %s", exc)
