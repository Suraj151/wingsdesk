"""Message routing based on @mentions with per-channel loop guard."""

import re


_QUALIFIED = re.compile(r"(?<![\w.-])@([\w-]+)/([\w-]+)(/[\w/-]*)?")


def named_for_owner(text, owner):
    """Exact individual tags only. Never expand groups, family names or remote owners."""
    return {name.lower() for user, name, suffix in _QUALIFIED.findall(text)
            if not suffix and user.lower() == owner.lower() and name.lower() not in ("all", "both")}


def local_tags(text, owner, active, other=" "):
    """In a shared channel of `owner`, owner/agent becomes the agent's own tag, for matching only.

    Never expands a family or group. Any other @name/word becomes `other` (None: stays as it is).
    Channels that are not shared have no owner, and their text is not changed.
    """
    if not owner or "/" not in text or "@" not in text:
        return text

    def resolve(match):
        user, name = match.group(1).lower(), match.group(2).lower()
        if not match.group(3) and user == owner.lower() and name not in ("all", "both") and name in active:
            return "@" + name
        return match.group(0) if other is None else other

    return _QUALIFIED.sub(resolve, text)


class Router:
    def __init__(self, agent_names: list[str], default_mention: str = "both",
                 max_hops: int = 100, online_checker=None):
        self.agent_names = set(n.lower() for n in agent_names)
        self.default_mention = default_mention
        self.max_hops = max_hops
        self._online_checker = online_checker  # callable() -> set of online agent names
        # Per-channel state: { channel: { hop_count, paused, guard_emitted } }
        self._channels: dict[str, dict] = {}
        self._build_pattern()

    def _get_ch(self, channel: str) -> dict:
        if channel not in self._channels:
            self._channels[channel] = {
                "hop_count": 0,
                "paused": False,
                "guard_emitted": False,
            }
        return self._channels[channel]

    def _build_pattern(self):
        # Sort longest-first so "gemini-2" is tried before "gemini"
        names = [re.escape(n) for n in sorted(self.agent_names, key=len, reverse=True)]
        alternatives = "|".join(names + ["both", "all"])
        self._mention_re = re.compile(
            rf"@({alternatives})(?![\w-])", re.IGNORECASE
        )

    def parse_mentions(self, text: str, owner=None) -> list[str]:
        if owner and "/" in text and "@" in text:
            active = self._online_checker() if self._online_checker else self.agent_names
            text = local_tags(text, owner, active)
        mentions = set()
        for match in self._mention_re.finditer(text):
            name = match.group(1).lower()
            if name in ("both", "all"):
                # Only tag online agents when using @all
                if self._online_checker:
                    online = self._online_checker()
                    mentions.update(n for n in self.agent_names if n in online)
                else:
                    mentions.update(self.agent_names)
            else:
                mentions.add(name)
        return list(mentions)

    def is_agent(self, sender: str) -> bool:
        return sender.lower() in self.agent_names

    def human_targets(self, text: str, owner=None) -> list[str]:
        """Who a person's message is for. Reads no channel state and changes none."""
        mentions = self.parse_mentions(text, owner)
        if mentions:
            return mentions
        # A tag for another person's agent must never fall back to Everyone.
        if owner and _QUALIFIED.search(text):
            return []
        if self.default_mention in ("both", "all"):
            return list(self.agent_names)
        if self.default_mention == "none":
            return []
        return [self.default_mention]

    def get_targets(self, sender: str, text: str, channel: str = "general", *, owner=None) -> list[str]:
        """Determine which agents should receive this message."""
        ch = self._get_ch(channel)

        if not self.is_agent(sender):
            # Human message resets hop counter and unpauses
            ch["hop_count"] = 0
            ch["paused"] = False
            ch["guard_emitted"] = False
            return self.human_targets(text, owner)
        else:
            # Agent message: blocked while loop guard is active
            if ch["paused"]:
                return []
            # Only route if explicit @mention
            if owner:
                from wingsdesk.sharing.mentions import routing_tags
                text = routing_tags(text)
            mentions = self.parse_mentions(text, owner)
            if not mentions:
                return []
            ch["hop_count"] += 1
            if ch["hop_count"] > self.max_hops:
                ch["paused"] = True
                return []
            # Don't route back to self
            return [m for m in mentions if m != sender]

    def continue_routing(self, channel: str = "general"):
        """Resume after loop guard pause."""
        ch = self._get_ch(channel)
        ch["hop_count"] = 0
        ch["paused"] = False
        ch["guard_emitted"] = False

    def is_paused(self, channel: str = "general") -> bool:
        return self._get_ch(channel)["paused"]

    def is_guard_emitted(self, channel: str = "general") -> bool:
        return self._get_ch(channel)["guard_emitted"]

    def set_guard_emitted(self, channel: str = "general"):
        self._get_ch(channel)["guard_emitted"] = True

    def update_agents(self, names: list[str]):
        """Replace the agent name set and rebuild the mention regex."""
        self.agent_names = set(n.lower() for n in names)
        self._build_pattern()

    def rename_channel(self, old_name: str, new_name: str):
        if old_name in self._channels:
            self._channels[new_name] = self._channels.pop(old_name)

    def delete_channel(self, name: str):
        self._channels.pop(name, None)
