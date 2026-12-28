"""Job store — bounded work conversations with threaded messages."""

import json
import math
import time
from wingsdesk.message_limits import MESSAGE_CHARS
from wingsdesk.server.work_store import EditConflict, Store, read_json, write_json
from wingsdesk.server import once
import uuid


def accepts_work(job):
    """Both To do (open) and Active (done) accept work until a person closes the job."""
    return bool(job and job.get("status") in ("open", "done"))


def _report_time(job):
    value = job.get("ready")
    if job.get("status") == "done" and type(value) in (float, int) and 0 < value < 1e12:
        return value
    return 0.0


MAX_BODY = MESSAGE_CHARS  # a job made from a message has room for all of it


def too_long(body):
    """What to tell somebody whose text does not fit, or "". It is never cut without a word."""
    length = len((body or "").strip())
    return f"A job description can have at most {MAX_BODY:,} characters. This one has {length:,}." if length > MAX_BODY else ""


def job_record(*, title, job_type, channel, created_by, anchor_msg_id=None, assignee=None, body=None, uid=None, status=None,
               created_at=None, updated_at=None):
    """What a new job is, without its number and its place in the list."""
    now = time.time()
    return {"uid": uid or str(uuid.uuid4()), "type": job_type, "title": title.strip()[:120], "body": (body or "").strip(),
            "status": status or "done", "channel": channel, "created_by": created_by, "assignee": assignee or "",
            "anchor_msg_id": anchor_msg_id, "messages": [], "created_at": created_at or now, "updated_at": updated_at or now}


class JobStore(Store):
    def __init__(self, path: str):
        super().__init__(path)
        self._jobs: list[dict] = []
        self.search_epoch = 0
        self._last_ready = 0.0
        # Jobs that went into another list: old number -> {room, id}. A number in here is never given again.
        self._moved_path = self._path.with_name(self._path.stem + "-moved.json")
        self.moved = {int(k): v for k, v in (read_json(self._moved_path, "links to moved jobs", lambda d: isinstance(d, dict)
                      and all(k.isdigit() and isinstance(v, dict) for k, v in d.items())) or {}).items()}
        self._next_id = max(self._kept_next, max(self.moved, default=0) + 1)
        self._load()

    def _load(self, *, recover=False):
        if recover:
            self._next_id = max(self._kept_next, max(self.moved, default=0) + 1)
            self._jobs = []
        try:
            raw = json.loads(self._path.read_text("utf-8"))
            self._check_rows(raw)
            if isinstance(raw, list):
                self._jobs = raw
                self._number_rows(self._jobs)
                if self._jobs:
                    self._last_ready = max(self._last_ready, max(map(_report_time, self._jobs)))
                    if self._ensure_sort_orders_locked() and not recover:
                        self._save()
        except FileNotFoundError:
            return
        except (ValueError, KeyError, RecursionError):
            if recover:
                raise
            self._preserve_damage()
            self._jobs = []

    def _rows(self):
        return self._jobs

    def _save(self):
        self.search_epoch += 1
        self._write(self._jobs)

    def _next_sort_order_locked(self, status: str) -> int:
        max_order = 0
        for a in self._jobs:
            if a.get("status") != status:
                continue
            try:
                max_order = max(max_order, int(a.get("sort_order", 0)))
            except (TypeError, ValueError):
                continue
        return max_order + 1

    def _ensure_sort_orders_locked(self):
        max_by_group: dict[str, int] = {}
        changed = False
        for a in self._jobs:
            key = a.get("status", "open")
            try:
                cur = int(a.get("sort_order", 0))
            except (TypeError, ValueError):
                cur = 0
            if cur > 0:
                max_by_group[key] = max(max_by_group.get(key, 0), cur)

        for a in self._jobs:
            key = a.get("status", "open")
            try:
                cur = int(a.get("sort_order", 0))
            except (TypeError, ValueError):
                cur = 0
            if cur <= 0:
                next_order = max_by_group.get(key, 0) + 1
                a["sort_order"] = next_order
                max_by_group[key] = next_order
                changed = True
        return changed

    def list_all(self, channel: str | None = None,
                 status: str | None = None) -> list[dict]:
        """List jobs, optionally filtered by channel and/or status."""
        with self._lock:
            changed = self._ensure_sort_orders_locked()
            if changed:
                self._save()
            result = list(self._jobs)
        if channel:
            result = [a for a in result if a.get("channel") == channel]
        if status:
            result = [a for a in result if a.get("status") == status]
        return result

    def get(self, job_id: int) -> dict | None:
        with self._lock:
            for a in self._jobs:
                if a["id"] == job_id:
                    return dict(a)
            return None

    def create(self, title: str, job_type: str, channel: str,
               created_by: str, anchor_msg_id: int | None = None,
               assignee: str | None = None,
               body: str | None = None,
               uid: str | None = None,
               status: str | None = None,
               created_at: float | None = None,
               updated_at: float | None = None, creator_id: str | None = None, request: str | None = None) -> dict:
        """Create a new job. Returns the job dict. `request`: once.mark(). The same one again makes nothing: the job that is
        there comes back, `repeated`. Until finishing() is through, it is `unfinished`."""
        with self._lock:
            if before := self._made(request):
                return before
            a = job_record(title=title, job_type=job_type, channel=channel, created_by=created_by, anchor_msg_id=anchor_msg_id,
                           assignee=assignee, body=body, uid=uid, status=status, created_at=created_at, updated_at=updated_at)
            a = {"id": self._next_id, **a, "sort_order": self._next_sort_order_locked(a["status"])}
            if creator_id is not None:
                a["creator_id"] = creator_id
            if request:
                a.update(request=request, unfinished=True)
            self._next_id += 1
            self._jobs.append(a)
            self._save()
        self._fire("create", a)
        return a

    def _made(self, request):
        """A removed job is not found: the person wants a new one."""
        if row := once.find(self._jobs, request, lambda a: a["status"] == "archived"):
            return dict(row, repeated=True)

    def made(self, request):
        with self._lock:
            return self._made(request)

    def bring_in(self, records):
        """Whole jobs from an archive, in one save. They get their numbers here."""
        with self._lock:
            for record in records:
                self._jobs.append({"id": self._next_id, **record, "sort_order": self._next_sort_order_locked(record["status"])})
                self._next_id += 1
            if records:
                self._save()

    def anchor(self, messages):
        """{uid of a job: the message it was made from}."""
        with self._lock:
            for a in self._jobs:
                if a.get("uid") in messages:
                    a["anchor_msg_id"] = messages[a["uid"]]
            self._save()

    def update_status(self, job_id: int, status: str, *, shared=False) -> dict | None:
        """Update job status. Valid: open, done, archived."""
        if status not in ("open", "done", "archived"):
            return None
        return self.update_fields(job_id, status=status, shared=shared)

    def update_fields(self, job_id, *, status=None, title=None, assignee=None, shared=False, expected_title=None):
        """Persist a board edit as a single snapshot."""
        with self._lock:
            for a in self._jobs:
                if a["id"] == job_id:
                    if expected_title is not None and a["title"] != expected_title:
                        raise EditConflict
                    old_status = a.get("status")
                    next_order = None
                    if status is not None and old_status != status:
                        if status not in ("open", "done", "archived"):
                            return None
                        if shared and status == "archived":
                            a["previous_status"] = old_status
                        next_order = self._next_sort_order_locked(status)
                        if old_status == "archived":
                            a["reopened_at"] = time.time()  # an earlier request to close it is used up
                        a["status"] = status
                        a.pop("ready", None)  # a person decided: the report is answered
                        a.pop("finished", None)
                    if title is not None:
                        a["title"] = title.strip()[:120]
                    if assignee is not None:
                        a["assignee"] = assignee.strip()
                    a["updated_at"] = time.time()
                    if next_order is not None:
                        a["sort_order"] = next_order
                    self._save()
                    result = dict(a)
                    break
            else:
                return None
        self._fire("update", result)
        return result

    def ask(self, job_id, agents) -> dict | None:
        """A person asks agents to start, or says what is missing. Earlier reports no longer count."""
        with self._lock:
            job = next((a for a in self._jobs if a["id"] == job_id), None)
            if job is None:
                return None
            if job["status"] != "done":
                job["sort_order"] = self._next_sort_order_locked("done")
                job["status"] = "done"
            job.pop("ready", None)
            job.pop("finished", None)
            job["asked"] = list(agents)
            job["asked_at"] = job["updated_at"] = time.time()
            self._save()
            result = dict(job)
        self._fire("update", result)
        return result

    def report(self, job_id, agent, read_at=0.0) -> str:
        """An agent says that its part is finished. A person closes a job, or tells an agent to.
        Returns ready, waiting (others were asked too), again (already ready), unread (a person wrote what is
        missing and the agent has not read it), closed or missing."""
        with self._lock:
            job = next((a for a in self._jobs if a["id"] == job_id), None)
            if job is None:
                return "missing"
            if not accepts_work(job):
                return "closed"
            if read_at < job.get("asked_at", 0):
                return "unread"
            if job.get("ready"):
                return "again"
            finished = job.setdefault("finished", [])
            if agent not in finished:
                finished.append(agent)
            ready = all(name in finished for name in job.get("asked", []))
            if ready:
                # A cursor must advance even for two reports in the same clock tick.
                job["ready"] = max(time.time(), math.nextafter(self._last_ready, math.inf))
                if job["status"] != "done":
                    job["sort_order"] = self._next_sort_order_locked("done")
                    job["status"] = "done"
            job["updated_at"] = time.time()
            self._save()
            if ready:
                self._last_ready = job["ready"]
            result = dict(job)
        self._fire("update", result)
        return "ready" if ready else "waiting"

    def ready_summary(self, after):
        """Count new, still outstanding reports. First poll just establishes a baseline."""
        with self._lock:
            latest = self._last_ready
            if after is None or after >= latest:
                return latest, 0
            return latest, sum(_report_time(job) > after for job in self._jobs)

    def rename_channel(self, old_name: str, new_name: str):
        with self._lock:
            moved = [a for a in self._jobs if a.get("channel") == old_name]
            for a in moved:
                a["channel"] = new_name
            if moved:
                self._save()

    def delete_channel(self, name: str):
        """Its jobs move to #general as they are, where they can still be read, finished or deleted."""
        self._to_general(lambda a: a.get("channel") == name, f"#{name} was deleted. This job moved here.")

    def stay(self, job_id, text):
        """Its channel became a shared one, and this job stays private."""
        self._to_general(lambda a: a["id"] == job_id, text)

    def _to_general(self, which, text):
        with self._lock:
            moved = [a for a in self._jobs if which(a)]
            for a in moved:
                a["channel"] = "general"
                a["messages"].append(dict(id=len(a["messages"]), uid=str(uuid.uuid4()), sender="system", type="system", attachments=[],
                                          text=text,
                                          time=time.strftime("%H:%M:%S"), timestamp=time.time()))
            if moved:
                self._save()
            moved = [dict(a) for a in moved]
        for a in moved:
            self._fire("update", a)

    # --- A private channel becomes a shared one (job_move.py) ---

    def number(self, uid):
        with self._lock:
            return next((a["id"] for a in self._jobs if uid and a.get("uid") == uid), None)

    def adopt(self, job):
        """Takes a job of another list as it is, with its number if that is free. One that is here already only gets the
        messages it doesn't have. Returns its number here."""
        with self._lock:
            here = next((a for a in self._jobs if a.get("uid") == job["uid"]), None)
            if here:
                known = {m.get("uid") for m in here["messages"]}
                new = [m for m in job["messages"] if m["uid"] not in known]
                if job["updated_at"] > here["updated_at"]:
                    here.update({k: v for k, v in job.items() if k not in ("id", "messages")})
                elif not new:
                    return here["id"]
                here["messages"] += [dict(m, id=len(here["messages"]) + n) for n, m in enumerate(new)]
            else:
                here = dict(job)
                if here["id"] in self.moved or any(a["id"] == here["id"] for a in self._jobs):
                    here["id"] = self._next_id
                self._next_id = max(self._next_id, here["id"] + 1)
                self._jobs.append(here)
            self._save()
            return here["id"]

    def reserve(self, number, place=None):
        """An older message can lead to this number: it is never given to another job."""
        with self._lock:
            self._reserve(number, place)

    def _reserve(self, number, place):
        moved = {**self.moved, number: place or {}}
        write_json(self._moved_path, moved)
        self.moved = moved
        self._next_id = max(self._next_id, number + 1)

    def hand_over(self, job, room, number, channel):
        """The other list has it now, as `number`. False: somebody changed it since `job` was read."""
        job_id = job["id"]
        with self._lock:
            if job not in self._jobs:
                return False
            self._reserve(job_id, dict(room=room, id=number))
            with self._releasing(job["messages"]):  # the shared list has its own copies
                self._jobs = [a for a in self._jobs if a["id"] != job_id]
                self._save()
        self._fire("moved", dict(id=job_id, channel=channel, number=number))
        return True

    def update_title(self, job_id: int, title: str) -> dict | None:
        return self.update_fields(job_id, title=title)

    def add_message(self, job_id: int, sender: str, text: str,
                    attachments: list | None = None,
                    msg_type: str = "chat",
                    uid: str | None = None,
                    timestamp: float | None = None,
                    time_str: str | None = None, *, member_id=None, agent=None, client_id=None) -> dict | None:
        """Add a message to a job's conversation. Returns the message.
        `client_id`: the sender's own mark. The same one again stores nothing: the message that is there comes back, `repeated`.
        Until finishing() is through, a message with this mark is `unfinished`."""
        with self._lock:
            for a in self._jobs:
                if a["id"] == job_id:
                    if before := self._sent(a, sender, client_id, member_id, agent):
                        return before
                    msg_id = len(a["messages"])
                    ts = timestamp if timestamp is not None else time.time()
                    msg = {
                        "id": msg_id,
                        "uid": uid or str(uuid.uuid4()),
                        "sender": sender,
                        "text": text.strip(),
                        "time": time_str or time.strftime("%H:%M:%S"),
                        "timestamp": ts,
                        "attachments": attachments or [],
                    }
                    if member_id is not None:
                        msg.update(member_id=member_id,kind="person")
                    if agent:
                        msg.update(kind="agent",owner_member_id=member_id,owner=agent)
                    if msg_type != "chat":
                        msg["type"] = msg_type
                    if client_id:
                        msg.update(client_id=client_id, unfinished=True)
                    a["messages"].append(msg)
                    a["updated_at"] = time.time()
                    self._save()
                    result_msg = dict(msg)
                    result_msg["job_id"] = job_id
                    break
            else:
                return None
        self._fire("message", {"job_id": job_id, "message": result_msg})
        return result_msg

    @staticmethod
    def _sent(job, sender, client_id, member_id=None, agent=None):
        """A name alone does not say who it was: two members can have an agent of the same name."""
        if client_id:
            for m in reversed(job["messages"]):
                if (m.get("client_id") == client_id and not m.get("deleted") and m["sender"] == sender
                        and m.get("member_id") == member_id and (m.get("kind") == "agent") == bool(agent)):
                    return dict(m, job_id=job["id"], repeated=True)

    def sent_before(self, job_id, sender, client_id, member_id=None, agent=None):
        """The message, if this sender sent it already and only its answer was lost."""
        with self._lock:
            return next((self._sent(a, sender, client_id, member_id, agent) for a in self._jobs if a["id"] == job_id), None)

    def _stored(self, item):
        if "job_id" not in item:
            return super()._stored(item)
        return next((m for a in self._jobs if a["id"] == item["job_id"] for m in a["messages"] if m.get("uid") == item["uid"]), {})

    def get_messages(self, job_id: int) -> list[dict] | None:
        """Get all messages for a job."""
        with self._lock:
            for a in self._jobs:
                if a["id"] == job_id:
                    return list(a["messages"])
            return None

    def resolve_message(self, job_id, index, resolution):
        with self._lock:
            job = next((j for j in self._jobs if j["id"] == job_id), None)
            if not job or not 0 <= index < len(job["messages"]):
                return None
            msg = job["messages"][index]
            if msg.get("deleted") or msg.get("resolved"):
                return None
            msg["resolved"] = resolution
            self._save()
            return dict(msg)

    def react(self, job_id, index, who, emoji):
        """The same WhatsApp rule as in channels (store.MessageStore.react), for a message of a job thread."""
        from wingsdesk.server.store import REACTABLE, reaction_emoji
        emoji = reaction_emoji(emoji)
        if emoji is None or not who:
            return None, "not an emoji"
        with self._lock:
            job = next((j for j in self._jobs if j["id"] == job_id), None)
            if not job or type(index) is not int or not 0 <= index < len(job["messages"]):
                return None, "message not found"
            msg = job["messages"][index]
            if msg.get("deleted") or msg.get("type", "chat") not in REACTABLE:
                return None, "message not found"
            before = msg.get("reactions")
            reactions = dict(before or {})
            if not emoji or reactions.get(who) == emoji:
                if who not in reactions:
                    return reactions, None
                reactions.pop(who)
            else:
                reactions.pop(who, None)
                reactions[who] = emoji
            if reactions:
                msg["reactions"] = reactions
            else:
                msg.pop("reactions", None)
            try:
                self._save()
            except Exception:
                if before is None:
                    msg.pop("reactions", None)
                else:
                    msg["reactions"] = before
                raise
            return reactions, None

    def delete_message(self, job_id: int, msg_id: int) -> dict | None:
        """Soft-delete a message from a job conversation by message id."""
        with self._lock:
            for a in self._jobs:
                if a["id"] != job_id:
                    continue
                msgs = a.get("messages", [])
                hit = None
                for i, m in enumerate(msgs):
                    try:
                        mid = int(m.get("id", -1))
                    except (TypeError, ValueError):
                        mid = -1
                    if mid == msg_id:
                        hit = (i, m)
                        break
                if hit is None:
                    return None
                _, msg = hit
                if msg.get("deleted"):
                    return {"job_id": job_id, "message_id": msg_id}
                with self._releasing([dict(msg)]):
                    msg["deleted"] = True
                    msg["text"] = ""
                    msg["attachments"] = []
                    msg["updated_at"] = time.time()
                    a["updated_at"] = time.time()
                    self._save()
                payload = {"job_id": job_id, "message_id": msg_id}
                break
            else:
                return None
        self._fire("message_delete", payload)
        return payload

    def delete(self, job_id: int) -> dict | None:
        """Permanently delete a job."""
        with self._lock:
            for i, a in enumerate(self._jobs):
                if a["id"] == job_id:
                    with self._releasing(a["messages"]):
                        removed = self._jobs.pop(i)
                        self._save()
                    result = dict(removed)
                    break
            else:
                return None
        self._fire("delete", result)
        return result

    def reorder(self, status: str, ordered_ids: list[int]) -> list[dict]:
        """Reorder jobs within a status group by explicit id order (top to bottom)."""
        if status not in ("open", "done", "archived"):
            return []
        with self._lock:
            self._ensure_sort_orders_locked()
            group = [
                a for a in self._jobs
                if a.get("status") == status
            ]
            if not group:
                return []

            by_id = {int(a["id"]): a for a in group}
            ordered: list[int] = []
            seen = set()
            for raw in ordered_ids:
                try:
                    aid = int(raw)
                except (TypeError, ValueError):
                    continue
                if aid in by_id and aid not in seen:
                    ordered.append(aid)
                    seen.add(aid)

            if not ordered:
                return []

            existing_sorted = sorted(
                group,
                key=lambda x: (int(x.get("sort_order", 0) or 0), float(x.get("updated_at", 0) or 0)),
                reverse=True,
            )
            for a in existing_sorted:
                aid = int(a["id"])
                if aid not in seen:
                    ordered.append(aid)

            changed: list[dict] = []
            n = len(ordered)
            for idx, aid in enumerate(ordered):
                item = by_id.get(aid)
                if not item:
                    continue
                new_order = n - idx
                old_order = int(item.get("sort_order", 0) or 0)
                if old_order != new_order:
                    item["sort_order"] = new_order
                    changed.append(dict(item))

            if changed:
                self._save()

        for item in changed:
            self._fire("update", item)
        return changed
