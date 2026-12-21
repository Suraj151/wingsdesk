"""Skills: named, reusable instructions (a SKILL.md text) that someone uses by writing #skill-name in a message.

A skill is text only. Nothing in it runs: an agent reads it when a message names it, and still acts within the
workspace permission. Agents never pick a skill on their own. An agent may propose one; it stays a proposal until a
person accepts it on the Skills page.

Like rules, a skill holds in a list of private channels, or in all of them (`channels` missing). In this first version
skills belong to this computer's private channels only; team channels don't see them.
"""

import json
import re
import time
import uuid

from wingsdesk.server.work_store import Store

NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
MAX_NAME_CHARS = 64
MAX_DESCRIPTION_CHARS = 300
MAX_BODY_CHARS = 100_000
STATUSES = ("active", "proposed")


class SkillError(ValueError):
    """Words for the person: what to change so the skill can be saved."""


def applies(skill, channel):
    """Whether a skill holds in this private channel. Without a list it holds in all; an empty list is nowhere."""
    return skill.get("channels") is None or channel in skill["channels"]


def check_name(name):
    if not isinstance(name, str) or not name.strip():
        raise SkillError("Give the skill a name.")
    name = name.strip()
    if len(name) > MAX_NAME_CHARS:
        raise SkillError(f"A name can have at most {MAX_NAME_CHARS} characters.")
    if not NAME.fullmatch(name) or name[0].isdigit():
        raise SkillError("Start the name with a letter and use lowercase letters, digits and single hyphens, like release-checklist.")
    return name


def check_words(description, body):
    if not isinstance(description, str) or not isinstance(body, str):
        raise SkillError("Write a description and the instructions.")
    description = " ".join(description.split())
    if not description:
        raise SkillError("Write one line that says what the skill is for.")
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise SkillError(f"The description can have at most {MAX_DESCRIPTION_CHARS} characters; this one has {len(description)}.")
    if not body.strip():
        raise SkillError("Write the instructions of the skill.")
    if len(body) > MAX_BODY_CHARS:
        raise SkillError(f"The instructions can have at most {MAX_BODY_CHARS:,} characters; these have {len(body):,}.")
    return description, body


def check_channels(channels):
    """None is all channels. A list keeps its order once, without repeats."""
    if channels is None:
        return None
    if not isinstance(channels, list) or any(not isinstance(c, str) or not c for c in channels) or len(channels) > 256:
        raise SkillError("Choose the channels again.")
    return list(dict.fromkeys(channels))


class SkillStore(Store):
    def __init__(self, path: str):
        super().__init__(path)
        self._skills: list[dict] = []
        self._load()

    def _load(self, *, recover=False):
        if recover:
            self._next_id = 1
            self._skills = []
        try:
            raw = json.loads(self._path.read_text("utf-8"))
            rows = raw.get("skills") if isinstance(raw, dict) else None
            self._check_rows(rows)
            for r in rows:
                if not isinstance(r.get("name"), str) or not isinstance(r.get("body"), str):
                    raise ValueError("Invalid skill")
                if r.get("channels") is not None and (not isinstance(r["channels"], list)
                                                       or any(not isinstance(c, str) for c in r["channels"])):
                    r["channels"] = []  # damaged: nowhere, never everywhere
                if r.get("status") not in STATUSES:
                    r["status"] = "proposed"  # never active by accident
            self._skills = rows
            if rows:
                self._next_id = max(r["id"] for r in rows) + 1
        except FileNotFoundError:
            return
        except (ValueError, KeyError, RecursionError, AttributeError):
            if recover:
                raise
            self._preserve_damage()
            self._skills = []

    def _save(self):
        self._write({"skills": self._skills})

    # --- Reads ---

    def list_all(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._skills]

    def for_channel(self, channel: str, *, active_only=False) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._skills
                    if applies(r, channel) and (not active_only or r["status"] == "active")]

    def get(self, skill_id: int) -> dict | None:
        with self._lock:
            return next((dict(r) for r in self._skills if r["id"] == skill_id), None)

    def by_uid(self, uid: str) -> dict | None:
        with self._lock:
            return next((dict(r) for r in self._skills if r["uid"] == uid), None)

    def named(self, name: str, channel: str | None = None) -> dict | None:
        """The active skill with this name, if it holds in `channel` (any channel when None)."""
        with self._lock:
            return next((dict(r) for r in self._skills if r["name"] == name and r["status"] == "active"
                         and (channel is None or applies(r, channel))), None)

    # --- Writes ---

    def _taken(self, name, but=None):
        return any(r["name"] == name and r["id"] != but for r in self._skills)

    def create(self, name, description, body, author, channels=None, *, status="active") -> dict:
        name = check_name(name)
        description, body = check_words(description, body)
        channels = check_channels(channels)
        if status not in STATUSES:
            raise SkillError("Unknown status.")
        with self._lock:
            if self._taken(name):
                raise SkillError(f"There is a skill named {name} already. Choose another name.")
            now = time.time()
            skill = {"id": self._next_id, "uid": str(uuid.uuid4()), "name": name, "description": description, "body": body,
                     "author": str(author)[:64] or "user", "status": status, "created": now, "updated": now}
            if channels is not None:
                skill["channels"] = channels
            self._skills.append(skill)
            self._next_id += 1
            self._save()
            result = dict(skill)
        self._fire("create", result)
        return result

    def update(self, skill_id, name, description, body, channels=None) -> dict | None:
        name = check_name(name)
        description, body = check_words(description, body)
        channels = check_channels(channels)
        with self._lock:
            skill = next((r for r in self._skills if r["id"] == skill_id), None)
            if skill is None:
                return None
            if self._taken(name, but=skill_id):
                raise SkillError(f"There is a skill named {name} already. Choose another name.")
            skill.update(name=name, description=description, body=body, updated=time.time())
            if channels is None:
                skill.pop("channels", None)
            else:
                skill["channels"] = channels
            self._save()
            result = dict(skill)
        self._fire("update", result)
        return result

    def accept(self, skill_id) -> dict | None:
        with self._lock:
            skill = next((r for r in self._skills if r["id"] == skill_id), None)
            if skill is None:
                return None
            skill.update(status="active", updated=time.time())
            self._save()
            result = dict(skill)
        self._fire("update", result)
        return result

    def delete(self, skill_id) -> dict | None:
        with self._lock:
            skill = next((r for r in self._skills if r["id"] == skill_id), None)
            if skill is None:
                return None
            self._skills.remove(skill)
            self._save()
        self._fire("delete", skill)
        return skill

    def rename_channel(self, old_name: str, new_name: str):
        with self._lock:
            moved = [r for r in self._skills if old_name in (r.get("channels") or ())]
            for r in moved:
                r["channels"] = list(dict.fromkeys(new_name if c == old_name else c for c in r["channels"]))
            if moved:
                self._save()
        for r in moved:
            self._fire("update", dict(r))

    def delete_channel(self, name: str):
        """The channel leaves every skill's list. A skill that held only there is kept, used nowhere, so that its
        words are not lost; a proposal made there goes with the channel, as its card did."""
        with self._lock:
            hit = [r for r in self._skills if name in (r.get("channels") or ())]
            for r in hit:
                r["channels"] = [c for c in r["channels"] if c != name]
            gone = [r for r in hit if r["status"] == "proposed" and not r["channels"]]
            for r in gone:
                self._skills.remove(r)
            if hit:
                self._save()
        for r in hit:
            self._fire("delete" if r in gone else "update", dict(r))
