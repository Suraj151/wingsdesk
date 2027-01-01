"""Native-only agent launch commands. Never exposed through the webview JS API."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

from wingsdesk import former_name, paths
from wingsdesk.server.config import load_config, desktop_tools

ROOT = Path(__file__).resolve().parents[2]
PROVIDERS = ("codex", "claude", "gemini")


def provider_settings(config):
    """Public metadata only. A CLI on PATH does not imply a signed-in session."""
    tools = desktop_tools()
    result = {}
    for name in PROVIDERS:
        cfg = config.get("agents", {}).get(name, {})
        command = cfg.get("command") or name
        result[name] = dict(label=cfg.get("label") or name.capitalize(),
                            color=cfg.get("color") or ("#4285f4" if name == "gemini" else "#888"),
                            installed=bool(tools.get(command) or shutil.which(command)))
    return result


def plan(provider, data_dir, server_url):
    if provider not in PROVIDERS:
        raise ValueError("Unknown agent")
    config = load_config(ROOT)
    cfg = config.get("agents", {}).get(provider)
    if provider == "gemini" and not cfg:
        raise ValueError("Gemini CLI is optional. Install it, sign in and restart with gemini on PATH. "
                         "Use [agents.gemini] in config.local.toml for a custom folder.")
    if not cfg or Path(cfg.get("command", "")).stem.lower() != provider:
        raise ValueError(f"Check the {provider} entry in config.toml.")
    server = config.get("server", {})
    if (ROOT / server.get("data_dir", "./data")).resolve() != data_dir or \
            urlsplit(server_url).port != server.get("port", 8300):
        raise ValueError("Room settings changed. Restart WingsDesk first.")
    folder = (ROOT / cfg.get("cwd", ".")).resolve()
    if not folder.is_dir():
        raise ValueError(f"{provider.capitalize()} can’t start because its folder doesn’t exist:\n{folder}\n\n"
                         f"Create that folder, or write another one as cwd under [agents.{provider}] in\n{paths.current(ROOT).config / 'config.toml'}")
    if not (desktop_tools().get(cfg["command"]) or shutil.which(cfg["command"])):
        raise ValueError(f"{provider} was not found. Install it and sign in, then restart the desktop "
                         "from a terminal where the CLI is on PATH.")
    from wingsdesk.agents.launch_settings import read
    preset = read(data_dir, provider)
    return folder, preset["preset"], preset["nextModel"]


def checked_folder(path):
    if not path.is_absolute() or not path.is_dir():
        raise ValueError("Choose an existing absolute folder.")
    resolved = path.resolve()
    if resolved in (Path.home().resolve(), Path(resolved.anchor)):
        raise ValueError("Choose a specific folder instead of the home or root folder.")
    if resolved != path or any(ord(c) < 32 for c in str(path)):
        raise ValueError("Folder changed or has an unsafe name. Select it again.")
    return resolved


def folder_args(project, additional):
    """Only explicitly approved writes become extra Codex writable roots."""
    writes = [checked_folder(project)] if project is not None else []
    reads = []
    for path, writable in additional:
        path = checked_folder(path)
        if type(writable) is not bool:
            raise ValueError("Invalid folder access.")
        target = writes if writable else reads
        if path not in target:
            target.append(path)
    if any(path == root or root in path.parents for path in reads for root in writes):
        raise ValueError("A read folder is already covered by a writable folder. Review your selections.")
    args = [arg for path in writes for arg in ("--add-dir", str(path))]
    if reads:
        # Provide reference paths to shell tools without expanding the sandbox.
        value = json.dumps([str(path) for path in reads], ensure_ascii=False)
        args.extend(["-c", "shell_environment_policy.set.WINGSDESK_READ_FOLDERS="
                     + json.dumps(value, ensure_ascii=False)])
    return args


def edit_folders(parent, current, project, room):
    from qtpy import QtCore, QtWidgets
    from wingsdesk.desktop.theme import Dialog, FileDialog, MessageBox

    dialog = Dialog(parent)
    dialog.setWindowTitle("Additional folders for Codex")
    dialog.resize(610, 360)
    layout = QtWidgets.QVBoxLayout(dialog)
    help_text = QtWidgets.QLabel(
        "For this launch only. Unchecked folders use existing read access. "
        "Checking Allow edits grants write and delete access, including subfolders. "
        "This list cannot restrict access Codex already has.")
    help_text.setWordWrap(True)
    layout.addWidget(help_text)
    table = QtWidgets.QTableWidget(0, 2)
    table.setHorizontalHeaderLabels(["Folder", "Allow edits"])
    table.horizontalHeader().setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
    table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    layout.addWidget(table)
    checked = QtCore.Qt.CheckState.Checked

    def append(path, writable=False):
        for i in range(table.rowCount()):
            if table.item(i, 0).text() == str(path):
                table.selectRow(i)
                return
        row = table.rowCount()
        table.insertRow(row)
        item = QtWidgets.QTableWidgetItem(str(path))
        item.setToolTip(str(path))
        table.setItem(row, 0, item)
        access = QtWidgets.QTableWidgetItem()
        access.setCheckState(checked if writable else QtCore.Qt.CheckState.Unchecked)
        table.setItem(row, 1, access)
        table.selectRow(row)

    for path, writable in current:
        append(path, writable)

    def add():
        selected = FileDialog.getExistingDirectory(dialog, "Choose an additional folder")
        if selected:
            try:
                path = checked_folder(Path(selected).resolve())
                if path == room or room in path.parents or path == project:
                    raise ValueError("This folder is already writable.")
                append(path)
            except (OSError, ValueError) as exc:
                MessageBox.warning(dialog, "Folder unavailable", str(exc))

    def selection():
        return [(Path(table.item(i, 0).text()), table.item(i, 1).checkState() == checked)
                for i in range(table.rowCount())]

    def accept():
        try:
            folder_args(project, selection())
        except (OSError, ValueError) as exc:
            MessageBox.warning(dialog, "Review folders", str(exc))
            return
        dialog.accept()

    buttons = QtWidgets.QDialogButtonBox()
    role = buttons.ButtonRole.ActionRole
    buttons.addButton("Add folder…", role).clicked.connect(add)
    buttons.addButton("Remove", role).clicked.connect(
        lambda: table.removeRow(table.currentRow()) if table.currentRow() >= 0 else None)
    buttons.addButton("Done", buttons.ButtonRole.AcceptRole).clicked.connect(accept)
    buttons.addButton(buttons.StandardButton.Cancel).clicked.connect(dialog.reject)
    layout.addWidget(buttons)
    return selection() if dialog.exec() else current


def terminal(provider, project=None, additional=(), session=None):
    """(command, flags) for a start. Claude and Codex run in the background: the app's Terminals window shows them."""
    if provider not in PROVIDERS:
        raise ValueError("Unknown agent")
    python = Path(sys.executable)
    if os.name == "nt":
        python = python.with_name("python.exe")
    cmd = [str(python), str(ROOT / "wrapper.py"), provider]
    if provider in ("codex", "claude"):
        cmd.extend(["--desktop-session", session or "new"])
    if project is not None or additional:
        if provider != "codex":
            raise ValueError("Folder selection is available only for Codex.")
        cmd.extend(folder_args(project, additional))
    if os.name == "nt":
        return cmd, subprocess.CREATE_NEW_CONSOLE
    if not (desktop_tools().get("tmux") or shutil.which("tmux")):
        raise ValueError("Run the desktop installer again to repair tmux.")
    # Preserve explicit room overrides when the terminal is started by a separate service.
    from wingsdesk.server.config import CLI_OVERRIDE_FLAGS
    for option, env in CLI_OVERRIDE_FLAGS:
        if os.environ.get(env):
            cmd.extend((option, os.environ[env]))
    if os.environ.get("WINGSDESK_WORKSPACE"):
        preserved = [key + "=" + os.environ[key] for key in ("WINGSDESK_WORKSPACE", "TMUX_TMPDIR")
                     if os.environ.get(key)]
        cmd = ["env", "-u", "TMUX", "-u", "TMUX_PANE", *preserved, *cmd]
    if provider in ("codex", "claude"):
        return [*cmd, "--background"], None
    return in_window(cmd)


def in_window(cmd):
    """(command, flags) that runs `cmd` in a terminal window of its own."""
    if sys.platform == "darwin":
        applescript = ('on run argv\n'
                       'tell application "Terminal"\n'
                       'activate\n'
                       'do script (item 1 of argv)\n'
                       'end tell\n'
                       'end run')
        return ["osascript", "-e", applescript, "cd " + shlex.quote(str(ROOT)) + " && " + shlex.join(cmd)], 0
    for program, flag in (("gnome-terminal", "--"), ("konsole", "-e"),
                          ("xterm", "-e"), ("x-terminal-emulator", "-e")):
        if shutil.which(program):
            return [program, flag, *cmd], 0
    raise ValueError(f"Open a terminal and run {shlex.join(cmd)}")


def live_instances(data_dir):
    """Local registry only. Never send tokens or control paths to the webview."""
    try:
        rows = json.loads((Path(data_dir) / "registry.json").read_text("utf-8"))["instances"]
        return {n: r for n, r in rows.items() if isinstance(r, dict) and r.get("name") == n
                and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", n)
                and re.fullmatch(r"[0-9a-f]{32}", str(r.get("token", "")))}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return {}


def control_path(directory, token):
    import hashlib
    key = hashlib.sha256(("desktop-stop:" + token).encode()).hexdigest()
    return Path(directory) / (".agent-" + key + ".ready")


class StopControl:
    """One local stop request per wrapper registration. Never take a PID from the UI."""
    def __init__(self, directory, get_token):
        self.directory, self.get_token = directory, get_token
        self.path = None

    def requested(self):
        path = control_path(self.directory, self.get_token())
        if path != self.path:
            self.close()
            try:
                path.touch(mode=0o600, exist_ok=False)
                self.path = path
            except OSError:
                return False
        return path.with_suffix(".stop").is_file()

    def close(self):
        if self.path:
            for p in (self.path, self.path.with_suffix(".stop")):
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
            self.path = None


def _room_service(directory, name, expected):
    """Identify a legacy Linux user service only for this room's sole matching agent."""
    if sys.platform != "linux" or name not in ("claude", "codex"):
        return None
    rows = live_instances(directory)
    row = rows.get(name, {})
    if (row.get("base") != name or row.get("token") != expected
            or sum(r.get("base") == name for r in rows.values()) != 1
            or Path(directory).resolve() != paths.current(ROOT).data.resolve()):
        return None
    unit = former_name.service_unit(name)
    try:
        result = subprocess.run(
            ["systemctl", "--user", "show", unit,
             "--property=MainPID,InvocationID,ControlGroup,ActiveState,WorkingDirectory,KillMode"],
            check=True, capture_output=True, text=True, timeout=1)
        props = dict(line.split("=", 1) for line in result.stdout.splitlines())
        pid = int(props["MainPID"])
        group = props["ControlGroup"]
        if (pid < 2 or props["ActiveState"] != "active" or props["KillMode"] != "control-group"
                or props["WorkingDirectory"] != str(ROOT) or not group.endswith("/" + unit)
                or not re.fullmatch("[0-9a-f]{32}", props["InvocationID"])):
            return None
        proc = Path("/proc") / str(pid)
        if proc.stat().st_uid != os.getuid() or (proc / "cwd").resolve() != ROOT:
            return None
        if "0::" + group not in (proc / "cgroup").read_text().splitlines():
            return None
        args = (proc / "cmdline").read_bytes().split(b"\0")
        if (len(args) < 4 or args[1] not in (b"wrapper.py", os.fsencode(ROOT / "wrapper.py"))
                or args[2] != name.encode() or b"--no-restart" not in args
                or any(a.startswith((b"--data-dir", b"--port", b"--config")) for a in args)):
            return None
        return unit, props["InvocationID"], pid
    except (KeyError, ValueError, OSError, subprocess.SubprocessError):
        return None


def _stop_room_service(directory, name, expected, confirm):
    service = _room_service(directory, name, expected)
    if not service:
        return "No verified desktop or background service control. Exit the agent in its original terminal."
    if not confirm():
        return ""
    if (_room_service(directory, name, expected) != service
            or control_path(directory, expected).exists()):
        return "The session changed during confirmation. No stop was sent."
    try:
        subprocess.run(["systemctl", "--user", "--no-block", "stop", service[0]],
                       check=True, capture_output=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return "Could not request a background service stop. Check the agent status before retrying."
    return ""


def request_stop(directory, name, expected, confirm):
    row = live_instances(directory).get(name)
    if not row or row["token"] != expected:
        return "This session changed. Reopen the agent menu."
    ready = control_path(directory, expected)
    if ready.is_symlink():
        return "Invalid session control. No stop was sent."
    if not ready.is_file():
        return _stop_room_service(directory, name, expected, confirm)
    if not confirm():
        return ""
    if live_instances(directory).get(name, {}).get("token") != expected:
        return "The session changed during confirmation. No stop was sent."
    try:
        ready.rename(ready.with_suffix(".stop"))
    except OSError:
        return "Unable to request a stop. Check the agent terminal."
    return ""


def add_stop_menu(menu, ui, start=None):
    from qtpy import QtCore, QtWidgets
    from wingsdesk.desktop.theme import MessageBox

    class StopBridge(QtCore.QObject):
        requested = QtCore.Signal(str, str)
        switching = QtCore.Signal(str, str)
        model = QtCore.Signal(str, str, object)
        compact = QtCore.Signal(str, str, object)
        permissions = QtCore.Signal(str, str, object)
        account = QtCore.Signal(str, object, object)
        terminal = QtCore.Signal(str)
        changes_folder = QtCore.Signal(object)
        start_menu = QtCore.Signal()

        @QtCore.Slot()
        def show_start_menu(self):
            if start and not ui.quitting:
                from qtpy import QtGui
                start.popup(QtGui.QCursor.pos())

        @QtCore.Slot(object)
        def choose_changes_folder(self, future):
            from wingsdesk.desktop.theme import FileDialog
            from wingsdesk.server.workspaces import pick
            try:
                folder = "" if ui.quitting else FileDialog.getExistingDirectory(ui.window.native, "Choose the project folder")
                # The full path is only shown on this page. What is sent on is the token, never the path.
                future.set_result(dict(pick(ui.data_dir, folder), path=str(Path(folder).resolve())) if folder else None)
            except OSError as exc:
                future.set_exception(exc)

        @QtCore.Slot(str)
        def show_terminal(self, name):
            if ui.quitting:
                return
            from wingsdesk.desktop.terminal_window import show_terminals
            show_terminals(ui, ui.window.native, name)

        @QtCore.Slot(str, object, object)
        def review_account(self, name, choice, future):
            from wingsdesk.agents.claude_account import confirm
            if getattr(self, "busy", False) or ui.quitting:
                future.set_result(False)
                return
            self.busy = True
            try:
                future.set_result(confirm(ui.window.native, name, choice))
            finally:
                if not future.done():
                    future.set_result(False)
                self.busy = False

        @QtCore.Slot(str, str, object)
        def choose_permissions(self, name, expected, future):
            from wingsdesk.desktop.compact import idle
            if getattr(self, "busy", False) or not idle(ui, name, expected):
                future.set_result(None)
                return
            self.busy = True
            try:
                provider = live_instances(ui.data_dir).get(name, {}).get("base")
                if provider == "codex":
                    from wingsdesk.approvals.codex_live_permissions import choose
                elif provider == "claude":
                    from wingsdesk.approvals.claude_live_permissions import choose
                else:
                    return
                current = next((a.permission_mode for a in ui.snapshot.agents
                                if a.name == name and a.state != "offline"), None)
                future.set_result(choose(ui.window.native, name, current))
            finally:
                if not future.done():
                    future.set_result(None)
                self.busy = False

        @QtCore.Slot(str, str, object)
        def confirm_model(self, name, model, future):
            if future.done():
                return
            if getattr(self, "busy", False):
                future.set_result(False)
                return
            self.busy = True
            try:
                box = MessageBox(ui.window.native)
                box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                box.setWindowTitle("Change session model")
                box.setText(f"Switch @{name} to {model} when idle?")
                box.setInformativeText("This affects the whole local session across its channels. "
                                       "Once confirmed, this model also applies at next launch. Permissions stay unchanged. The request expires after five minutes.")
                go = box.addButton("Change model", box.ButtonRole.AcceptRole)
                cancel = box.addButton(box.StandardButton.Cancel)
                box.setDefaultButton(cancel)
                box.setEscapeButton(cancel)
                box.exec()
                if not future.done():
                    future.set_result(box.clickedButton() is go)
            finally:
                self.busy = False

        @QtCore.Slot(str, str, object)
        def confirm_compact(self, name, expected, future):
            from wingsdesk.desktop.compact import idle
            if getattr(self, "busy", False) or not idle(ui, name, expected):
                future.set_result(False)
                return
            self.busy = True
            try:
                box = MessageBox(ui.window.native)
                box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                box.setWindowTitle("Summarize older messages")
                box.setText(f"Summarize older messages for @{name}?")
                box.setInformativeText("The agent becomes faster, but some details may be lost. "
                                       "Don't type in its terminal until this finishes.")
                go = box.addButton("Summarize", box.ButtonRole.AcceptRole)
                cancel = box.addButton(box.StandardButton.Cancel)
                box.setDefaultButton(cancel)
                box.setEscapeButton(cancel)
                box.exec()
                future.set_result(box.clickedButton() is go)
            finally:
                self.busy = False

        @QtCore.Slot(str, str)
        def switch(self, name, expected):
            from wingsdesk.desktop.sessions import RestartAgentRequired, request_switch
            if getattr(self, "busy", False):
                return
            self.busy = True
            try:
                row = live_instances(ui.data_dir).get(name, {})
                if row.get("base") not in ("codex", "claude"):
                    raise ValueError("This agent is unavailable.")
                request_switch(ui.data_dir, name, row["base"], expected, ui)
            except RestartAgentRequired as exc:
                MessageBox.information(ui.window.native, "Switch session", str(exc))
            except (OSError, ValueError, KeyError) as exc:
                MessageBox.warning(ui.window.native, "Switch session", str(exc))
            finally:
                self.busy = False

        @QtCore.Slot(str, str)
        def review(self, name, expected):
            if getattr(self, "busy", False):
                return
            self.busy = True
            try:
                def confirm():
                    box = MessageBox(ui.window.native)
                    box.setWindowTitle("Stop agent")
                    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
                    legacy = not control_path(ui.data_dir, expected).is_file()
                    box.setText(f"Stop the background service for @{name}?" if legacy else f"Stop @{name}?")
                    box.setInformativeText("This ends the selected session without restarting it. "
                                           "Work in progress may be lost. Chat history is kept.")
                    stop = box.addButton("Stop agent", box.ButtonRole.DestructiveRole)
                    cancel = box.addButton(box.StandardButton.Cancel)
                    box.setDefaultButton(cancel)
                    box.setEscapeButton(cancel)
                    box.exec()
                    return box.clickedButton() is stop
                error = request_stop(ui.data_dir, name, expected, confirm)
                if error:
                    MessageBox.information(ui.window.native, "Stop agent", error)
            finally:
                self.busy = False

    bridge = StopBridge(menu)
    bridge.requested.connect(bridge.review)
    bridge.switching.connect(bridge.switch)
    bridge.model.connect(bridge.confirm_model)
    bridge.compact.connect(bridge.confirm_compact)
    bridge.permissions.connect(bridge.choose_permissions)
    bridge.account.connect(bridge.review_account)
    bridge.terminal.connect(bridge.show_terminal)
    bridge.changes_folder.connect(bridge.choose_changes_folder)
    bridge.start_menu.connect(bridge.show_start_menu)
    ui.stop_bridge = bridge
    submenu = menu.addMenu("Stop agent")
    def refresh():
        submenu.clear()
        for name, row in sorted(live_instances(ui.data_dir).items()):
            label = str(row.get("label") or name).replace("&", "&&")
            action = submenu.addAction(f"{label} (@{name})…")
            action.triggered.connect(lambda checked=False, n=name, t=row["token"]: bridge.review(n, t))
        if not submenu.actions():
            submenu.addAction("No connected agents").setEnabled(False)
    submenu.aboutToShow.connect(refresh)


def add_agents(menu, ui):
    from qtpy import QtCore, QtWidgets
    from wingsdesk.desktop.theme import FileDialog, MessageBox

    def ask_chat_access(parent):
        """Once, for approvals set up before the setup window asked: may agents use the chat without a prompt?"""
        from wingsdesk.approvals import setup as desktop_setup
        if Path(ui.data_dir).resolve() != desktop_setup.MARKER.parent.resolve() or not desktop_setup.chat_access_unasked():
            return
        box = MessageBox(parent)
        box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        box.setWindowTitle("Chat access")
        box.setText("Let agents read and post in this chat, and read workspaces they already have access to, "
                    "without asking each time?")
        box.setInformativeText(
            "Without this, every chat reply from an agent is an approval request. It covers only "
            "WingsDesk's own tools in the dedicated room. Changing or copying files in a workspace is not included. Other permissions follow your agent settings. "
            "Change it later with desktop_setup.py --chat-access on|off.")
        allow = box.addButton("Allow chat access", MessageBox.ButtonRole.AcceptRole)
        box.addButton("Keep asking", MessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(allow)
        box.exec()
        desktop_setup.set_chat_access(box.clickedButton() is allow)

    def launch(provider):
        parent = ui.window.native
        try:
            if not ui.snapshot.ok:
                raise ValueError("Waiting for the local room. Check the connection and try again.")
            if provider != "gemini":
                ask_chat_access(parent)
            folder, preset, model = plan(provider, ui.data_dir, ui.server_url)
            writable = provider == "codex" and preset in ("workspace-write", "auto-review")
            session = None
            choose = None
            project = None
            additional = []
            box = MessageBox(parent)
            box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            box.setWindowTitle("Start an agent")
            hidden = os.name != "nt" and provider != "gemini"
            box.setText(f"Start {provider.capitalize()}?" if hidden else f"Start {provider.capitalize()} in a new terminal?")
            duplicate = any(r.get("base") == provider for r in live_instances(ui.data_dir).values()) or any(
                a.name == provider and a.state != "offline" for a in ui.snapshot.agents)
            details = (f"Folder    {folder}\nModel    {model}\nPermissions    {preset}\n\n"
                       + (f"{provider.capitalize()} works in the background. If it needs you, its terminal opens here. "
                          "You can open it yourself: WingsDesk → Terminals." if hidden else
                          "A separate terminal opens. Check it: it may ask you to sign in or to allow something."))
            if provider == "gemini":
                details += "\n\nGemini asks in its terminal whether it may use this folder and its tools."
                if preset == "auto_edit":
                    details += " Gemini can edit files without an individual confirmation."
            if provider in ("claude", "codex"):
                choose = box.addButton("Choose session…", MessageBox.ButtonRole.ActionRole)
            if duplicate:
                details += "\n\nThis agent is already running. This starts a second one. The first keeps working."
            if writable:
                details += ("\n\nCodex can run commands and change or delete files in writable folders "
                            "without asking. Select only trusted folders for this launch.")
                if preset == "auto-review":
                    details += " Codex may approve or deny requests automatically in the initial conversation."
                else:
                    details += " You review requests for additional access."
                add = box.addButton("Add project folder…", MessageBox.ButtonRole.ActionRole)
                extra = box.addButton("Additional folders…", MessageBox.ButtonRole.ActionRole)
            box.setInformativeText(details + ("\n\nSession    New session" if choose else ""))
            start = box.addButton("Start another" if duplicate else "Start agent", MessageBox.ButtonRole.AcceptRole)
            cancel = box.addButton(MessageBox.StandardButton.Cancel)
            box.setDefaultButton(cancel)
            box.exec()
            while box.clickedButton() and ((choose and box.clickedButton() is choose)
                                           or (writable and box.clickedButton() in (add, extra))):
                if box.clickedButton() is choose:
                    from wingsdesk.desktop.sessions import pick
                    selection = pick(parent, provider, folder)
                    if selection is not None:
                        session = selection or None
                        start.setText("Resume session" if session else ("Start another" if duplicate else "Start agent"))
                elif box.clickedButton() is add:
                    selected = FileDialog.getExistingDirectory(parent, "Choose a writable project folder")
                    if selected:
                        project = checked_folder(Path(selected).resolve())
                        add.setText("Change project folder…")
                else:
                    additional = edit_folders(parent, additional, project, folder)
                summary = ["Session    " + (session or "New session")]
                if project:
                    summary.append(f"Writable project: {project}")
                summary.extend(f"{'Read and write' if write else 'Existing read access'}: {path}"
                               for path, write in additional)
                box.setInformativeText(details + ("\n\n" + "\n".join(summary) if summary else ""))
                box.setDefaultButton(cancel)
                box.exec()
            if box.clickedButton() is not start:
                return
            if plan(provider, ui.data_dir, ui.server_url) != (folder, preset, model):
                raise ValueError("Agent settings changed. Review them before starting again.")
            if session:
                cmd, flags = terminal(provider, project, additional, session=session)
            else:
                cmd, flags = terminal(provider, project, additional) if additional else terminal(provider, project)
            if flags is None:
                from wingsdesk.desktop.background_start import start_background
                start_background(ui, provider, cmd)
            else:
                subprocess.Popen(cmd, cwd=ROOT, creationflags=flags)
        except (ValueError, OSError, KeyError) as exc:
            MessageBox.warning(parent, "Agent unavailable", str(exc))

    ui.start_agent = launch
    submenu = menu.addMenu("Start agent")
    for name in PROVIDERS:
        action = submenu.addAction(f"{name.capitalize()}…")
        action.triggered.connect(lambda checked=False, provider=name: launch(provider))
    add_stop_menu(menu, ui, submenu)
