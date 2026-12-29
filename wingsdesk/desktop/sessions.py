"""Native-only CLI session selection. The webview never supplies or receives a session ID."""
from pathlib import Path
import json
import os
import re
import secrets
import tempfile

PROVIDERS = ("codex", "claude")


class RestartAgentRequired(ValueError):
    """This running agent lacks session switching support."""


def history(provider, folder):
    if provider == "codex":
        from wingsdesk.agents.codex_sessions import list_sessions
    elif provider == "claude":
        from wingsdesk.agents.claude_sessions import list_sessions
    else:
        raise ValueError("Session selection requires Codex or Claude.")
    return list_sessions(Path(folder))


def validate(provider, folder, sid):
    if not isinstance(sid, str) or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", sid):
        raise ValueError("Invalid session ID.")
    for row in history(provider, folder):
        if row["id"] == sid:
            if row["active"]:
                raise ValueError("This session is already open. Choose a different session.")
            return row
    raise ValueError("Session unavailable in this room. Refresh the list and try again.")


def resume_args(provider, folder, sid):
    validate(provider, folder, sid)
    return ["resume" if provider == "codex" else "--resume", sid]


def pick(parent, provider, folder, *, switching=False):
    """Return None on Cancel, an empty string for New, or a selected UUID."""
    from qtpy import QtCore, QtWidgets
    from wingsdesk.desktop.theme import Dialog
    from datetime import datetime
    import unicodedata

    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(history, provider, folder)
    dialog = Dialog(parent)
    dialog.setWindowTitle(("Switch " if switching else "Choose ") + provider.capitalize() + " session")
    dialog.resize(700, 420)
    dialog.setMinimumWidth(420)
    layout = QtWidgets.QVBoxLayout(dialog)
    info = QtWidgets.QLabel()
    info.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    info.setWordWrap(True)
    info.setText(f"Saved in {folder}\nOpen sessions are unavailable. Only saved conversation history resumes.")
    layout.addWidget(info)
    search = QtWidgets.QLineEdit()
    search.setPlaceholderText("Filter by title, date or session ID")
    layout.addWidget(search)
    table = QtWidgets.QTreeWidget()
    table.setRootIsDecorated(False)
    table.setHeaderLabels(["Last activity", "Session", "Size", "ID"])
    table.setColumnWidth(0, 155)
    table.header().setStretchLastSection(False)
    table.header().setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
    table.setColumnWidth(2, 85)
    table.setColumnWidth(3, 85)
    layout.addWidget(table)
    buttons = QtWidgets.QDialogButtonBox()
    role = buttons.ButtonRole
    new = buttons.addButton("New session", role.ActionRole)
    latest = buttons.addButton("Resume latest available", role.ActionRole)
    resume = buttons.addButton("Resume selected", role.AcceptRole)
    buttons.addButton(buttons.StandardButton.Cancel)
    layout.addWidget(buttons)
    choices = []
    timer = QtCore.QTimer(dialog)
    timer.setInterval(30)
    table.headerItem().setText(0, "Loading…")
    def loaded():
        if not future.done():
            return
        timer.stop()
        table.headerItem().setText(0, "Last activity")
        try:
            rows = future.result()
        except Exception:
            info.setText("Could not read local sessions. Check the room folder and restart the picker.")
            return
        for row in rows:
            sid = row["id"]
            title = "".join(c if not unicodedata.category(c).startswith("C") else " "
                            for c in row["title"][:140]).strip()
            stamp = datetime.fromtimestamp(row["updated"]).strftime("%Y-%m-%d %H:%M")
            item = QtWidgets.QTreeWidgetItem([stamp, ("Open · " if row["active"] else "") + title,
                                              f'{row["size"]/1024:,.1f} KB', sid[:8]])
            item.setData(0, QtCore.Qt.ItemDataRole.UserRole, sid)
            table.addTopLevelItem(item)
            item.setDisabled(row["active"])
            choices.append((item, sid, (stamp + " " + title + " " + sid).casefold()))
        if not choices:
            info.setText(f"No saved {provider.capitalize()} sessions found in {folder}.")
        update()
    timer.timeout.connect(loaded)
    timer.start()
    def update():
        query = search.text().strip().casefold()
        for item, _, text in choices:
            item.setHidden(query not in text)
        available = [item for item, _, _ in choices if not item.isHidden() and not item.isDisabled()]
        latest.setEnabled(bool(available))
        resume.setEnabled(table.currentItem() in available)
    result = []
    def finish(sid):
        result.append(sid)
        dialog.accept()
    def selected():
        if resume.isEnabled():
            finish(table.currentItem().data(0, QtCore.Qt.ItemDataRole.UserRole))
    new.clicked.connect(lambda: finish(""))
    latest.clicked.connect(lambda: finish(next(sid for item, sid, _ in choices
                                               if not item.isDisabled() and not item.isHidden())))
    resume.clicked.connect(selected)
    table.itemDoubleClicked.connect(lambda *_: selected())
    buttons.rejected.connect(dialog.reject)
    for button in buttons.buttons():
        button.setAutoDefault(False)
    table.itemSelectionChanged.connect(update)
    search.textChanged.connect(update)
    update()
    try:
        dialog.exec()
    finally:
        timer.stop()
        pool.shutdown(wait=False, cancel_futures=True)
        dialog.deleteLater()
    return result[0] if result else None


class Switch:
    """One request per registered wrapper generation. Stop and switch are distinct operations."""
    def __init__(self, control, provider, folder):
        self.control, self.provider, self.folder = control, provider, folder
        self.ticket = None
        self.next_session = None
        self.compact = None
        self.change_model = None
        self.permissions = None
        self.managed_pane = None
        self.published_pane = None

    def requested(self):
        if self.next_session is not None:
            return True
        if self.control.requested():
            return True
        ready = self.control.path
        if not ready:
            return False
        ticket = ready.with_suffix(".sessions")
        if ticket != self.ticket:
            self.close()
            try:
                with ticket.open("x", encoding="ascii") as out:
                    out.write(secrets.token_hex(16))
            except OSError:
                return False
            self.ticket = ticket
            if self.change_model:
                try:
                    ticket.with_suffix(".model-ready").unlink(missing_ok=True)
                    with ticket.with_suffix(".model-ready").open("xb") as marker:
                        marker.write(ticket.read_bytes())
                except OSError:
                    self.change_model = None
            if self.permissions:
                try:
                    ticket.with_suffix(".live-ready").touch(mode=0o600, exist_ok=False)
                except OSError:
                    self.permissions = None
        if self.managed_pane:
            pane = self.managed_pane()
            if pane != self.published_pane:
                if self.published_pane and self.change_model:
                    # An automatic CLI restart can keep the wrapper token.
                    # Retire the old generation before consuming any requests.
                    self.close()
                    return False
                marker = ticket.with_suffix(".pane")
                try:
                    marker.unlink(missing_ok=True)
                    if pane:
                        with marker.open("xb") as out:
                            out.write(ticket.read_bytes() + b" " + pane)
                    self.published_pane = pane
                except OSError:
                    pass
        if self.compact and not ticket.with_suffix(".switch").exists():
            from wingsdesk.desktop.compact import consume
            consume(ticket, self.compact)
            if self.change_model:
                consume(ticket, self.change_model, model=True)
            if self.permissions:
                consume(ticket, self.permissions, permissions=True)
        request = ticket.with_suffix(".switch")
        if not request.is_file() or request.is_symlink():
            return False
        try:
            if request.stat().st_size > 80:
                return False
            nonce, sid = request.read_text("ascii").split(":", 1)
            if nonce != ticket.read_text("ascii"):
                return False
            if sid:
                validate(self.provider, self.folder, sid)
            self.next_session = sid
            return True
        except (OSError, ValueError):
            print("Session no longer available. Keeping the current session.")
            return False
        finally:
            request.unlink(missing_ok=True)

    def close(self):
        if self.ticket:
            self.published_pane = None
            self.ticket.with_suffix(".pane").unlink(missing_ok=True)
            self.ticket.with_suffix(".model").unlink(missing_ok=True)
            self.ticket.with_suffix(".model-ready").unlink(missing_ok=True)
            self.ticket.with_suffix(".compact").unlink(missing_ok=True)
            self.ticket.with_suffix(".permissions").unlink(missing_ok=True)
            self.ticket.with_suffix(".live-ready").unlink(missing_ok=True)
            self.ticket.unlink(missing_ok=True)
            self.ticket.with_suffix(".switch").unlink(missing_ok=True)
            self.ticket = None


def request_switch(directory, name, provider, expected, parent):
    from wingsdesk.desktop.agents import control_path, live_instances
    from qtpy import QtWidgets, QtCore
    from wingsdesk.desktop.theme import MessageBox
    def check():
        row = live_instances(directory).get(name, {})
        if row.get("base") != provider or row.get("token") != expected:
            raise ValueError("The agent changed. Reopen Agents and try again.")
        ready = control_path(directory, expected)
        ticket = ready.with_suffix(".sessions")
        if not ready.is_file() or not ticket.is_file() or ticket.is_symlink():
            label = "Codex" if provider == "codex" else "Claude"
            raise RestartAgentRequired(
                f"Restart @{name} once to enable session switching.\n\n"
                f"Save your work and exit @{name} in its terminal. Wait for it to disconnect, "
                f"then choose WingsDesk → Start {label}… → Choose session… to resume.\n\n"
                "You can leave WingsDesk and the server running."
            )
        return ticket, ticket.read_text("ascii")
    ticket, nonce = check()
    from wingsdesk.desktop.agents import plan
    folder = plan(provider, directory, parent.server_url)[0]
    native = parent.window.native
    sid = pick(native, provider, folder, switching=True)
    if sid is None:
        return
    box = MessageBox(native)
    box.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    box.setWindowTitle("Switch session")
    target = "a new session" if not sid else "session " + sid
    box.setText(f"Switch @{name} to {target}?")
    box.setInformativeText(f"Switching stops the agent's current work. Text in its terminal that was not sent may be lost. "
                           f"Its name, folder and permissions stay the same.\n\n{folder}")
    go = box.addButton("Switch session", box.ButtonRole.DestructiveRole)
    cancel = box.addButton(box.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    if box.clickedButton() is not go:
        return
    if check() != (ticket, nonce) or plan(provider, directory, parent.server_url)[0] != folder:
        raise ValueError("The selected session changed. Try again.")
    request = ticket.with_suffix(".switch")
    fd, temp = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(nonce + ":" + sid)
        os.link(temp, request)
    finally:
        Path(temp).unlink(missing_ok=True)


def _codex_resume_roots(args):
    """Codex CLI builds from 26.1215 exit with "Cannot confirm --add-dir in the current workspace
    before resuming". The same writable roots given as sandbox config resume normally, so convert
    the --add-dir pairs only when resuming. New sessions keep --add-dir unchanged."""
    out, roots, i = [], [], 0
    while i < len(args):
        if args[i] == "--add-dir" and i + 1 < len(args):
            roots.append(str(args[i + 1]))
            i += 2
            continue
        out.append(args[i])
        i += 1
    if roots:
        out[:0] = ["-c", "sandbox_workspace_write.writable_roots=" + json.dumps(roots, ensure_ascii=False)]
    return out


def publish_session(marker, sid):
    """Tell the overview which session this wrapper runs, so it reads that rollout at any age."""
    if not marker:
        return
    temp = None
    try:
        fd, temp = tempfile.mkstemp(dir=marker.parent, prefix=".cli-session-")
        with os.fdopen(fd, "w", encoding="ascii") as out:
            out.write(sid or "")
        os.replace(temp, marker)
    except OSError:
        if temp:
            Path(temp).unlink(missing_ok=True)  # Display telemetry must not block the agent.


def run_managed(run_agent, options, control, provider, folder, initial, marker=None):
    """Keep one registration, MCP proxy and watcher while replacing the child CLI."""
    from threading import Event
    switch = Switch(control, provider, folder)
    ready = Event()
    finished = Event()
    delivery = None
    watching = False

    def dispatch(text):
        while not ready.wait(.2):
            if finished.is_set():
                return False
        return delivery(text)

    def connect(send):
        nonlocal delivery, watching
        delivery = send
        switch.change_model = getattr(send, "change_model", None)
        switch.compact = getattr(send, "compact", None)
        switch.permissions = getattr(send, "permissions", None)
        switch.managed_pane = getattr(send, "managed_pane", None)
        ready.set()
        if not watching:
            options["start_watcher"](dispatch)
            watching = True

    try:
        sid = initial
        while True:
            args = list(options["extra_args"])
            if sid:
                if provider == "codex":
                    args = _codex_resume_roots(args)
                args.extend(resume_args(provider, folder, sid))
            switch.next_session = None
            publish_session(marker, sid)
            try:
                run_agent(**dict(options, extra_args=args, start_watcher=connect, stop_requested=switch.requested))
            finally:
                ready.clear()
                switch.close()
            if switch.next_session is None or control.requested():
                return
            sid = switch.next_session
    finally:
        finished.set()
        if marker:
            try:
                marker.unlink(missing_ok=True)
            except OSError:
                pass
