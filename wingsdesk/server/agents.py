"""Agent trigger — writes to queue files picked up by visible worker terminals."""

from wingsdesk.agents.trigger_queue import append, still_in
import logging
import time
from pathlib import Path

log = logging.getLogger(__name__)


class AgentTrigger:
    def __init__(self, registry, data_dir: str = "./data"):
        self.on_queued = None
        self.selection_version = None
        self.on_normal_work = None
        self.pause = None  # UsagePause: agents at their usage limit
        self._registry = registry
        self._data_dir = Path(data_dir)

    def is_available(self, name: str) -> bool:
        return self._registry.is_registered(name)

    def get_status(self) -> dict:
        from wingsdesk.server.mcp_bridge import is_online, is_active, get_role, mentions
        instances = self._registry.get_all()
        return {
            name: {
                "available": is_online(name),
                "busy": is_active(name),
                "label": info["label"],
                "color": info["color"],
                "role": get_role(name),
                "unread": mentions.unread(name),
            }
            for name, info in instances.items()
        }

    def _private_for_shared(self, name, channel, version, options):
        from wingsdesk.server.store import reserved_channel
        if not (version or reserved_channel(channel) or options.get("guest") or options.get("member_ticket")):
            return False
        return bool((self._registry.get_instance(name) or {}).get("private_tools"))

    async def trigger(self, agent_name: str, message: str = "", channel: str = "general",
                      job_id: int | None = None, **kwargs):
        """Write to the agent's queue file. The worker terminal picks it up. False: the agent was not asked."""
        return self.trigger_sync(agent_name, message, channel, job_id, **kwargs)

    def trigger_sync(self, agent_name: str, message: str = "", channel: str = "general",
                     job_id: int | None = None, **kwargs):
        """The one place every start of an agent meets: chat, jobs, buttons, sessions, guests, reminders."""
        version = self.selection_version(agent_name, channel) if self.selection_version else None
        if version is False or self._private_for_shared(agent_name, channel, version, kwargs):
            return False
        entry = {
            "sender": message.split(":")[0].strip() if ":" in message else "?",
            "text": message,
            "time": time.strftime("%H:%M:%S"),
            "channel": channel,
        }
        if kwargs.get("pending_id"):
            entry["pending_id"] = kwargs["pending_id"]
            if kwargs.get("pending_ids"):
                entry["pending_ids"] = kwargs["pending_ids"]
            entry["pending_room"] = kwargs.get("pending_room", "")
            if kwargs.get("deadline_events"):
                entry["deadline_events"] = kwargs["deadline_events"]
        if kwargs.get("member_ticket"):
            entry["member_ticket"] = kwargs["member_ticket"]
        if version:
            entry["selection_version"] = version
            if kwargs.get("asked_by"):  # a guest: whether they may still ask is looked at again when it is handed over
                entry.update({k: kwargs[k] for k in ("asked_by", "asked_message") if kwargs.get(k) is not None})
        if kwargs.get("system_grant"):
            # An order of a person with Full system access on this computer: under which grant it came, from whom, in which message.
            entry.update({k: kwargs[k] for k in ("system_grant", "system_from", "system_message") if k in kwargs})
        if (kwargs.get("guest") if kwargs.get("others") is None else kwargs["others"]):
            entry["others"] = True  # not the owner's own request: it never keeps a turn that End stops
        custom_prompt = kwargs.get("prompt", "")
        if isinstance(custom_prompt, str) and custom_prompt.strip():
            entry["prompt"] = custom_prompt.strip()
        if job_id is not None:
            entry["job_id"] = job_id
        if self.pause and self.pause.paused(agent_name):
            if self.pause.retry_now(agent_name):
                self.release(agent_name)
            else:
                from wingsdesk.server.usage_pause import addressed
                if addressed(agent_name, message, prompt=entry.get("prompt", ""), job_id=job_id, named=kwargs.get("named")):
                    self.pause.hold(agent_name, dict(entry, queued_at=time.time()))
                    log.info("Kept for @%s until its usage limit ends (ch=%s, job=%s)", agent_name, channel, job_id)
                    return True
                log.info("Skipped @%s: usage limit reached (ch=%s)", agent_name, channel)
                return False
        self._queue(agent_name, entry, guest=kwargs.get("guest"))
        return True

    def left(self, name, channel):
        """The agent was taken out of a private channel. What waits for it there is not handed over, also not after it
        was added again. Team channels have a version for each membership instead."""
        from wingsdesk.agents.trigger_queue import mark_left
        try:
            mark_left(self._data_dir / f"{name}_queue.jsonl", channel)
        except OSError:
            log.exception("The waiting messages of @%s in #%s could not be ended", name, channel)

    def _queue(self, agent_name, entry, guest=False):
        if self.on_normal_work and not guest:
            self.on_normal_work(agent_name)
        queue_file = self._data_dir / f"{agent_name}_queue.jsonl"
        self._data_dir.mkdir(parents=True, exist_ok=True)
        append(queue_file, dict(entry, queued_at=time.time()))
        if self.on_queued:
            self.on_queued(agent_name, entry.get("channel", "general"))
        log.info("Queued @%s trigger (ch=%s, job=%s): %s", agent_name, entry.get("channel"), entry.get("job_id"),
                 str(entry.get("text", ""))[:80])

    def release(self, agent_name):
        """End a usage-limit pause and hand over everything kept, once."""
        if not self.pause:
            return 0
        from wingsdesk.server.usage_pause import handover
        held, dropped = self.pause.release(agent_name)
        queue_file = self._data_dir / f"{agent_name}_queue.jsonl"
        held = [e for e in held if still_in(queue_file, e)]
        entries = handover(held, dropped)
        for entry in entries:
            self._queue(agent_name, entry, guest=bool(entry.get("member_ticket") or entry.get("system_grant")))
        return len(entries)

    def release_due(self):
        """Agents whose reset time passed. Cheap: one look at a small dict."""
        return [n for n in (self.pause.due() if self.pause else []) if self.release(n) is not None]
