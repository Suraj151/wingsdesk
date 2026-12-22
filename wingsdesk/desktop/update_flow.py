"""Replaces the installed version by a newer one, with everything that still uses the old files stopped first.

The steps are the same for `wingsdesk update`, an installer that is run again and the Update now button (update_window.py).
Only `ask` and `say` differ. The new version is downloaded, checked and copied before anything is stopped. Up to that
point, and after every no, nothing has changed. A step that fails puts the version from before back.
Only the standard library here: the installer may run before anything else is there.
"""
import contextlib
from dataclasses import dataclass, field
import http.client
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
import urllib.error

from wingsdesk import former_name, paths, places
from wingsdesk.desktop import install_app as ia, programs, quit_flow, updates
from wingsdesk.desktop.main import HOSTING, Instance
from wingsdesk.desktop.ui import OverviewClient
from wingsdesk.desktop.rooms import managed_pid
from wingsdesk.server.config import CLI_OVERRIDE_FLAGS, load_config

UPDATE = "update"
WHY = ("Running agents use the program files that an update replaces. They could stop in the middle of their work, so they have "
       "to be stopped first.")
START = "Start them again under WingsDesk → Start agent. “Choose session…” there continues the earlier conversation."


class Nothing(ia.InstallError):
    """There is nothing to do."""


class No(ia.InstallError):
    """The owner said no."""


@dataclass
class Room:
    """One data folder with its window, server and agents."""
    data: Path
    port: int
    window: bool = False
    server: bool = False
    hosting: bool = False
    agents: list = field(default_factory=list)   # quit_flow.Check
    base: dict = field(default_factory=dict)     # agent name: claude, codex, …


@dataclass
class Running:
    rooms: list
    programs: list   # None if this computer doesn't say
    outside: list    # programs of this installation that can't be stopped from here

    @property
    def agents(self):
        return [a for room in self.rooms for a in room.agents]

    @property
    def windows(self):
        return [room for room in self.rooms if room.window]

    @property
    def lone_server(self):
        servers = sum(p.kind == "server" for p in self.programs or ())
        return max(servers, sum(room.server for room in self.rooms)) > len(self.windows)

    @property
    def parts(self):
        """What the owner is asked about, to notice what is new later."""
        return {**{a.token: a.state for a in self.agents}, **{str(room.data): "open" for room in self.windows},
                **({"server": "alone"} if self.lone_server else {})}

    @property
    def lines(self):
        known = {"idle": "is idle", "busy": "is working"}
        out = [f"@{a.name} {known.get(a.state, 'may be working')}"
               + (f" ({a.reason})" if a.state != "idle" and a.reason.lower() != "working" else "") for a in self.agents]
        if self.windows:
            count = len(self.windows)
            out.append("The WingsDesk window is open. It closes for the update." if count == 1 else
                       f"{count} WingsDesk windows are open. They close for the update.")
        if self.lone_server:
            out.append("A WingsDesk chat server is running without a window. It stops for the update.")
        if any(room.hosting for room in self.rooms):
            out.append("You host a team channel: your teammates are disconnected until WingsDesk is open again.")
        return out


def alive(directory, name, token):
    """The files of the agent itself, because the list of agents is only kept up to date while the server runs."""
    from wingsdesk.desktop.agents import control_path
    ready = control_path(directory, token)
    return ready.is_file() or ready.with_suffix(".stop").is_file()


class Update:
    def __init__(self, home, *, ask, say, again, scan=programs.running, wait=20, window_wait=120):
        self.home, self.app = home, home / "app"
        self.ask, self.say, self.again, self.scan = ask, say, again, scan
        self.wait, self.window_wait = wait, window_wait
        self.agreed, self.failed = {}, False
        self.stopped, self.closed, self.other_windows = [], False, 0
        self.result = []  # what the owner has to know at the end

    def tell(self, text):
        self.result.append(text)
        self.say(text)

    # -- what is there -----------------------------------------------------------------------------------------------

    @staticmethod
    def _read(folder, name):
        with contextlib.suppress(OSError, UnicodeError):
            return (folder / name).read_text("utf-8").strip()
        return ""

    def revision(self, folder):
        """The match for "<commit>[ with local changes]", or None."""
        revision = (ia._revision(folder) or b"").decode().strip() or self._read(folder, "BUILD_COMMIT")
        return re.fullmatch("([0-9a-f]{40})( with local changes)?", revision)

    def version(self, folder):
        """(what the owner reads, the exact revision or "")"""
        read = lambda name: self._read(folder, name)
        found = self.revision(folder)
        revision = found[0] if found else ""
        return (read("VERSION") or "unknown") + (f" ({revision[:10]}{found[2] or ''})" if found else ""), \
            revision if found and not found[2] else ""

    def room(self, data, port, found, scanned):
        room = Room(data, port, ia.held(data, ".desktop/instance.lock"), ia.held(data))
        flow = self.flow(room)
        try:
            from wingsdesk.desktop.agents import live_instances
            rows = live_instances(data)
        except OSError:
            rows = {}
        room.base = {name: row.get("base", "") for name, row in rows.items()}
        room.agents, room.hosting = flow.assess()
        if not room.server and scanned:  # the list may be from before a power cut: only agents that really run count
            names = {p.agent for p in found if p.kind == "agent"}
            room.agents = [a for a in room.agents if room.base.get(a.name) in names]
        return room

    def flow(self, room):
        return quit_flow.QuitFlow(room.data, OverviewClient(f"http://127.0.0.1:{room.port}"), live=alive, wait=self.wait)

    def look(self, patience=5):
        """What runs now. A program that is just starting or ending gets a moment."""
        end = time.monotonic() + patience
        while (now := self._look()).outside and time.monotonic() < end:
            time.sleep(.5)
        return now

    def _look(self):
        data = paths.current(self.app).data
        try:
            port = load_config(self.app).get("server", {}).get("port", 8300)
        except (OSError, ValueError):
            port = 8300
        found = self.scan(self.app)
        groups = {data.resolve(): []}
        for p in found or ():
            groups.setdefault(Path(p.data).resolve() if p.data else data.resolve(), []).append(p)
        rooms, outside = [], []
        for folder, some in groups.items():
            ports = [p.port for p in some if p.port]
            room = self.room(folder, ports[0] if ports else port, some, found is not None)
            rooms.append(room)
            for base in {p.agent for p in some if p.kind == "agent"}:
                here = [p for p in some if p.kind == "agent" and p.agent == base]
                known = sum(room.base.get(a.name) == base for a in room.agents)
                outside += here[known:]
            outside += [p for p in some if p.kind == "window"][room.window:]
        return Running(rooms, found, outside)

    # -- the questions ----------------------------------------------------------------------------------------------

    def check_version(self, source):
        """Is the other version newer? Raises Nothing or No if the installed one stays."""
        mine, revision = self.version(self.app)
        target = self.version(source) if source else None
        newest, newer, trouble = target[1] if target else "", False, ""
        # Compare what both copies hold now: the installed one may have been edited after the installation.
        same = False
        if target:
            installed, new = ia.fingerprint(self.app), ia.fingerprint(source)
            same = installed is not None and new is not None and installed == new
        if same:
            self.say(f"You already have WingsDesk {mine}: its files are the same. It is installed again to repair it.")
            return
        if target and revision and target[1] == revision:
            self.question(f"Replace your version by {target[0]}?", (
                "It is the same version, but files in your installed copy were changed after the installation, "
                "or could not be read.",
                "Replace it to undo those changes. Your chats and settings stay. The changed copy is kept in "
                "app.previous until the next update."), "Replace", "Keep your version if those changes are wanted.")
            return
        if target and revision and (source / ".git").exists():
            newer = ia._git(source, "merge-base", "--is-ancestor", revision, "HEAD") is not None
        if not newer:
            try:
                newest, newer = updates.release(revision, newest or None)
            except urllib.error.HTTPError:
                trouble = "GitHub does not answer the question which version is newer at the moment."
            except (OSError, http.client.HTTPException) as exc:
                if not target:
                    raise ia.InstallError("GitHub could not be reached. Check the internet connection, then "
                                          f"{self.again}. Nothing was changed.") from exc
                trouble = "GitHub could not be reached to compare the versions."
            except (ValueError, KeyError, TypeError, IndexError, AttributeError):
                trouble = "GitHub gave an answer that can't be read."
        if not target and revision and newest == revision:
            raise Nothing(f"You already have the newest WingsDesk: {mine}. There is nothing to do.")
        there = f"WingsDesk {target[0]}" if target else f"the newest release{f' ({newest[:10]})' if newest else ''}"
        self.say(f"Installed: WingsDesk {mine}. New: {there}.")
        if newer:
            return
        base = target and self.base(self.app)
        if not trouble and base and base == self.base(source):
            self.question(f"Replace your version by {there}?", (
                f"Both are copies of {base[:10]} with changes that are in no commit, and their files differ.",
                "Replace it if the new copy has the work you want. Your chats and settings stay. The version you have now "
                "is kept in app.previous until the next update."), "Replace", "Keep your version if it has work the new copy lacks.")
            return
        why = trouble or ("Your installed version is not part of the releases, for example a development version or one with "
                          "local changes." if revision or not target else "One of the two versions doesn't say exactly which one it is.")
        self.question(f"Replace your version by {there}?", (why, "So it can't be proven that the other one is newer. You could lose "
                      "features that you have now. Your chats and settings stay."), "Replace",
                      "Keep your version if you installed it on purpose.")

    def base(self, folder):
        """The commit a copy with local changes started from, or ""."""
        found = self.revision(folder)
        return found[1] if found and found[2] else ""

    def question(self, text, details, yes, otherwise):
        dialog = quit_flow.Dialog(text, tuple(details), ((UPDATE, yes), (quit_flow.CANCEL, "Cancel")))
        if self.ask(dialog) != UPDATE:
            raise No(f"Nothing was updated. {otherwise}")

    def agree(self, now):
        """Asks about everything that runs, once. Asks again only about agents that are new or have begun to work."""
        if now.outside:
            names = ", ".join(sorted(f"{p.agent or 'a WingsDesk window'} (process {p.pid})" for p in now.outside))
            raise ia.InstallError(f"This is still starting, or can only be ended where it was started: {names}. "
                                  f"Wait a moment, or end it there. Then {self.again}. Nothing was updated.")
        for room in now.rooms:
            if room.server and managed_pid(room.port):
                raise ia.InstallError("The WingsDesk chat server runs as a service of your system. Stop it with "
                                      f"systemctl --user stop {former_name.service_unit('server')}, then {self.again}. Nothing was updated.")
        if any(key not in self.agreed or self.agreed[key] == "idle" and state == "busy" for key, state in now.parts.items()):
            first = not self.agreed
            what = ("Stop these agents and update now?" if len(now.agents) > 1 else "Stop this agent and update now?") if now.agents \
                else "Close WingsDesk and update now?"
            intro = "This is still running:" if first else "Something changed in the meantime. This is running now:"
            self.question(what, (intro, *now.lines), "Stop and update" if now.agents else "Close and update",
                          (WHY + " Let them finish, then " if now.agents else "WingsDesk has to be closed while its files are replaced. When you are ready, ")
                          + self.again + ".")
        self.agreed = {**now.parts, **{key: state for key, state in self.agreed.items() if state != "idle"}}

    # -- stopping ---------------------------------------------------------------------------------------------------

    def stop_agents(self):
        for _ in range(20):
            now = self.look()
            self.agree(now)
            if not now.agents:
                return now
            self.say("Stopping " + ", ".join("@" + a.name for a in now.agents) + " …")
            for room in now.rooms:
                flow = self.flow(room)
                for group, force in (([a for a in room.agents if a.state == "idle"], False), ([a for a in room.agents if a.state != "idle"], True)):
                    result = flow.stop_all(group, force=force)
                    self.stopped += [a.name for a in result.stopped]
                    if result.failed:
                        said = "; ".join(f"@{a.name}: {why}" for a, why in result.failed)
                        raise ia.InstallError(f"Not every agent could be stopped. {said}. Stop it in its terminal "
                                              f"(WingsDesk → Terminals…), then {self.again}. Nothing was updated.")
        raise ia.InstallError(f"Agents are started again and again. Wait until that has ended, then {self.again}. Nothing was updated.")

    def close(self, now, locks):
        """The windows quit the regular way, so their own question about unsaved text decides."""
        for room in now.windows:
            self.say("Closing WingsDesk. If its window asks you something, answer there. "
                     f"This waits up to {self.window_wait} seconds …")
            lock = Instance(room.data / ".desktop").restart(self.window_wait, HOSTING if room.hosting else "")
            if lock is None:
                raise ia.InstallError(f"WingsDesk stayed open. Save your text there, then {self.again}. Nothing was updated.")
            locks.callback(lock.close)
            main = room.data == paths.current(self.app).data.resolve()
            self.closed |= main
            self.other_windows += not main
        left = self.scan(self.app)
        for p in left or ():
            if p.kind == "server":  # its window is gone, for example after a crash
                with contextlib.suppress(OSError):
                    os.kill(p.pid, signal.SIGTERM)
        end = time.monotonic() + self.wait
        while (left := self.scan(self.app)) or any(ia.held(room.data) for room in now.rooms):
            if time.monotonic() > end:
                names = ", ".join(f"{p.agent or p.kind} (process {p.pid})" for p in left or ()) or "the chat server"
                raise ia.InstallError(f"Still running: {names}. End it, then {self.again}. Nothing was updated.")
            time.sleep(.25)

    # -- the whole way ----------------------------------------------------------------------------------------------

    def run(self, source, newest, finish, open_app):
        """Returns whether the new version is installed. Everything the owner has to know is said on the way."""
        done = False
        with former_name.only_server(self.home / "data", wait=0, name=ia.UPDATE_LOCK) as alone:
            if alone is False:
                raise ia.InstallError("Another update is already running. Wait until it has finished.")
            try:
                self.say("Checking which version you have and what is running …")
                self.check_version(source)
                self.agree(self.look())
                with newest() if source is None else contextlib.nullcontext(source) as files:
                    self.say("Checking the new files …")
                    ia.stage(files, self.home)
                    try:
                        text, revision = self.version(self.home / "app.new")
                        if source is None and revision and revision == self.version(self.app)[1]:
                            raise Nothing(f"You already have the newest WingsDesk: {text}. There is nothing to do.")
                        with contextlib.ExitStack() as locks:
                            self.close(self.stop_agents(), locks)
                            self.say(f"Installing WingsDesk {text}. Your chats, settings and uploads stay as they are. "
                                     "This usually takes less than a minute, longer if parts have to be downloaded …")
                            (self.home / ia.UPDATING).touch()
                            ia.swap(self.home)
                    finally:
                        if (self.home / "app.new").exists():
                            ia._recover(self.home)
                places.activate(self.home)
                done = self.complete(finish, text)
            except KeyboardInterrupt:
                self.tell(f"Stopped. Nothing was updated. To try again, {self.again}.")
            except (ia.InstallError, places.RecoveryRequired) as exc:
                self.tell(str(exc))
                self.failed = not isinstance(exc, Nothing)
            finally:
                (self.home / ia.UPDATING).unlink(missing_ok=True)
        if not done and self.closed:
            self.say("WingsDesk opens again with the version you had.")
            open_app(self.app)
        if self.other_windows:
            self.tell("Open your other project windows again: WingsDesk → New window….")
        if self.stopped:
            self.tell("Stopped: " + ", ".join("@" + n for n in sorted(set(self.stopped))) + f". {START}")
        return done

    def complete(self, finish, text):
        """The new version sets itself up. If it can't, the one from before comes back."""
        error = ""
        try:
            code = finish(self.app, bool(self.closed))
        except (KeyboardInterrupt, OSError) as exc:
            code, error = 1, "It was interrupted." if isinstance(exc, KeyboardInterrupt) else str(exc)
        if not code:
            self.tell(f"Updated to WingsDesk {text}. Your chats, settings and uploads are as they were.")
            self.say("WingsDesk opens now." if self.closed else
                     "WingsDesk was closed, so it stays closed. Open it from your apps when you need it.")
            return True
        self.failed = True
        back = ia.roll_back(self.home)
        works = back and ia.starts(self.app)
        self.tell(f"The new version could not be set up. {error}".strip() + " " + (
            f"The version you had is back and works. Check the internet connection, then {self.again}." if works else
            "The version you had is back, but it doesn't start. Download WingsDesk and run its installer to repair it. "
            "Your chats and settings are safe."))
        return False


def clean_environment(env=os.environ):
    """An update started from another project window still means the installation, not that window's folder."""
    for name in (*(env_name for _, env_name in CLI_OVERRIDE_FLAGS), "WINGSDESK_WORKSPACE", "TMUX_TMPDIR"):
        env.pop(name, None)


def open_app(app):
    python = app / ".tools/desktop-qt" / ("Scripts/pythonw.exe" if os.name == "nt" else "bin/python")
    with contextlib.suppress(OSError):
        subprocess.Popen([str(python), str(app / "desktop.py")], cwd=app, start_new_session=os.name != "nt",
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def terminal_ask(yes):
    def ask(dialog):
        print()
        for line in dialog.details:
            print("  " + line)
        if yes:
            print(f"{dialog.text} Yes, because of --yes.", flush=True)
            return UPDATE
        if not sys.stdin or not sys.stdin.isatty():
            print(f"{dialog.text} There is no terminal to answer in, so this counts as no. In a script, add --yes to agree in advance.")
            return quit_flow.CANCEL
        try:
            answer = input(f"{dialog.text} [y/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            answer = ""
        return UPDATE if answer in ("y", "yes") else quit_flow.CANCEL
    return ask


def main(home, source, args):
    clean_environment()
    if args.window:
        from wingsdesk.desktop import update_window
        return update_window.main(home)
    if not args.download:
        again = "run this installation again"
    elif os.name == "nt":
        again = "double-click windows\\Update Desktop.bat again"
    else:
        again = "run `wingsdesk update` again"

    def say(text):
        print("\n" + text, flush=True)

    def finish(app, opened):
        if args.download and not opened:
            os.environ["WINGSDESK_KEEP_CLOSED"] = "1"
        return ia.finish(app).returncode

    talking = sys.stdin is not None and sys.stdin.isatty()
    update = Update(home, ask=terminal_ask(args.yes), say=say, again=again)
    try:
        update.run(None if args.download else Path(source).resolve(), ia.newest, finish,
                   (lambda app: None) if args.no_launch else open_app)
    except ia.InstallError as exc:
        sys.exit(f"\n{exc}")
    if os.name == "nt" and talking and not args.yes:  # a window that was opened with a double-click closes with its program
        input("\nPress Enter to close this window.")
        return 0
    return int(update.failed)
