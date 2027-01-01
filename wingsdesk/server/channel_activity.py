"""Channel progress owned by the server event loop. Never forward terminal text."""
import asyncio
import json
import time

WAIT = {"approval", "model", "limited", "signin", "billing", "failed", "context_full", "question"}
TOOLS = {
    "read": {"read", "read_file", "read_many_files", "list_directory", "ls", "chat_read"},
    "edit": {"edit", "multiedit", "write", "write_file", "apply_patch", "replace", "notebookedit"},
    "command": {"bash", "shell", "exec_command", "run_shell_command", "terminal"},
    "search": {"grep", "glob", "search", "websearch", "webfetch", "web_search", "search_file_content"},
    "chat": {"chat_send"},
}


def detail(row):
    state = row.get("state")
    if state in WAIT:
        return "waiting:" + ("model" if row.get("model_choice") else state)
    if state == "tool":
        name = str(row.get("tool", "")).lower().split("__")[-1]
        return "tool:" + next((k for k, names in TOOLS.items() if name in names), "other")
    if state in ("active", "working", "thinking", "busy"):
        return "thinking"
    return None


class Activity:
    """Track pending channels and short-lived evidence of work after a reply."""
    def __init__(self, broadcast, clock=time.time):
        self.broadcast = broadcast
        self.clock = clock
        self.rows = {}
        self.states = {}  # agent -> what it does now, whoever asked it: for the other members of its channels
        self.answered = {}  # agent -> (sole private channel, reply time)
        self.resumed = set()
        self.changed = {}
        self.last_signal = {}
        self.last_detail = {}
        self.timer = None
        self.next_flush = 0

    def snapshot(self):
        return json.dumps(dict(type="activity", snapshot=True, data=self.rows))

    def _put(self, name, channel, value, also=None):
        now = self.clock()
        old = self.rows.get(name)
        if also is None:
            also = old.get("also", []) if old else []
        if value == "idle":
            if not old:
                return
            self.rows.pop(name)
            self.last_signal.pop(name, None)
            self.last_detail.pop(name, None)
        else:
            self.last_signal[name] = now
            if old and old["channel"] == channel and old["activity"] == value and old.get("also", []) == also:
                return
        self.changed[name] = dict(channel=channel, activity=value, since=now)
        if value != "idle":
            if also:
                self.changed[name]["also"] = also
            self.rows[name] = self.changed[name]
        if self.timer is None:
            loop = asyncio.get_running_loop()
            self.timer = loop.call_later(max(.03, self.next_flush - loop.time()), self._flush)

    def _flush(self):
        self.timer = None
        self.next_flush = asyncio.get_running_loop().time() + .5
        payload = json.dumps(dict(type="activity", data=self.changed))
        self.changed.clear()
        asyncio.create_task(self.broadcast(payload))

    def queued(self, name, channel):
        if not isinstance(channel, str) or not channel:
            return
        self.answered.pop(name, None)
        if name in self.resumed:
            self.finish(name)
        old = self.rows.get(name)
        if old:
            # Heartbeats describe the agent. Keep every pending channel until its own reply.
            others = [c for c in [old["channel"], *old.get("also", [])] if c != channel]
            self._put(name, channel, old["activity"], others)
        else:
            self._put(name, channel, "queued")

    def replied(self, name, channel):
        """A reply closes its row immediately. Only unambiguous work can resume."""
        old = self.rows.get(name)
        self.finish(name, channel)
        if old and old["channel"] == channel and not old.get("also") and self._private(name, channel):
            self.answered[name] = (channel, self.clock())

    def finish(self, name, channel=None):
        if channel is None or self.answered.get(name, (None,))[0] == channel:
            self.answered.pop(name, None)
        old = self.rows.get(name)
        if not old:
            return
        pending = [old["channel"], *old.get("also", [])]
        if channel is not None:
            if channel not in pending:
                return
            pending.remove(channel)
            if pending:
                self._put(name, pending[0], old["activity"], pending[1:])
                return
        self.resumed.discard(name)
        self._put(name, old["channel"], "idle")

    def rename_channel(self, old_name, new_name):
        for name, (channel, at) in list(self.answered.items()):
            if channel == old_name:
                self.answered[name] = (new_name, at)
        for name, row in list(self.rows.items()):
            pending = [row["channel"], *row.get("also", [])]
            if old_name in pending:
                renamed = list(dict.fromkeys(new_name if c == old_name else c for c in pending))
                self._put(name, renamed[0], row["activity"], renamed[1:])

    def delete_channel(self, channel):
        for name in self.rows.keys() | self.answered.keys():
            self.finish(name, channel)

    def settle(self, allowed):
        """Somebody may have left a channel: work there is shown no more. allowed(channel, name) -> still in it?"""
        for name in self.rows.keys() | self.answered.keys():
            row = self.rows.get(name, {})
            for channel in {row.get("channel"), *row.get("also", ()), self.answered.get(name, (None,))[0]} - {None}:
                if not allowed(channel, name):
                    self.finish(name, channel)

    def heartbeat(self, name, active, hint=None):
        if not active and (name in self.answered or name in self.resumed):
            self.finish(name)
            return
        if name in self.answered:
            channel, at = self.answered[name]
            age = self.clock() - at
            if age < 5:
                return
            self.answered.pop(name)
            if age > 12 or not self._private(name, channel):
                return
            self.resumed.add(name)
            self._put(name, channel, "thinking")
        elif name in self.resumed and not self._private(name, self.rows[name]["channel"]):
            self.finish(name)
            return
        old = self.rows.get(name)
        if not old:
            return
        now = self.clock()
        if hint in ("tool:read", "tool:edit", "tool:command", "tool:search"):
            if not old["activity"].startswith("waiting:"):
                self.last_detail[name] = now
                self._put(name, old["channel"], hint)
        elif active:
            self.last_signal[name] = now
            if now - self.last_detail.get(name, 0) > 5:
                self._put(name, old["channel"], "thinking")

    @staticmethod
    def _private(name, channel):
        from wingsdesk.server import mcp_bridge, state
        return not (mcp_bridge.shared_destination(channel)
                    or state.sharing and state.sharing.policy.guest_elsewhere(name))

    def overview(self, agents):
        for agent in agents:
            name = agent["name"]
            if name in self.answered and agent.get("state") in ("offline", "idle"):
                self.finish(name)
            old = self.rows.get(name)
            if not old:
                continue
            value = detail(agent)
            if (value == "thinking" and old["activity"].startswith("tool:")
                    and self.clock() - self.last_detail.get(name, 0) < 2):
                continue
            if value:
                self.last_detail[name] = self.clock()
                self._put(name, old["channel"], value)
            elif agent.get("state") == "offline":
                self.finish(name)
            elif agent.get("state") == "idle" and self.clock() - old["since"] > 4:
                self.finish(name)

    def look(self, agents):
        """What each agent does, also where nothing is queued for it: other members see what its owner sees.
        Only a fixed word, its time and the end of a pause. Never the tool, the question or the error."""
        now, found = self.clock(), {}
        for agent in agents:
            pause, value = agent.get("paused") or {}, detail(agent)
            if value == "waiting:model" or agent.get("account_choice"):  # its owner sees these before the pause
                pause = {}
            elif pause:
                value = "waiting:limited"
            elif not value:
                value = {"unknown": "unknown", "waiting": "background"}.get(agent.get("state"))
            elif not value.startswith("waiting:"):
                value = "working"
            if not value:
                continue
            old = self.states.get(agent["name"])
            since = pause.get("since") or (old["since"] if old and old["activity"] == value else now)
            found[agent["name"]] = row = dict(activity=value, since=since)
            until = pause.get("until") or agent.get("limit_reset")
            if value == "waiting:limited" and until:
                row["until"] = until
        self.states = found

    def expire(self, online):
        now = self.clock()
        for name, (_, at) in list(self.answered.items()):
            if now - at > 12 or name not in online:
                self.finish(name)
        for name, at in list(self.last_signal.items()):
            if now - at > 30 or (name not in online and now - at > 5):
                self.finish(name)


def terminal_detail(provider, pane):
    """Conservative tool hints from a recent live CLI status line, not shell output."""
    import re
    if provider not in ("claude", "codex", "gemini"):
        return None
    lines = pane[-1500:].splitlines()[-12:]
    if not re.search(r"(?i)esc (?:to )?(?:interrupt|cancel)|ctrl\+c to cancel", " ".join(lines)):
        return None
    for line in reversed(lines):
        verb = re.match(r"^\s*[•✦✻✽✶⏺●◐]\s+(Running|Reading|Editing|Searching|Writing|Applying patch)\b", line)
        if verb:
            return {"Running":"tool:command", "Reading":"tool:read", "Editing":"tool:edit",
                    "Searching":"tool:search", "Writing":"tool:edit", "Applying patch":"tool:edit"}[verb[1]]
    return None
