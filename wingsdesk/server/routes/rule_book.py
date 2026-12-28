"""The Rules page: every rule once, with the channels it holds in. Only for the owner's window.

Private channels are a list in the rule itself. A team channel has its own rules, which its members approve, so there the
rule has a copy: `teams` keeps its number. What its members said about it is read from the channel, never stored here.
"""
import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool

from wingsdesk.server import once, state
from wingsdesk.server.rules import MAX_TEXT_CHARS
from wingsdesk.server.routes import shared
from wingsdesk.server.routes.channel_work import execute
from wingsdesk.server.routes.sharing import guard, owner_window
from wingsdesk.server.store import reserved_channel
from wingsdesk.sharing.work import Actor
from wingsdesk.team.service import Body

routes = APIRouter(prefix="/api/rules/book", dependencies=[Depends(guard), Depends(owner_window)])
_changing = asyncio.Lock()  # one change at a time: two clicks must not send the same rule to a team channel twice


class Words(Body):
    text: str = Field(max_length=MAX_TEXT_CHARS)
    reason: str = Field("", max_length=240)


class Places(Body):
    all: StrictBool = False
    channels: list[str] = Field([], max_length=256)


class New(Words, Places):
    client_id: str | None = Field(None, min_length=1, max_length=once.LONGEST)


def team_channels():
    hosted = list(state.sharing.rooms) if state.sharing else []
    return [*hosted, *(shared.guest.all if shared.guest else ())]


class Copies(dict):
    """{number: rule} of a team channel, and who we are there."""
    me = ""


async def team_rules(channel):
    """None when the channel can't be reached."""
    try:
        async with asyncio.timeout(6):
            found = await execute(channel)
    except (HTTPException, TimeoutError):
        return None
    rows = found.get("rules") if isinstance(found, dict) else None
    if not isinstance(rows, list):
        return None
    copies = Copies({r["id"]: r for r in rows if isinstance(r, dict) and type(r.get("id")) is int and isinstance(r.get("text"), str)
            and isinstance(r.get("status"), str)})
    copies.me = str(found.get("me", ""))
    return copies


def standing(copies, number):
    """What became of a rule in a team channel. -> (status, text, the number that waits for approval)"""
    row = copies.get(number)
    if not row:
        return "missing", None, None
    waits = next((r for r in copies.values() if r["status"] == "pending" and isinstance(r.get("change"), dict)
                  and isinstance(r["change"].get("before"), dict) and r["change"]["before"].get("id") == number), None)
    if waits and row["status"] == "active":
        return "changing", row["text"], waits["id"]
    return row["status"], row["text"], number if row["status"] in ("pending", "draft", "proposed") else None


def shown(rule, books):
    here = rule.get("channels")
    teams = []
    for channel, number in {**{c: None for c in here or () if c in books}, **rule.get("teams", {})}.items():
        if channel not in books:
            continue    # left or deleted
        copies = books[channel]
        status, text, waits = ("offline", None, None) if copies is None else standing(copies, number)
        teams.append(dict(channel=channel, rule=number, status=status, text=text, waits=waits, may_approve=copies is not None,
                          waiting_text=copies[waits]["text"] if waits else None))
    return dict({k: v for k, v in rule.items() if k not in ("channels", "teams")}, all=here is None,
                channels=[c for c in here or () if c not in books], teams=teams)


async def read_books(channels):
    channels = list(channels)
    return dict(zip(channels, await asyncio.gather(*map(team_rules, channels))))


async def one(rule, problems=()):
    books = await read_books(c for c in team_channels() if c in rule.get("teams", {}) or c in (rule.get("channels") or ()))
    return dict(shown(rule, books), problems=list(problems))


def existing(number):
    rule = state.rules.get(number)
    if not rule:
        raise HTTPException(404, "This rule no longer exists.")
    return rule


@routes.get("")
async def book():
    books = await read_books(team_channels())
    rules = state.rules.list_all()
    mine = {(c, n) for r in rules for c, n in r.get("teams", {}).items()}
    others = [dict(channel=c, id=r["id"], text=r["text"], status=r["status"], author=str(r.get("author", "")),
                   reason=str(r.get("reason", "")), change=r.get("change"), applied=bool(r.get("applied")),
                   creator_id=str(r.get("creator_id", "")), me=copies.me, may_approve=True)
              for c, copies in books.items() for r in (copies or {}).values()
              if (c, r["id"]) not in mine and not (isinstance(r.get("change"), dict) and (c, (r["change"].get("before") or {}).get("id")) in mine)]
    return dict(rules=[shown(r, books) for r in rules], team_rules=others, offline=[c for c, copies in books.items() if copies is None])


async def in_team(channel, data, problems):
    try:
        async with asyncio.timeout(8):
            return await execute(channel, "POST", "rules", data)
    except HTTPException as error:
        problems.append(dict(channel=channel, error=str(error.detail)))
    except TimeoutError:
        problems.append(dict(channel=channel, error="The channel host is unavailable."))


async def put(rule, places):
    """Private channels at once. A team channel gets a suggestion, or is asked to take its copy out."""
    known = team_channels()
    wanted = list(dict.fromkeys(places.channels))
    if any(c not in known and (reserved_channel(c) or c not in state.room_settings["channels"]) for c in wanted):
        raise HTTPException(404, "This channel was deleted. Open Rules again.")
    problems, teams = [], dict(rule.get("teams", {}))
    for channel in [c for c in teams if c in known and c not in wanted]:
        copies = await team_rules(channel)
        row = (copies or {}).get(teams[channel])
        if copies is None:
            problems.append(dict(channel=channel, error="The channel host is unavailable."))
        elif not row or row["status"] == "archived" or await in_team(channel, dict(action="deactivate", id=row["id"]), problems):
            del teams[channel]
    for channel in [c for c in wanted if c in known]:
        if channel in teams:
            copies = await team_rules(channel)
            if copies is None or standing(copies, teams[channel])[0] not in ("missing", "archived"):
                continue
        made = await in_team(channel, dict(action="propose", text=rule["text"], reason=rule.get("reason", ""),
            client_id=once.digest(rule["uid"], channel, rule["text"], rule.get("reason", ""))), problems)  # its answer can be lost too: the same rule is there once
        if isinstance(made, dict) and type(made.get("id")) is int:
            teams[channel] = made["id"]
    # Saved also when one channel could not be reached, so that nothing is sent there twice.
    private = None if places.all else [c for c in wanted if c not in known]
    return existing_or_gone(state.rules.place(rule["id"], private, teams)), problems


def to_shared(host, channel, room):
    """A private channel became a shared one: the rules its owner gave this channel go along, so its members can read them.
    An active rule is active there at once, any other waits for approval. Rules for all channels stay private."""
    work, owner = host.work(room), Actor("owner", host.owner)
    for rule in [dict(r) for r in state.rules.list_all() if channel in (r.get("channels") or ()) and r["status"] != "archived"]:
        teams = dict(rule.get("teams", {}))
        if channel not in teams:
            # An earlier try was interrupted before the number was kept: the copy is there already.
            copy = next((r for r in work.rules.list_all() if r["status"] != "archived" and r["text"] == rule["text"]), None) or \
                work.shared_rule(channel, owner, dict(action="add" if rule["status"] == "active" else "propose", text=rule["text"], reason=rule.get("reason", "")))
            teams[channel] = copy["id"]
        state.rules.place(rule["id"], [c for c in rule["channels"] if c != channel], teams)


def existing_or_gone(rule):
    if not rule:
        raise HTTPException(404, "This rule no longer exists.")
    return rule


def words(data):
    text = data.text.strip()
    if not text:
        raise HTTPException(422, "Write the rule first.")
    return text, data.reason.strip()


@routes.post("")
async def new(data: New):
    text, reason = words(data)
    async with _changing:
        known = team_channels()
        if any(c not in known and (reserved_channel(c) or c not in state.room_settings["channels"]) for c in data.channels):
            raise HTTPException(404, "This channel was deleted. Open Rules again.")
        rule = state.rules.propose(text, state.room_settings.get("username", "user"), reason, creator_id="owner", channels=[], status="draft",
                                   request=once.mark("owner", data.model_dump(exclude_none=True)))
        problems = []
        async with state.rules.finishing(rule) as done:
            if done is not None:
                rule, problems = await put(rule, data)
        return await one(once.plain(rule), problems)


@routes.post("/{number}/channels")
async def where(number: int, data: Places):
    async with _changing:
        rule, problems = await put(existing(number), data)
        return await one(rule, problems)


@routes.post("/{number}/text")
async def change(number: int, data: Words):
    text, reason = words(data)
    async with _changing:
        rule, problems = existing(number), []
        known = team_channels()
        changed = existing_or_gone(state.rules.edit(number, text, reason))
        for channel, copy in changed.get("teams", {}).items():
            if channel not in known or text == rule["text"]:
                continue
            copies = await team_rules(channel)
            status, _, waits = standing(copies, copy) if copies is not None else ("offline", None, None)
            if status == "offline":
                problems.append(dict(channel=channel, error="The channel host is unavailable."))
            elif status in ("pending", "draft", "proposed"):
                await in_team(channel, dict(action="edit", id=copy, text=text, reason=reason), problems)
            elif status in ("active", "changing"):
                if waits:  # only the newest words wait
                    await in_team(channel, dict(action="deactivate", id=waits), problems)
                await in_team(channel, dict(action="suggest_edit", id=copy, text=text), problems)
        return await one(changed, problems)


class Removal(Body):
    forever: StrictBool = False


@routes.post("/{number}/remove")
async def remove(number: int, data: Removal):
    """Out of every channel. Archived, it can be used again; its team channels are then asked again."""
    async with _changing:
        rule, problems, known = existing(number), [], team_channels()
        for channel, copy in rule.get("teams", {}).items():
            if channel not in known:
                continue
            copies = await team_rules(channel)
            if copies is None:
                problems.append(dict(channel=channel, error="The channel host is unavailable."))
                continue
            status, _, waits = standing(copies, copy)
            for row in {waits, copy} - {None} if status not in ("missing", "archived") else ():
                await in_team(channel, dict(action="deactivate", id=row), problems)
        if data.forever and not problems:
            return dict(existing_or_gone(state.rules.delete(number)), deleted=True, problems=[])
        # Not deleted while a team channel still has it: the link to that copy would be lost.
        return await one(state.rules.deactivate(number) or existing(number), problems)
