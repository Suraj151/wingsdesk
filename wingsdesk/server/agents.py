"""Agent trigger — writes to queue files picked up by visible worker terminals."""

from wingsdesk.agents.trigger_queue import append
import logging
from pathlib import Path

log = logging.getLogger(__name__)


class AgentTrigger:
    def __init__(self, registry, data_dir: str = "./data"):
        self.on_queued = None
        self.selection_version = None
        self.on_normal_work = None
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
        """Write to the agent's queue file. The worker terminal picks it up."""
        version = self.selection_version(agent_name, channel) if self.selection_version else None
        if version is False or self._private_for_shared(agent_name, channel, version, kwargs):
            return
        if self.on_normal_work and not kwargs.get("guest"):
            self.on_normal_work(agent_name)
        queue_file = self._data_dir / f"{agent_name}_queue.jsonl"
        self._data_dir.mkdir(parents=True, exist_ok=True)

        import time
        entry = {
            "sender": message.split(":")[0].strip() if ":" in message else "?",
            "text": message,
            "time": time.strftime("%H:%M:%S"),
            "channel": channel,
        }
        if kwargs.get("member_ticket"):
            entry["member_ticket"] = kwargs["member_ticket"]
        if version:
            entry["selection_version"] = version
        custom_prompt = kwargs.get("prompt", "")
        if isinstance(custom_prompt, str) and custom_prompt.strip():
            entry["prompt"] = custom_prompt.strip()
        if job_id is not None:
            entry["job_id"] = job_id

        append(queue_file, entry)

        if self.on_queued:
            self.on_queued(agent_name, channel)
        log.info("Queued @%s trigger (ch=%s, job=%s): %s", agent_name, channel, job_id, message[:80])

    def trigger_sync(self, agent_name: str, message: str = "", channel: str = "general",
                     job_id: int | None = None, **kwargs):
        """Synchronous version of trigger — writes to queue file without async."""
        version = self.selection_version(agent_name, channel) if self.selection_version else None
        if version is False or self._private_for_shared(agent_name, channel, version, kwargs):
            return
        if self.on_normal_work and not kwargs.get("guest"):
            self.on_normal_work(agent_name)
        queue_file = self._data_dir / f"{agent_name}_queue.jsonl"
        self._data_dir.mkdir(parents=True, exist_ok=True)

        import time
        entry = {
            "sender": message.split(":")[0].strip() if ":" in message else "?",
            "text": message,
            "time": time.strftime("%H:%M:%S"),
            "channel": channel,
        }
        if version:
            entry["selection_version"] = version
        custom_prompt = kwargs.get("prompt", "")
        if isinstance(custom_prompt, str) and custom_prompt.strip():
            entry["prompt"] = custom_prompt.strip()
        if job_id is not None:
            entry["job_id"] = job_id

        append(queue_file, entry)

        if self.on_queued:
            self.on_queued(agent_name, channel)
        log.info("Queued @%s trigger (ch=%s, job=%s): %s", agent_name, channel, job_id, message[:80])
