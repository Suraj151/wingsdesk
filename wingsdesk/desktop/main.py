"""WingsDesk desktop. Native chat window and local MCP services."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import os
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time

from wingsdesk import former_name, paths
from wingsdesk.server.config import apply_cli_overrides, load_config

ROOT = Path(__file__).resolve().parents[2]
os.environ.setdefault("QT_API", "pyside6")


log = logging.getLogger("wingsdesk.desktop")


from wingsdesk.desktop import APP_ID
from wingsdesk.desktop.rooms import Conflict, StartupError, managed_pid, recover


def code_mark(root=ROOT):
    """Tells one version of the app's files from another."""
    mark = hashlib.sha256()
    for path in [root / "desktop.py", root / "run.py", root / "wrapper.py", root / "static/index.html", *sorted((root / "wingsdesk").rglob("*.py"))]:
        with contextlib.suppress(OSError):
            mark.update(str(path.relative_to(root)).encode() + b"\0" + path.read_bytes())
    return mark.hexdigest()


HOSTING = "hosting"


class Instance:
    """OS releases the lock even after a crash. A second click only requests focus."""

    def __init__(self, directory):
        self.directory = directory
        self.wake = directory / "show-window"
        self.stop = threading.Event()

    def __enter__(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.file = (self.directory / "instance.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except PermissionError:
            self.file.close()
            if os.name != "nt":
                raise
            return None
        except BlockingIOError:
            self.file.close()
            return None
        (self.directory / "running-code").write_text(code_mark(), "utf-8")
        return self

    def show(self):
        """Brings the window that is already open to the front."""
        self.wake.touch()

    def outdated(self):
        """The open window was started before an update. Versions that left no mark are older than this check."""
        try:
            return (self.directory / "running-code").read_text("utf-8") != code_mark()
        except OSError:
            return True

    def restart(self, wait=120, agreed=""):
        """Asks the open window to quit, with its own question about running agents. A new lock when it did, None when it stays.
        `agreed`: HOSTING, if the owner has already said yes to disconnecting teammates."""
        (self.directory / "confirm-quit").write_text(agreed, "utf-8")
        self.wake.touch()
        end = time.monotonic() + wait
        while time.monotonic() < end:
            time.sleep(0.3)
            fresh = Instance(self.directory)
            if fresh.__enter__():
                return fresh
        for name in ("confirm-quit", "show-window"):  # nobody listened: no late quit
            with contextlib.suppress(FileNotFoundError):
                (self.directory / name).unlink()
        return None

    def listen(self, show, confirm_quit=None):
        def watch():
            while not self.stop.wait(0.4):
                try:
                    self.wake.unlink()
                except FileNotFoundError:
                    continue
                try:
                    agreed = (self.directory / "confirm-quit").read_text("utf-8")
                    (self.directory / "confirm-quit").unlink()
                except FileNotFoundError:
                    show()
                else:
                    if confirm_quit:
                        confirm_quit(*[True] * (agreed == HOSTING))
        threading.Thread(target=watch, name="desktop-focus", daemon=True).start()

    def close(self):
        self.stop.set()
        self.file.close()

    def __exit__(self, *_):
        self.close()


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except ConnectionRefusedError:
        return False
    except OSError as exc:
        raise StartupError(f"Cannot check local port {port}: {exc}") from exc


def is_chat(port, data=None, *, expected_tag=None):
    """Compatibility probe, not permission to act. Never follow redirects or use proxies."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        from wingsdesk.desktop.ui import desktop_headers
        conn.request("GET", "/", headers=desktop_headers(port))
        response = conn.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "text/html":
            return False
        page = response.read(1024 * 1024)
        token = re.search(rb'window\.__SESSION_TOKEN__="([0-9a-f]{64})"', page)
        if not token or b'/static/core.js' not in page:
            return False
        tag = response.headers.get("X-WingsDesk-Room")
        if expected_tag is not None and tag != expected_tag:
            return False
        if data is not None and tag:
            expected = hashlib.sha256(token[1] + os.path.normcase(str(data)).encode()).hexdigest()
            if expected != tag:
                raise Conflict(f"Another WingsDesk room is using port {port}. "
                               "Use Running Room opens that chat without changing it. "
                               "Start Separately opens this installation on other ports. "
                               "Separate rooms use terminal approvals. The two histories stay separate.", tag)
        return True
    except (OSError, http.client.HTTPException):
        return False
    finally:
        conn.close()


class Server:
    def __init__(self, config):
        http = config.get("server", {})
        mcp = config.get("mcp", {})
        if http.get("host", "127.0.0.1") not in ("localhost", "127.0.0.1"):
            raise StartupError("Set server.host to 127.0.0.1 for desktop mode.")
        self.port = http.get("port", 8300)
        self.mcp = (mcp.get("http_port", 8200), mcp.get("sse_port", 8201))
        ports = (self.port, *self.mcp)
        if any(type(p) is not int or not 1 <= p <= 65535 for p in ports) or len(set(ports)) != 3:
            raise StartupError("Choose three distinct ports between 1 and 65535.")
        self.url = f"http://127.0.0.1:{self.port}/?desktop=1"
        self.data = (ROOT / http.get("data_dir", "./data")).resolve()
        self.child = None
        self.guest = False
        self.service_pid = None
        self.stopping = threading.Event()
        self.lock = threading.RLock()  # one at a time: starting, stopping, and starting again after a crash
        self.revived = None
        self.gone = threading.Event()  # the app closes; stopping also ends for a restart of the server

    def start(self, timeout=30):
        with self.lock:
            self._start(timeout)

    def _start(self, timeout):
        if listening(self.port):
            if not is_chat(self.port, self.data):
                raise Conflict(f"Port {self.port} is busy. Start separately on other ports or retry after closing the other app.")
            self.check_mcp()
            log.info("Joined existing server on port %d", self.port)
            return
        for port in self.mcp:
            if listening(port):
                raise Conflict(f"MCP port {port} is busy. Start separately on other ports or retry after closing the other app.")
        # run.py prints a session token. Never copy child output to a desktop log.
        self.child = subprocess.Popen(
            [sys.executable, str(ROOT / "run.py")], cwd=ROOT,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        log.info("Started server PID %d on port %d", self.child.pid, self.port)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.child.poll() is not None:
                log.error("Startup failed, exit code %d", self.child.returncode)
                if self.child.returncode == former_name.IN_USE:
                    raise StartupError("Another WingsDesk server is using the same messages and settings. Close the other "
                                       "WingsDesk windows, choose WingsDesk → Quit… there and open the app again.")
                if self.child.returncode == former_name.RENAME_UNFINISHED:
                    raise StartupError("A channel’s new name could not be saved completely, and WingsDesk stops here so that nothing "
                                       "of the channel is lost. Make sure the disk has free space, close other WingsDesk windows and "
                                       "open the app again. Go back or Start fresh is not needed for this.")
                raise StartupError(f"Server exited with code {self.child.returncode}. "
                                   "Choose Go back or Start fresh, or copy the report for someone who helps you.")
            if is_chat(self.port, self.data) and all(listening(p) for p in self.mcp):
                threading.Thread(target=self._monitor, args=(self.child, self.stopping), daemon=True).start()
                return
            time.sleep(0.03)  # a refused probe costs well under a millisecond; the window opens as soon as it can
        raise StartupError("The chat and the agent connections took too long to start. Open WingsDesk again.")

    def _monitor(self, child, stopping):
        """A server that stops by itself is started again: the page is already trying to reconnect. Once a minute at
        most, so a server that can't run is left alone."""
        while not stopping.wait(1):
            code = child.poll()
            if code is None:
                continue
            log.error("Server stopped unexpectedly, exit code %d", code)
            with self.lock:
                if stopping.is_set() or self.child is not child:
                    return
                now = time.monotonic()
                if self.revived is not None and now - self.revived < 60:
                    log.error("It stopped again soon after a new start, so it stays stopped")
                    return
                self.revived = now
                try:
                    self.start()
                except StartupError as exc:
                    log.error("Could not start it again: %s", exc)
            return

    def check_mcp(self):
        for port in self.mcp:
            if not listening(port):
                raise Conflict(f"Chat is running but MCP port {port} is unavailable. "
                               "Wait for the server to finish starting and choose Retry. "
                               "Check the server settings if it stays unavailable.", separate=False)

    def close(self):
        self.stopping.set()
        with self.lock:
            child, self.child = self.child, None
        if child is None or child.poll() is not None:
            return
        log.info("Stopping owned server PID %d", child.pid)
        with contextlib.suppress(ProcessLookupError):
            child.terminate()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=5)


def prepare_video_environment(env, platform):
    # Avoid a Qt WebEngine setenv while worker threads may read the process
    # environment. Use Qt's own default before Qt starts.
    if platform == "linux":
        env.setdefault("LIBVA_MESSAGING_LEVEL", "1")


def enable_page_gc(env=os.environ) -> None:
    """Let the chat page request garbage collection (see static/desktop.js).

    Measured: Qt WebEngine never collected the page's discarded DOM in this app,
    so render memory grew ~1 MB per chat update (1.1 GB -> 0.2 GB after one GC).
    The flag only exposes window.gc() to our own page; nothing else changes.
    """
    flags = env.get("QTWEBENGINE_CHROMIUM_FLAGS", "").split()
    if not any(f.startswith("--js-flags=") for f in flags):
        flags.append("--js-flags=--expose-gc")
    env["QTWEBENGINE_CHROMIUM_FLAGS"] = " ".join(flags)


def ask_restart():
    """The open window still runs the version from before an update: may it be restarted?"""
    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False
    from qtpy import QtWidgets, QtWebEngineWidgets  # noqa: F401 - initialize WebEngine before QApplication
    from wingsdesk.desktop.theme import MessageBox
    from wingsdesk.desktop.ui import widen_dialogs
    global _app  # the window that follows uses the same one
    _app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([APP_ID])
    widen_dialogs(_app)
    box = MessageBox()
    box.setWindowTitle("WingsDesk")
    box.setText("Restart this window for the new version?")
    box.setInformativeText("WingsDesk was updated, but this window was already open and still runs the old version. Your messages stay.")
    again = box.addButton("Restart now", box.ButtonRole.AcceptRole)
    box.addButton("Show it as it is", box.ButtonRole.RejectRole)
    box.setDefaultButton(again)
    box.exec()
    return box.clickedButton() is again


def take_over(directory):
    """The lock of this room. When its window is already open: shows that one and gives None, or restarts it after an update."""
    lock = Instance(directory)
    if lock.__enter__():
        return lock
    if lock.outdated() and ask_restart():
        fresh = lock.restart()
        if fresh:
            return fresh
    lock.show()
    return None


def launch(server, *, services=False):
    enable_page_gc()
    instance = take_over(server.data / ".desktop")
    if not instance:
        return
    with contextlib.closing(instance):
        from concurrent.futures import ThreadPoolExecutor
        with contextlib.ExitStack() as cleanup:
            directory = server.data / ".desktop"
            handler = RotatingFileHandler(directory / "lifecycle.log", maxBytes=256000, backupCount=1)
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            log.setLevel(logging.INFO)
            log.addHandler(handler)
            cleanup.callback(handler.close)
            cleanup.callback(log.removeHandler, handler)
            cleanup.callback(server.close)
            if services:
                if server.port != 8300 or server.mcp != (8200, 8201) or server.data != paths.current(ROOT).data.resolve():
                    raise StartupError("User services are only available for the default room.")
                helper = former_name.service_helper()
                subprocess.run([str(helper), "start"], cwd=ROOT, check=True, timeout=45,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            # Start the local service while loading the window modules on the main
            # thread. Join before cleanup even when a module fails to import.
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="desktop-start") as pool:
                startup = pool.submit(server.start)
                import webview
                from wingsdesk.desktop import ui as desktop_ui
                try:
                    startup.result()
                except Conflict as exc:
                    conflict = exc
                    while True:
                        answer = recover(server, conflict)
                        if not answer:
                            return
                        if answer is True:
                            break
                        try:
                            server.start()
                            break
                        except Conflict as changed:
                            conflict = changed
            if server.child is None:
                server.service_pid = managed_pid(server.port)
            if server.guest:
                directory = directory / f"attached-{server.port}"
                directory.mkdir(mode=0o700, exist_ok=True)
            # Install native request headers before navigating to the chat.
            def blank_window(title, url, **kwargs):
                if sys.platform.startswith("linux"):
                    kwargs.update(frameless=True, easy_drag=False)
                return webview.create_window(title, html="<p>Opening WingsDesk…</p>", **kwargs)

            ui = desktop_ui.build(blank_window, server.url, server.data)
            ui.owns_server = server.child is not None
            ui.room_server = server
            cleanup.callback(ui.stop)

            def ready():
                ui.start()
                from wingsdesk.desktop import actions as desktop_actions
                desktop_actions.install(ui)
                instance.listen(ui.show, ui.confirm_quit)
                if not server.guest:
                    from wingsdesk.desktop.repair import keep_good_start
                    threading.Thread(target=keep_good_start, args=(server, server.gone), name="restore-point", daemon=True).start()

            cleanup.callback(server.gone.set)
            webview.start(ready, gui="qt", private_mode=False,
                          storage_path=str(directory / "webview"), icon=str(ROOT / "static/wingsdesk.png"))


def normalize_room_env():
    """Anchor CLI overrides before starting a child with a different cwd."""
    for key in ("WINGSDESK_DATA_DIR", "WINGSDESK_UPLOAD_DIR"):
        if os.environ.get(key):
            os.environ[key] = str(Path(os.environ[key]).resolve())


def ensure_tools(desktop_tools, run=subprocess.run, required=None) -> None:
    """Check the agent tools on every launch; repair through first-run setup if one is gone.

    Cheap when everything is present (a JSON read and three stat calls). When a tool is
    missing, setup asks before installing and reports a clear error if it cannot.
    """
    if os.environ.get("WINGSDESK_SKIP_TOOL_CHECK") == "1":
        return
    if required is None:
        from wingsdesk.desktop.deps import NAMES as required  # no tmux on Windows
    found = desktop_tools()
    if all(name in found for name in required):
        return
    status = run([sys.executable, "-m", "wingsdesk.desktop.first_run"], cwd=ROOT).returncode
    found = desktop_tools()
    missing = [name for name in required if name not in found]
    if status or missing:
        raise StartupError("Required tools are not ready: " + (", ".join(missing) or "setup was cancelled") +
                           ". Reopen WingsDesk to retry setup, or run install_desktop.py again.")


def main():
    prepare_video_environment(os.environ, sys.platform)
    from wingsdesk.server.config import desktop_tools
    desktop_tools()
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("port", "mcp-http-port", "mcp-sse-port"):
        parser.add_argument("--" + arg, type=int)
    parser.add_argument("--data-dir")
    parser.add_argument("--upload-dir")
    parser.add_argument("--user-services", action="store_true", help="Start the existing user services")
    parser.add_argument("--check", action="store_true", help="Check imports and config without starting anything")
    parser.add_argument("--new-window", action="store_true", help="Choose a project for a separate window")
    args = parser.parse_args()
    sys.argv[0] = APP_ID  # pywebview names its windows after it
    if args.new_window and not args.check:
        from qtpy.QtWidgets import QApplication
        from wingsdesk.desktop.workspaces import show_workspaces
        app = QApplication.instance() or QApplication([APP_ID])
        app.setApplicationDisplayName("WingsDesk")
        show_workspaces(None, None)
        return 0
    try:
        apply_cli_overrides()
        normalize_room_env()
        if not args.check:
            from wingsdesk.desktop import install_app
            if install_app.settle(ROOT):
                os.execv(sys.executable, [sys.executable, str(ROOT / "desktop.py"), *sys.argv[1:]])
            ensure_tools(desktop_tools)  # before reading config: repair can change the room marker
        if not args.check:
            former_name.own_folders()
            former_name.move_state()  # before reading config: the agents' folder is named there
            paths.ready(ROOT)
        server = Server(load_config(ROOT))
        if args.check:
            import webview
            from wingsdesk.desktop import ui as desktop_ui
            from wingsdesk.desktop import actions as desktop_actions
            from wingsdesk.desktop import agents as desktop_agents
            from qtpy import QtWebEngineWidgets
            print("WingsDesk desktop dependencies and configuration OK")
        else:
            if sys.platform.startswith("linux"):
                from wingsdesk.desktop.installer import refresh_linux_shortcut
                with contextlib.suppress(OSError, ValueError, UnicodeError):
                    refresh_linux_shortcut("WingsDesk", ROOT / "static/wingsdesk.png")
            launch(server, services=args.user_services)
        return 0
    except Exception as exc:
        message = f"WingsDesk could not start.\n\n{exc}"
        if isinstance(exc, ImportError):
            message += "\n\nA desktop package is missing. Run install_desktop.py again to repair it."
        if sys.stderr:
            print(message, file=sys.stderr)
        if not args.check and os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            with contextlib.suppress(Exception):
                from qtpy.QtWidgets import QApplication
                from wingsdesk.desktop.theme import MessageBox
                app = QApplication.instance() or QApplication([APP_ID])
                from wingsdesk.desktop.ui import widen_dialogs
                widen_dialogs(app)
                from wingsdesk.desktop import repair
                try:
                    again = repair.show(None, repair.place(args.data_dir), message)
                except Exception:
                    log.exception("The repair window failed")
                    MessageBox.critical(None, "WingsDesk", message)
                else:
                    if again:
                        repair.open_again()
        return 1


if __name__ == "__main__":
    sys.exit(main())
