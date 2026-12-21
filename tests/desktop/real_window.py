"""Runs the real WingsDesk window on a hidden screen and uses it like a person: mouse, keyboard and eyes.

    with Desk() as desk:
        desk.start()
        desk.key("Control_L+k"); desk.type("repair"); desk.key("Return")
        desk.shot("repair")                     # kept if WD_SHOTS=folder is set
        desk.js("document.title")               # through Chromium's debugging port, which only this harness switches on

Everything is the test's own: the screen (Xvnc on a free number, without a network port), the home folder, a copy of the
app's files with its own ports, the tmux server, the tray and stand-ins for claude, codex, the terminal program and the
browser. The programs of the computer's owner can't be reached: the environment is made from nothing. At the end every
process that carries this Desk's mark is stopped and the folder is deleted.
"""
import ctypes
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]

# What the menus hold, in their order; None is a line. menu() compares the height, so a new entry must be added here.
MENUS = {
    "WingsDesk": (98, ["Quick actions…", "Settings…", "Do Not Disturb", None, "Start agent", "Stop agent", "Accounts…", "Terminals…",
                       "New window…", "Tests and runs…", "Server", None, "Quit WingsDesk…"]),
    "View": (172, ["Zoom in", "Zoom out", "Actual size", None, "Reload page"]),
    "Help": (226, ["Guide", "Keyboard shortcuts", None, "Check for updates…", "About WingsDesk", None, "Repair WingsDesk…"]),
}
SUBMENUS = {"Start agent": ["Codex…", "Claude…", "Gemini…"], "Stop agent": ["first"], "Server": ["state", "Restart Server…"]}
ROW, LINE, EDGE = 28, 9, 6  # pixels of an entry, a line and the menu's border


def tools():
    """The folder with the app's own Python and tmux: of this copy, or of the installed app (only read)."""
    for folder in (os.environ.get("WD_TOOLS"), ROOT / ".tools", Path.home() / ".local/share/wingsdesk/.tools"):
        if folder and (Path(folder) / "desktop-qt/bin/python").is_file():
            return Path(folder).resolve()
    return None


def missing():
    """What is needed and isn't here, in words, or ""."""
    if not sys.platform.startswith("linux"):
        return "Linux"
    lacking = [name for name in ("Xvnc", "metacity", "import") if not shutil.which(name)]
    for name in ("libX11.so.6", "libXtst.so.6"):
        try:
            ctypes.CDLL(name)
        except OSError:
            lacking.append(name)
    try:
        import websockets.sync.client  # noqa: F401
    except ImportError:
        lacking.append("the Python package websockets")
    if not tools():
        lacking.append("the app's .tools folder (run install_desktop.py)")
    return ", ".join(lacking)


def free_ports(count):
    held = [socket.socket() for _ in range(count)]
    try:
        for s in held:
            s.bind(("127.0.0.1", 0))
        return [s.getsockname()[1] for s in held]
    finally:
        for s in held:
            s.close()


def until(what, seconds, look, pause=.1):
    """The first true answer of look(), or an error that says what was expected."""
    end = time.monotonic() + seconds
    while True:
        found = look()
        if found:
            return found
        if time.monotonic() > end:
            raise AssertionError(f"Not within {seconds} s: {what() if callable(what) else what}")
        time.sleep(pause)


# --- the screen --------------------------------------------------------------------------------------------------------

class Attributes(ctypes.Structure):
    _fields_ = [(n, ctypes.c_int) for n in ("x", "y", "width", "height", "border", "depth")] + [
        ("visual", ctypes.c_void_p), ("root", ctypes.c_ulong)] + [
        (n, ctypes.c_int) for n in ("klass", "bit_gravity", "win_gravity", "backing_store")] + [
        ("planes", ctypes.c_ulong), ("pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
        ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int), ("all_masks", ctypes.c_long),
        ("your_mask", ctypes.c_long), ("no_propagate", ctypes.c_long), ("override", ctypes.c_int), ("screen", ctypes.c_void_p)]


class ClientMessage(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int), ("display", ctypes.c_void_p),
                ("window", ctypes.c_ulong), ("message", ctypes.c_ulong), ("format", ctypes.c_int), ("data", ctypes.c_long * 5),
                ("room", ctypes.c_long * 24)]


def xlib(display):
    """(library, connection). A window that has just closed is no reason to stop."""
    x = ctypes.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    for name in ("XDefaultRootWindow", "XStringToKeysym", "XkbKeycodeToKeysym", "XInternAtom", "XCreateSimpleWindow",
                 "XGetSelectionOwner"):
        getattr(x, name).restype = ctypes.c_ulong
    xlib.handler = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)(lambda *_: 0)
    x.XSetErrorHandler(xlib.handler)
    d = x.XOpenDisplay(display.encode())
    if not d:
        raise RuntimeError(f"No connection to the hidden screen {display}")
    return x, ctypes.c_void_p(d)


class Window:
    def __init__(self, number, title, box, popup):
        self.number, self.title, self.popup = number, title, popup
        self.x, self.y, self.width, self.height = box

    def __repr__(self):
        return f"<{self.title!r} {self.width}x{self.height}+{self.x}+{self.y}{' popup' if self.popup else ''}>"


class Screen:
    def __init__(self, width, height, folder, env):
        read, write = os.pipe()
        # No network port: the hidden screen listens only on a socket in our own folder.
        with open(folder / "screen.log", "w") as log:
            self.server = subprocess.Popen(
                ["Xvnc", "-displayfd", str(write), "-geometry", f"{width}x{height}", "-depth", "24", "-SecurityTypes", "None",
                 "-rfbport", "-1", "-rfbunixpath", str(folder / "vnc"), "-nolisten", "tcp"],
                env=env, pass_fds=[write], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=log, start_new_session=True)
        os.close(write)
        number = os.read(read, 20).strip() if select.select([read], [], [], 15)[0] else b""
        os.close(read)
        self.programs = [self.server]
        if not number:
            self.stop()
            raise RuntimeError("The hidden screen did not start: " + (folder / "screen.log").read_text()[-800:])
        self.name = ":" + number.decode()
        try:
            self.x, self.d = xlib(self.name)
            self.test = ctypes.CDLL("libXtst.so.6")
            self.root = ctypes.c_ulong(self.x.XDefaultRootWindow(self.d))
            self.env = dict(env, DISPLAY=self.name)
            for command in (["metacity"], [sys.executable, "-B", __file__, "tray", self.name]):
                self.programs.append(subprocess.Popen(command, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                      stderr=subprocess.DEVNULL, start_new_session=True))
            until("the window manager and the tray run", 15, lambda: self.numbers("_NET_SUPPORTING_WM_CHECK")
                  and self.x.XGetSelectionOwner(self.d, ctypes.c_ulong(self.atom("_NET_SYSTEM_TRAY_S0"))))
        except BaseException:
            self.stop()
            raise

    def stop(self):
        for program in reversed(self.programs):
            program.terminate()
            try:
                program.wait(timeout=5)
            except subprocess.TimeoutExpired:
                program.kill()
                program.wait()

    def atom(self, name):
        return self.x.XInternAtom(self.d, name.encode(), 0)

    def property(self, window, name):
        kind, form, count, left, data = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_void_p()
        if self.x.XGetWindowProperty(self.d, ctypes.c_ulong(window), ctypes.c_ulong(self.atom(name)), ctypes.c_long(0),
                                     ctypes.c_long(4096), 0, ctypes.c_ulong(0), *map(ctypes.byref, (kind, form, count, left, data))):
            return 0, b""
        size = count.value * (ctypes.sizeof(ctypes.c_long) if form.value == 32 else form.value // 8)
        value = ctypes.string_at(data, size) if data.value else b""
        if data.value:
            self.x.XFree(data)
        return form.value, value

    def numbers(self, name, window=None):
        form, value = self.property(window or self.root.value, name)
        return list(memoryview(value).cast("L")) if form == 32 else []

    def box(self, window):
        """(x, y, width, height) on the screen, and if it is a popup. None for a window that isn't shown."""
        a, x, y, child = Attributes(), ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
        if not self.x.XGetWindowAttributes(self.d, ctypes.c_ulong(window), ctypes.byref(a)) or a.map_state != 2:
            return None
        self.x.XTranslateCoordinates(self.d, ctypes.c_ulong(window), self.root, 0, 0, *map(ctypes.byref, (x, y, child)))
        return (x.value, y.value, a.width, a.height), bool(a.override)

    def children(self, window):
        root, parent, rows, count = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
        if not self.x.XQueryTree(self.d, ctypes.c_ulong(window), *map(ctypes.byref, (root, parent, rows, count))):
            return []
        found = rows[:count.value]
        if count.value:
            self.x.XFree(rows)
        return found

    def windows(self):
        """Shown windows and open menus, the topmost last."""
        found, managed = [], self.numbers("_NET_CLIENT_LIST_STACKING")
        for number in managed + [n for n in self.children(self.root.value) if n not in managed]:
            seen = self.box(number)
            if seen and self.numbers("_NET_WM_PID", number) and (number in managed or seen[1]) and min(seen[0][2:]) > 5:
                found.append(Window(number, self.property(number, "_NET_WM_NAME")[1].decode("utf-8", "replace").removesuffix(" — WingsDesk"), *seen))
        return found

    def active(self):
        return (self.numbers("_NET_ACTIVE_WINDOW") or [0])[0]

    def move(self, x, y):
        self.test.XTestFakeMotionEvent(self.d, -1, int(x), int(y), ctypes.c_ulong(0))
        self.x.XSync(self.d, 0)
        time.sleep(.06)

    def click(self, x, y, button=1):
        self.move(x - 2, y - 1)  # menus and buttons want to see the mouse arrive
        self.move(x, y)
        for down in (1, 0):
            self.test.XTestFakeButtonEvent(self.d, button, down, ctypes.c_ulong(0))
            self.x.XSync(self.d, 0)
            time.sleep(.05)

    def _press(self, codes):
        for down, order in ((1, codes), (0, codes[::-1])):
            for code in order:
                self.test.XTestFakeKeyEvent(self.d, code, down, ctypes.c_ulong(0))
                self.x.XSync(self.d, 0)
        time.sleep(.03)

    def _code(self, name):
        sym = ctypes.c_ulong(self.x.XStringToKeysym(name.encode())) if len(name) > 1 else ctypes.c_ulong(ord(name))
        code = self.x.XKeysymToKeycode(self.d, sym) & 255
        if not code:
            raise ValueError(f"The hidden screen has no key {name!r}")
        return code, self.x.XkbKeycodeToKeysym(self.d, ctypes.c_ubyte(code), 0, 0) != sym.value

    def key(self, *chords):
        """key("Control_L+k", "Down", "Return")"""
        for chord in chords:
            self._press([self._code(n)[0] for n in (chord.split("+") if len(chord) > 1 else [chord])])

    def type(self, text):
        for char in text:
            code, shift = self._code(char)
            self._press(([self._code("Shift_L")[0]] if shift else []) + [code])

    def pointer_size(self, size):
        """What the desktop does when its scaling changes: other values for programs, nothing for the running ones."""
        subprocess.run(["xrdb", "-merge"], input=f"Xcursor.theme: Yaru\nXcursor.size: {size}\nXft.dpi: {size * 4}\n", text=True,
                       env=self.env, check=True, timeout=10)

    def pointer(self):
        """The width of the picture that the mouse pointer has now."""
        fixes, a, b = ctypes.CDLL("libXfixes.so.3"), ctypes.c_int(), ctypes.c_int()
        fixes.XFixesQueryExtension(self.d, ctypes.byref(a), ctypes.byref(b))
        fixes.XFixesGetCursorImage.restype = ctypes.POINTER(ctypes.c_ushort)
        image = fixes.XFixesGetCursorImage(self.d)  # x, y, width, height, ...
        try:
            return image[2]
        finally:
            self.x.XFree(image)

    def shot(self, path):
        subprocess.run(["import", "-silent", "-window", "root", str(path)], env=self.env, check=True, timeout=30)


def tray(display):
    """A small tray for the hidden screen (X embedding), so the app finds one and its icon can be clicked."""
    x, d = xlib(display)

    def atom(name):
        return x.XInternAtom(d, name.encode(), 0)
    root, size = ctypes.c_ulong(x.XDefaultRootWindow(d)), Attributes()
    x.XGetWindowAttributes(d, root, ctypes.byref(size))
    own = ctypes.c_ulong(x.XCreateSimpleWindow(d, root, size.width - 26, size.height - 26, 24, 24, 0, ctypes.c_ulong(0), ctypes.c_ulong(0x444444)))
    attributes = (ctypes.c_long * 14)()
    ctypes.cast(ctypes.byref(attributes, 88), ctypes.POINTER(ctypes.c_int))[0] = 1  # the window manager leaves it alone
    x.XChangeWindowAttributes(d, own, ctypes.c_ulong(1 << 9), ctypes.byref(attributes))
    x.XMapRaised(d, own)
    selection, opcode = atom("_NET_SYSTEM_TRAY_S0"), atom("_NET_SYSTEM_TRAY_OPCODE")
    x.XSetSelectionOwner(d, ctypes.c_ulong(selection), own, ctypes.c_ulong(0))
    tell = ClientMessage(type=33, window=root.value, message=atom("MANAGER"), format=32)
    tell.data[1], tell.data[2] = selection, own.value
    x.XSendEvent(d, root, 0, ctypes.c_long(1 << 17), ctypes.byref(tell))
    x.XSync(d, 0)
    while True:
        event = ClientMessage()
        x.XNextEvent(d, ctypes.byref(event))
        if event.type == 33 and event.message == opcode and event.data[1] == 0:
            icon = ctypes.c_ulong(event.data[2])
            x.XResizeWindow(d, icon, 24, 24)
            x.XReparentWindow(d, icon, own, 0, 0)
            x.XMapRaised(d, icon)
            x.XRaiseWindow(d, own)
            x.XSync(d, 0)


# --- the app -----------------------------------------------------------------------------------------------------------

AGENT = r'''#!/bin/bash
# A stand-in for an agent: costs nothing, knows nothing. The test writes what it shows and reads what was typed.
# The app shows a terminal only if the program in it has the agent's own name.
[ "$WD_NAMED" ] || WD_NAMED=1 exec -a @name@ /bin/bash "$0" "$@"
here='@here@/agent'
case " $* " in *" mcp "*|*" login "*|*" auth "*|*" --version "*|*" --help "*) echo "@name@ 0.0.0 (stand-in)"; exit 0;; esac
echo "$$ $*" >> "$here/@name@.starts"
shown=
while :; do
    if [ -e "$here/@name@.crash" ]; then echo "fatal: the stand-in stopped"; exit 1; fi
    now=$(cat "$here/@name@.screen" 2>/dev/null)
    if [ "$now" != "$shown" ]; then printf '\033[2J\033[H%s' "$now"; shown=$now; fi
    if read -r -t 0.3 line; then printf '%s\n' "$line" >> "$here/@name@.typed"; fi
done
'''
# Instead of the system's terminal program: the same command in a terminal, without a window.
TERMINAL = r'''#!@python@ -B
import fcntl, os, pty, struct, sys, termios
pid, master = pty.fork()
if not pid:
    os.environ["TERM"] = "xterm-256color"
    os.execvp(sys.argv[2], sys.argv[2:])
fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 100, 0, 0))
with open("@here@/terminal.log", "ab", 0) as log:
    try:
        while data := os.read(master, 65536):
            log.write(data)
    except OSError:
        pass
'''


class Desk:
    def __init__(self, width=1800, height=1100):
        self.size = width, height
        self.seq, self.socket, self.app, self.screen, self.launched = 0, None, None, None, []

    # --- starting and stopping ---
    def __enter__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="wdw-")).resolve()
        self.mark = "WD_REAL_WINDOW=" + uuid.uuid4().hex
        try:
            self._prepare()
        except BaseException:
            self.__exit__()
            raise
        return self

    def _prepare(self):
        self.home, self.folder, self.agent = self.tmp / "home", self.tmp / "app", self.tmp / "agent"
        here, project, run = self.tmp / "bin", self.tmp / "project", self.tmp / "run"
        for folder in (self.home, self.folder, self.agent, here, project, run):
            folder.mkdir(mode=0o700)
        own = tools()
        self.python = own / "desktop-qt/bin/python"
        names = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                               capture_output=True, check=True).stdout.decode().split("\0")
        for name in names:
            if name and name.split("/")[0] not in ("tests", "docs", "qa", ".github", "windows") and (ROOT / name).is_file():
                (self.folder / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT / name, self.folder / name)

        def program(name, text):
            (here / name).write_text(text.replace("@here@", str(self.tmp)).replace("@name@", name).replace("@python@", str(self.python)))
            (here / name).chmod(0o700)
        for name in ("claude", "codex", "gemini"):
            program(name, AGENT)
        program("gnome-terminal", TERMINAL)
        program("xdg-open", "#!/bin/sh\necho \"$@\" >> '@here@/opened'\n")
        usr, usual = own / "tmux/usr", shutil.which("tmux", path="/usr/bin:/bin")
        self.tmux = usr.is_dir() or bool(usual)
        if self.tmux:
            program("tmux", f"#!/bin/sh\nexport LD_LIBRARY_PATH='{usr}/lib/x86_64-linux-gnu'\nexec '{usr}/bin/tmux' -f /dev/null \"$@\"\n"
                    if usr.is_dir() else f"#!/bin/sh\nexec {usual} -f /dev/null \"$@\"\n")
        (self.folder / ".tools").mkdir()
        (self.folder / ".tools/desktop-paths.json").write_text(json.dumps(
            {n: str(here / n) for n in ("tmux", "claude", "codex") if (here / n).exists()}))

        self.port, http, sse, self.debug = free_ports(4)
        self.config = self.folder / "config.toml"
        text = self.config.read_text("utf-8")
        for old, new in (("port = 8300", f"port = {self.port}"), ("http_port = 8200", f"http_port = {http}"),
                         ("sse_port = 8201", f"sse_port = {sse}"), ('cwd = ".."', 'cwd = "../project"')):
            assert old in text, f"config.toml has changed: no {old}"
            text = text.replace(old, new)
        self.config.write_text(text, "utf-8")
        self.url, self.data = f"http://127.0.0.1:{self.port}", self.folder / "data"

        mark, value = self.mark.split("=")
        # Made from nothing, so no key, session or setting of the owner comes along. The proxy that leads nowhere
        # keeps the test off the internet, and the bus that isn't there keeps it off the owner's desktop.
        self.env = {mark: value, "HOME": str(self.home), "PATH": f"{here}:/usr/bin:/bin", "LANG": "C.UTF-8", "USER": "tester",
                    "LOGNAME": "tester", "SHELL": "/bin/sh", "XDG_RUNTIME_DIR": str(run), "TMUX_TMPDIR": str(run),
                    "TMPDIR": str(self.tmp), "DBUS_SESSION_BUS_ADDRESS": f"unix:path={run}/none", "PYTHONDONTWRITEBYTECODE": "1",
                    "http_proxy": "http://127.0.0.1:9", "https_proxy": "http://127.0.0.1:9", "no_proxy": "127.0.0.1,localhost"}
        self.screen = Screen(*self.size, self.tmp, self.env)
        self.app_env = dict(self.env, DISPLAY=self.screen.name, QT_QPA_PLATFORM="xcb", WINGSDESK_SKIP_TOOL_CHECK="1", WINGSDESK_NEARBY="off",
                            QTWEBENGINE_REMOTE_DEBUGGING=str(self.debug), LIBGL_ALWAYS_SOFTWARE="1")
        for name in ("click", "key", "type"):
            setattr(self, name, getattr(self.screen, name))

    def launch(self):
        """The same as a click on the app's icon."""
        with open(self.tmp / "app.log", "ab") as log:
            app = subprocess.Popen([self.python, "-B", "desktop.py"], cwd=self.folder, env=self.app_env,
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        self.launched.append(app)
        return app

    def start(self):
        self.app = self.launch()
        self.ready()
        return self

    def ready(self, seconds=60):
        """The window is there and the chat in it is connected."""
        until("the window opens", seconds, self.main)
        self.wait("typeof ws !== 'undefined' && ws && ws.readyState === 1 && !!document.querySelector('#input')"
                  " && document.readyState === 'complete' && document.documentElement.classList.contains('window-bar')",
                  "the chat is connected", seconds)
        time.sleep(.4)

    def processes(self):
        """{pid: command} of everything that this Desk has started, except the screen's own programs."""
        found, mark = {}, self.mark.encode()
        own = {p.pid for p in (self.screen.programs if self.screen else ())} | {os.getpid()}
        for proc in Path("/proc").iterdir():
            if not proc.name.isdecimal() or int(proc.name) in own:
                continue
            try:
                line = (proc / "cmdline").read_bytes()
                # tmux writes over its environment, so the folder in its command or its place tells it apart.
                if line and (mark in (proc / "environ").read_bytes().split(b"\0") or os.fsencode(self.tmp) in line
                             or (proc / "cwd").resolve().is_relative_to(self.tmp)):
                    found[int(proc.name)] = line.replace(b"\0", b" ").decode("utf-8", "replace").strip()[:200]
            except OSError:
                continue
        return found

    def kill(self, pid):
        """Like a crash. Only for a process of this Desk."""
        if pid not in self.processes():
            raise AssertionError(f"{pid} is not ours")
        os.kill(pid, signal.SIGKILL)

    def server(self):
        """The process number of the chat server, or None."""
        return next((pid for pid, line in self.processes().items() if line.endswith("/run.py")), None)

    def __exit__(self, *_):
        self.forget_page()
        for sig, seconds in ((signal.SIGTERM, 8), (signal.SIGKILL, 5)):
            end = time.monotonic() + seconds
            for pid in self.processes():
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
            while self.processes() and time.monotonic() < end:
                time.sleep(.1)
        for app in self.launched:
            app.wait(timeout=5)
        if self.screen:
            self.screen.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- the page ---
    def forget_page(self):
        if self.socket:
            try:
                self.socket.close()
            except Exception:
                pass
        self.socket = None

    def call(self, method, **params):
        from websockets.sync.client import connect
        for again in (True, False):
            try:
                if not self.socket:
                    with urlopen(f"http://127.0.0.1:{self.debug}/json/list", timeout=5) as r:
                        page = next((t for t in json.load(r) if t["type"] == "page" and t["url"].startswith((self.url, "chrome-error:"))), None)
                    if not page:
                        raise ConnectionError("the chat page isn't open")
                    self.socket = connect(page["webSocketDebuggerUrl"], max_size=None, ping_interval=None, proxy=None).__enter__()
                self.seq += 1
                self.socket.send(json.dumps(dict(id=self.seq, method=method, params=params)))
                while True:
                    answer = json.loads(self.socket.recv(timeout=20))
                    if answer.get("id") == self.seq:
                        break
                if "error" not in answer:
                    return answer["result"]
                problem = answer["error"]
            except Exception as exc:  # the page was loaded again
                problem = exc
            self.forget_page()
            if not again:
                raise ConnectionError(f"{method}: {problem!r}")

    def js(self, expression):
        answer = self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        if "exceptionDetails" in answer:
            raise AssertionError(answer["exceptionDetails"].get("exception", {}).get("description") or answer)
        return answer["result"].get("value")

    def wait(self, expression, what, seconds=15):
        """Until this is true in the page. A page that is loading is asked again."""
        def look():
            try:
                return self.js(expression)
            except (OSError, AssertionError):
                return None
        return until(f"{what} ({expression})", seconds, look)

    def click_page(self, selector, button=1):
        """A real click in the middle of this element, which must be visible and not covered."""
        self.wait(f"!!document.querySelector({json.dumps(selector)})", f"{selector} is in the page")
        spot = self.js("""(() => { const e = document.querySelector(%s); e.scrollIntoView({block: 'nearest'});
            const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
            const top = document.elementFromPoint(x, y);
            return {x, y, zoom: devicePixelRatio, hit: !!top && e.contains(top), over: top && (top.id || top.className)}; })()"""
                       % json.dumps(selector))
        assert spot["hit"], f"{selector} can't be clicked: {spot}"
        x, y = self.page_at()
        self.click(x + spot["x"] * spot["zoom"], y + spot["y"] * spot["zoom"], button)

    def page_at(self):
        """Where the page begins on the screen: inside the window's thin edge."""
        window = self.main()
        edge = round((window.width - self.js("innerWidth * devicePixelRatio")) / 2)
        return window.x + edge, window.y + edge

    # --- windows and menus ---
    def main(self):
        """The app's window, if it is shown."""
        return next((w for w in self.screen.windows() if not w.popup and re.fullmatch(r"WingsDesk( \(\d+ waiting\))?", w.title)
                     and w.width >= 720 and w.height >= 520), None)

    def dialogs(self):
        main = self.main()
        return [w for w in self.screen.windows() if not w.popup and (not main or w.number != main.number)]

    def titles(self):
        return [w.title for w in self.dialogs()]

    def dialog(self, title, seconds=10):
        return until(lambda: f"the window {title!r} opens; open now: {self.titles()}", seconds,
                     lambda: next((w for w in self.dialogs() if w.title == title), None))

    def closed(self, title, seconds=10):
        until(f"the window {title!r} closes", seconds, lambda: title not in self.titles())

    def popups(self):
        return [w for w in self.screen.windows() if w.popup]

    def open_menu(self, name):
        """Clicks a menu's name and returns the open menu."""
        window = self.main()
        edge = 0 if window.width == self.size[0] else 5
        self.click(window.x + edge + MENUS[name][0] - 5, window.y + edge + 22)
        until(f"the menu {name} opens", 5, self.popups)
        time.sleep(.15)
        return self.popups()[-1]

    def menu(self, name, entry, sub=None):
        """Clicks an entry: menu("Help", "About WingsDesk"), menu("WingsDesk", "Server", "Restart Server…")"""
        shown = self.open_menu(name)
        self._choose(shown, MENUS[name][1], entry)
        if sub:
            until(f"{entry} opens", 5, lambda: len(self.popups()) == 2)
            time.sleep(.2)
            self._choose(self.popups()[-1], SUBMENUS[entry], sub)
        until("the menu closes", 5, lambda: not self.popups())

    def _choose(self, shown, entries, entry):
        height = 2 * EDGE + sum(ROW if e else LINE for e in entries)
        assert shown.height == height, f"The menu with {entries} has changed: {shown}, expected height {height}"
        above = entries[:entries.index(entry)]
        self.click(shown.x + 60, shown.y + EDGE + sum(ROW if e else LINE for e in above) + ROW // 2)

    def close(self, title):
        """With the × at the right end of the window's bar."""
        window = self.dialog(title)
        time.sleep(.3)
        self.click(window.x + window.width - 20, window.y + 16)
        self.closed(title)

    def shot(self, name):
        """A picture of the whole screen. Kept in the folder WD_SHOTS, otherwise deleted with the rest."""
        folder = Path(os.environ.get("WD_SHOTS") or self.tmp)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{name}.png"
        self.screen.shot(path)
        return path

    # --- what the app wrote ---
    def log(self):
        try:
            return (self.data / ".desktop/lifecycle.log").read_text("utf-8", "replace")
        except OSError:
            return ""

    def messages(self):
        try:
            lines = (self.data / "wingsdesk_log.jsonl").read_text("utf-8").splitlines()
        except OSError:
            return []
        return [json.loads(line) for line in lines if line.strip()]


if __name__ == "__main__" and sys.argv[1:2] == ["tray"]:
    tray(sys.argv[2])
