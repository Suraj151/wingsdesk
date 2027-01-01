"""What nobody would hear of: an agent's answer that the app refused, and a request that may not have reached the agent.

The agent is told at once and mostly sends again in a moment. When it doesn't, one line in the channel says so, so that
nobody waits for an answer that will not come.
"""
import json
import logging
import threading
import time
from pathlib import Path

from wingsdesk.server import state
from wingsdesk.server.broadcast import _broadcast, run

log = logging.getLogger(__name__)

WAIT = 45        # seconds the agent has to send its answer again
AGAIN = 600      # seconds before the same agent and place are told about once more
MOST = 500


class Refused:
    def __init__(self, clock=time.monotonic):
        self._clock, self._lock = clock, threading.Lock()
        self._open, self._told = {}, {}  # (agent, channel, job) -> when and why / when told

    def note(self, agent, channel, job, why):
        with self._lock:
            row = self._open.setdefault((agent, channel, job), dict(at=self._clock()))
            row["why"] = why
            while len(self._open) > MOST:
                del self._open[next(iter(self._open))]

    def sent(self, agent, channel, job):
        with self._lock:
            self._open.pop((agent, channel, job), None)

    def told(self, agent, channel, job):
        with self._lock:
            self._open.pop((agent, channel, job), None)
            self._told[agent, channel, job] = self._clock()

    def due(self):
        now = self._clock()
        with self._lock:
            self._told = {k: at for k, at in self._told.items() if now - at < AGAIN}
            out = [(key, row["why"]) for key, row in self._open.items() if now - row["at"] >= WAIT]
            for key, _ in out:
                del self._open[key]
            out = [(key, why) for key, why in out if key not in self._told]
            self._told.update((key, now) for key, _ in out)
        return out


refused = Refused()


def answer(agent, channel, job, result):
    """The result of a chat_send: the text the agent gets, or the error it ended with."""
    if isinstance(result, BaseException):
        why = f"{result.strerror}. Check the free disk space." if isinstance(result, OSError) and result.strerror else "the app had an error"
    elif not isinstance(result, str) or result.startswith(("Sent", "Job #")):
        return refused.sent(agent, channel, job)
    elif result.startswith(("Empty message", "Not sent: a person wrote", "Not closed:")):
        return  # nothing to send, or only to be read first: the agent is told what to do
    else:
        why = result.removeprefix("Error: ").strip()
    refused.note(agent, channel, job, why)


def say(channel, text, private=""):
    """One line in the channel, for the person who waits. `private` stays on this computer: others see a team channel."""
    from wingsdesk.server.store import reserved_channel
    if reserved_channel(channel):  # somebody else's channel: only the pages of this computer
        run(_broadcast(json.dumps({"type": "error", "channel": channel, "text": f"{text} {private}".strip()})))
    elif channel not in state.room_settings.get("channels", ()):
        return
    elif state.sharing and channel in state.sharing.rooms:
        if state._event_loop:  # its database belongs to the event loop
            state._event_loop.call_soon_threadsafe(state.sharing.notice, channel, text)
    else:
        state.store.add("system", f"{text} {private}".strip(), msg_type="system", channel=channel)


def at_once(agent, channel, number):
    """An open request was answered while the agent works on another one, so its answer was refused for now. The line does
    not say where the agent is."""
    from wingsdesk.server.store import reserved_channel
    refused.told(agent, channel, 0)
    if not reserved_channel(channel):  # only its host can write such a line there
        say(channel, f"{agent} has an answer to message {number}, but is still busy with other work. The answer comes here right after it.")


def tell_refused():
    from wingsdesk.server import channel_agents
    from wingsdesk.server.store import reserved_channel
    for (agent, channel, job), why in refused.due():
        if not reserved_channel(channel) and not channel_agents.allowed(channel, agent):
            continue  # it was taken out of the channel: nobody waits for it here
        where = f" for job #{job}" if job else ""
        say(channel, f"An answer of {agent}{where} was refused by WingsDesk and has not arrived.", f"The reason: {why[:300]}")


class Uncertain:
    """Requests whose way into an agent's terminal broke off (Snapshot.deliver keeps them in a file of their own).
    A chat message is watched until the agent reads it. A job, a button or a session has no such watch."""

    def __init__(self, folder):
        self.folder, self.path = Path(folder), Path(folder) / "uncertain_told.json"
        self.told = None

    def _files(self):
        return {p.name: p for p in self.folder.glob("*_queue.jsonl.uncertain-*.jsonl")}

    def check(self):
        from wingsdesk.server.work_store import write_json
        files = self._files()
        if self.told is None:
            try:
                self.told = set(json.loads(self.path.read_text("utf-8")))
            except (OSError, ValueError, TypeError):
                self.told = set(files)  # from before this: long past
        new = files.keys() - self.told
        if not new and self.told <= files.keys():
            return
        self.told = set(files)
        write_json(self.path, sorted(self.told))  # first: never the same line every few seconds
        for name in sorted(new):
            self._tell(name.split("_queue.jsonl.")[0], files[name])

    def _tell(self, agent, path):
        from wingsdesk.server.mention_watch import reminder
        lines = {}
        for line in path.read_bytes().splitlines():
            try:
                entry = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(entry, dict) or not isinstance(channel := entry.get("channel", "general"), str):
                continue
            job, prompt = entry.get("job_id"), entry.get("prompt", "")
            if job is None and not prompt or prompt == reminder(channel) or entry.get("pending_id"):
                continue  # asked again by itself until the agent has read it
            lines[channel, job if type(job) is int else None] = True
        for channel, job in lines:
            where = f"the request in job #{job}" if job else "a request"
            say(channel, f"It is not certain that {agent} got {where}. If it does not start, ask it again.")
