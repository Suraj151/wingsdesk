"""Host-owned job and rule stores. Every channel has its own pair of ordinary stores."""

from collections import deque
from dataclasses import dataclass
from pathlib import Path
import re
import secrets
from fastapi import HTTPException
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.rules import RuleStore
from wingsdesk.sharing.relay import targeted


@dataclass(frozen=True)
class Actor:
    id: str
    name: str
    agent: str = ""

    @property
    def owner(self):
        return self.id == "owner" and not self.agent

    @property
    def sender(self):
        return self.agent or self.name


def field(data, key, size, required=False):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > size or (required and not value.strip()):
        raise HTTPException(422, f"Invalid {key}")
    return value.strip()


def exists(value):
    if value is None:
        raise HTTPException(404, "Item not found")
    return value


def rule_action(rules, actor, data):
    action = field(data, "action", 20, True)
    if action == "propose":
        return rules.propose(
            field(data, "text", 160, True), actor.sender, field(data, "reason", 240), creator_id=actor.id
        )
    if not actor.owner:
        rid = data.get("id")
        rule = rules.get(rid) if type(rid) is int else None
        if (
            not actor.agent
            and action == "delete"
            and rule
            and rule["status"] == "pending"
            and rule.get("creator_id") == actor.id
        ):
            return rules.delete(rid)
        raise HTTPException(403, "Only the host can manage rules")
    if action == "remind":
        rules.set_remind()
        return {"ok": True}
    rid = data.get("id")
    if type(rid) is not int:
        raise HTTPException(422, "Missing rule ID")
    if action == "edit":
        return exists(
            rules.edit(
                rid,
                field(data, "text", 160, True) if "text" in data else None,
                field(data, "reason", 240) if "reason" in data else None,
            )
        )
    methods = {
        "activate": rules.activate,
        "draft": rules.make_draft,
        "deactivate": rules.deactivate,
        "delete": rules.delete,
    }
    if action not in methods:
        raise HTTPException(422, "Unknown rule action")
    return exists(methods[action](rid))


def patch_job(jobs, jid, data):
    status = field(data, "status", 12)
    if "status" in data and status not in ("open", "done", "archived"):
        raise HTTPException(422, "Invalid status")
    title = field(data, "title", 120, "title" in data)
    assignee = field(data, "assignee", 128)
    result = None
    for key, method, value in (
        ("status", jobs.update_status, status),
        ("title", jobs.update_title, title),
        ("assignee", jobs.update_assignee, assignee),
    ):
        if key in data:
            result = method(jid, value)
    return exists(result)


class Channel:
    def check(self, actor, method, path, data):
        if (
            actor.agent
            and method != "GET"
            and not (method == "POST" and (path == "rules" or re.fullmatch(r"jobs/[0-9]+/messages", path)))
        ):
            raise HTTPException(403, "Agents may comment and propose rules")

    def apply_rule(self, actor, data):
        self.check(actor, "POST", "rules", data)
        return rule_action(self.rules, actor, data)


class LocalChannel(Channel):
    def __init__(self, jobs, rules):
        self.jobs, self.rules = jobs, rules


class SharedChannel(Channel):
    def check(self, actor, method, path, data):
        super().check(actor, method, path, data)
        if not actor.id:
            raise HTTPException(403, "Membership required")


class JoinedChannel(SharedChannel):
    def __init__(self, member):
        self.member = member

    def check(self, actor, method, path, data):
        super().check(actor, method, path, data)
        if actor.id != self.member.member_id or self.member.status == "removed":
            raise HTTPException(403, "Membership unavailable")

    async def run(self, channel, actor, method, path, data):
        self.check(actor, method, path, data)
        reply = await self.member.link.call(
            "POST", "/work", dict(method=method, path=path, data=data, agent=actor.agent)
        )
        if "result" not in reply:
            raise HTTPException(502, "Channel unavailable")
        return reply["result"]


class HostedChannel(SharedChannel):
    def check(self, actor, method, path, data):
        super().check(actor, method, path, data)
        if actor.id != "owner" and not self.host.one(
            "SELECT 1 FROM members WHERE room=? AND id=?", self.room, actor.id
        ):
            raise HTTPException(403, "Membership unavailable")

    def __init__(self, host, room):
        self.host, self.room = host, room
        directory = host.work_root / room
        self.jobs = JobStore(str(directory / "jobs.json"))
        self.rules = RuleStore(str(directory / "rules.json"))
        self.wakes = deque(maxlen=512)
        self.version = host.one("SELECT version FROM work_versions WHERE room=?", room)
        self.version = self.version[0] if self.version else 0

    def snapshot(self, actor):
        return dict(
            jobs=self.jobs.list_all(),
            rules=self.rules.list_all(),
            me=actor.id,
            can_approve=actor.owner,
            version=self.version,
            epoch=self.rules.epoch,
        )

    def change(self, channel):
        self.version += 1
        with self.host.db:
            self.host.db.execute(
                "INSERT OR REPLACE INTO work_versions VALUES(?,?)", (self.room, self.version)
            )
            self.host.bump(self.room)
        self.host.work_changed(channel, self.version)

    def sync(self, member, since):
        result = {"work_version": self.version}
        if since is not None and since != self.version:
            result["work_mentions"] = [
                w for w in self.wakes if w["version"] > since and w["target"] == member
            ]
        return result

    def targets(self, actor, text):
        h = self.host
        agents = h.policy.added(self.room)
        guests = list(
            h.db.execute(
                "SELECT o.name,o.id,o.member,m.name FROM offers o JOIN members m ON o.member=m.id WHERE m.room=?",
                (self.room,),
            )
        )
        own = {n.lower() for n, _, mid, _ in guests if mid == actor.id}
        for key, a in agents.items():
            if targeted(text, h.owner, a["name"], a["name"].lower() not in own) and (
                actor.owner or (self.room, actor.id, key) in h.policy.permissions
            ):
                yield "owner", a["name"], key
        permitted = {r["id"] for r in h.relay.access(self.room, actor.id) if r["state"] == "allowed"}
        for name, key, mid, owner in guests:
            if (mid == actor.id or key in permitted) and targeted(text, owner, name, mid == actor.id):
                yield mid, name, key

    async def mention(self, channel, actor, jid, msg):
        if actor.agent or "@" not in msg["text"]:
            return
        for target, name, key in self.targets(actor, msg["text"]):
            if target == "owner":
                await self.host.work_trigger(channel, name, jid, actor.id)
            else:
                self.wakes.append(
                    dict(
                        target=target,
                        offer=key,
                        writer=actor.id,
                        job_id=jid,
                        version=self.version,
                        message_id=msg["id"],
                    )
                )

    async def run(self, channel, actor, method, path, data):
        if not isinstance(data, dict):
            raise HTTPException(422, "Invalid request")
        self.check(actor, method, path, data)
        if path == "workspaces" and method in ("GET", "POST"):
            from wingsdesk.server import workspaces
            new = workspaces.name(data.get("name")) if method == "POST" else None
            with self.host.db:
                result = workspaces.catalog(self.host.db, self.room, new)
            if new:
                self.change(channel)
            return result
        if method == "GET":
            if not path:
                return self.snapshot(actor)
            if path == "jobs":
                return self.jobs.list_all(status=data.get("status") or None)
            if path == "rules":
                return self.rules.list_all()
            if path == "active":
                return dict(self.rules.active_list(), room=self.room)
            match = re.fullmatch(r"jobs/([0-9]{1,16})(/messages)?", path)
            if match:
                return exists((self.jobs.get_messages if match[2] else self.jobs.get)(int(match[1])))
            raise HTTPException(404, "Unknown work item")
        if path == "rules" and method == "POST":
            result = rule_action(self.rules, actor, data)
        elif path == "jobs" and method == "POST":
            status = data.get("status", "done")
            if status not in ("open", "done", "archived"):
                raise HTTPException(422, "Invalid status")
            result = self.jobs.create(
                field(data, "title", 120, True),
                field(data, "type", 30) or "job",
                self.room,
                actor.name,
                assignee=field(data, "assignee", 128),
                body=field(data, "body", 1000),
                status=status,
                creator_id=actor.id,
            )
        elif path == "jobs/reorder" and method == "POST":
            ids = data.get("ordered_ids")
            if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
                raise HTTPException(422, "Invalid order")
            rows = self.jobs.reorder(field(data, "status", 12, True), ids)
            result = dict(ok=True, updated=len(rows))
        else:
            match = re.fullmatch(r"jobs/([0-9]{1,16})(?:/messages(?:/([0-9]{1,16})(/resolve)?)?)?", path)
            if not match:
                raise HTTPException(404, "Unknown job")
            jid = int(match[1])
            job = exists(self.jobs.get(jid))
            if "/messages" not in path:
                if method == "PATCH":
                    result = patch_job(self.jobs, jid, data)
                elif method == "DELETE":
                    if not actor.owner and actor.id != job.get("creator_id"):
                        raise HTTPException(403, "Only the creator or host can remove a job")
                    if data.get("permanent") is True:
                        result = self.jobs.delete(jid)
                        for msg in job["messages"]:
                            self.host.files.purge("room=? AND uid=?", (self.room, "job:" + msg["uid"]))
                    else:
                        result = self.jobs.update_status(jid, "archived")
                else:
                    raise HTTPException(405)
            elif match[2] is None and method == "POST":
                ids = data.get("file_ids", [])
                if not isinstance(ids, list) or actor.agent and ids:
                    raise HTTPException(422, "Invalid files")
                files = self.host.files.drafts(self.room, actor.id, ids, None)
                text = field(data, "text", 16384, not files)
                kind = field(data, "type", 24) or "chat"
                if kind not in ("chat", "suggestion", "proposal"):
                    raise HTTPException(422, "Invalid message type")
                result = self.jobs.add_message(
                    jid,
                    actor.sender,
                    text,
                    files,
                    kind,
                    member_id=actor.id,
                    agent=actor.name if actor.agent else None,
                )
                if files:
                    with self.host.db:
                        self.host.db.executemany(
                            "UPDATE files SET uid=? WHERE file_id=? AND room=? AND author=? AND uid IS NULL",
                            [("job:" + result["uid"], key, self.room, actor.id) for key in ids],
                        )
                self.change(channel)
                await self.mention(channel, actor, jid, result)
                return result
            elif match[2] is not None:
                idx = int(match[2])
                if idx >= len(job["messages"]):
                    raise HTTPException(404, "Message missing")
                msg = job["messages"][idx]
                if method == "DELETE" and not match[3]:
                    if not actor.owner and (msg.get("member_id") != actor.id or msg.get("kind") == "agent"):
                        raise HTTPException(403, "Only the author or host can delete a message")
                    result = exists(self.jobs.delete_message(jid, idx))
                    self.host.files.purge("room=? AND uid=?", (self.room, "job:" + msg["uid"]))
                elif method == "POST" and match[3]:
                    resolution = data.get("resolution", "dismissed")
                    if resolution not in ("accepted", "dismissed"):
                        raise HTTPException(422, "Invalid resolution")
                    exists(self.jobs.resolve_message(jid, idx, resolution))
                    result = dict(ok=True, resolution=resolution)
                else:
                    raise HTTPException(405)
            else:
                raise HTTPException(405)
        self.change(channel)
        return result
