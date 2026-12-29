"""Short-lived, host-owned routing for explicit cross-member agent mentions."""
from collections import OrderedDict
from dataclasses import dataclass, field
import time

from .mentions import routing_tags
from .relay import targeted


@dataclass
class Discussion:
    root: str
    writer: str
    expires: float
    turns: int = 0
    messages: set = field(default_factory=set)
    participants: dict = field(default_factory=dict)


class Discussions:
    def __init__(self, host):
        self.host = host
        self.roots = OrderedDict()
        self.deliveries = OrderedDict()

    def agents(self, room, writer):
        h = self.host
        if writer != "owner" and not h.one("SELECT 1 FROM members WHERE room=? AND id=?", room, writer):
            return {}
        allowed = h.policy.rows(writer)
        agents = {}
        for key, item in h.policy.added(room).items():
            grant = allowed.get(key)
            token = key if writer == "owner" else grant["request"] if grant and grant["state"] == "allowed" else None
            agents["owner", item["name"]] = (h.owner, key, token, True)
        for r in h.db.execute("""SELECT o.id,o.member,o.name,m.name person,a.id grant_id,a.state
                FROM offers o JOIN members m ON m.id=o.member
                LEFT JOIN relay_requests a ON a.offer=o.id AND a.writer=? WHERE m.room=?""", (writer, room)):
            mid, key = r["member"], r["id"]
            token = key if mid == writer else r["grant_id"] if r["state"] == "allowed" else None
            agents[mid, r["name"]] = (r["person"], key, token,
                h.relay.online(mid) and key not in h.relay.stopped.get(mid, ()))
        return agents

    def start(self, msg, local=None):
        if msg.get("type") != "chat" or msg.get("origin") not in (None, "human", "guest"):
            return
        room, writer = msg["shared_channel_id"], msg["member_id"]
        if local is None and "@" not in msg["text"]:
            return
        root = msg["uid"]
        if root not in self.roots:
            self.roots[root] = Discussion(root, writer, time.monotonic()+1800, messages={msg["id"]})
            if len(self.roots) > 512:
                self.roots.popitem(last=False)
        for agent, info in self.agents(room, writer).items():
            mid, name = agent
            if local is not None:
                if agent != ("owner", local):
                    continue
            elif mid == "owner" or not targeted(msg["text"], info[0], name, mid == writer):
                continue
            if info[2] and info[3]:
                self.roots[root].participants[agent] = (msg["id"], info)

    def valid(self, room, root):
        d = self.roots.get(root)
        msg = self.host.messages.get(root)
        return d if d and d.expires > time.monotonic() and msg and msg.get("shared_channel_id") == room else None

    def route(self, msg, limit, paused):
        room, channel = msg["shared_channel_id"], msg["channel"]
        source = (msg["member_id"], msg["sender"])
        tags = {tag[1:].casefold() for tag in routing_tags(msg["text"]).split() if "/" in tag}
        if not tags:
            return
        # A quoted name cannot select a requester. An explicit reply can name
        # any message in the same discussion. Without one, never guess between people.
        reply = msg.get("reply_to")
        matches = {}
        for root, discussion in reversed(self.roots.items()):
            if (source in discussion.participants and self.valid(room, root)
                    and (reply is None or reply in discussion.messages)):
                matches.setdefault(discussion.writer, discussion)
        d = next(iter(matches.values())) if len(matches) == 1 else None
        parent, identity = d.participants[source] if d else (None, None)
        agents = self.agents(room, d.writer) if d else {}
        if not agents:
            agents = self.agents(room, "owner")
            d = None
        for target, info in agents.items():
            tag = f"{info[0]}/{target[1]}"
            if source[0] == target[0] or tag.casefold() not in tags:
                continue
            reason = None
            if not d or msg["id"] <= parent:
                reason = "no matching active request, reply to the request or write again to continue"
            elif paused:
                reason = "discussion paused"
            elif agents.get(source) != identity or not info[2]:
                reason = "access unavailable"
            elif not info[3]:
                reason = "agent offline or stopped"
            elif d.turns >= limit:
                reason = f"stopped after {limit} turns, write to continue"
            if reason:
                self.host.notice(channel, f"{tag} was not woken: {reason}.")
                continue
            d.turns += 1
            d.messages.add(msg["id"])
            d.participants[target] = (msg["id"], info)
            self.deliveries.setdefault(msg["uid"], {})[target] = (d.root, source, identity, info)
            if len(self.deliveries) > 1024:
                self.deliveries.popitem(last=False)

    def for_message(self, msg, recipient):
        if msg.get("origin") != "agent":
            return []
        room = msg["shared_channel_id"]
        out = []
        pending = self.deliveries.get(msg["uid"], {})
        for target, (root, source, before, info) in list(pending.items()):
            if target[0] != recipient:
                continue
            d = self.valid(room, root)
            if recipient == "owner":
                del pending[target]  # host dispatch runs once, even if a broadcast is repeated
            if not d or d.participants.get(target) != (msg["id"], info):
                continue
            agents = self.agents(room, d.writer)
            if agents.get(source) != before or agents.get(target) != info:
                continue
            out.append(dict(writer=d.writer, offer=info[1], name=target[1], grant=info[2], number=msg["id"]))
        return out
