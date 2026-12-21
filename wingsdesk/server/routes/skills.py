"""The Skills page: list, read, make, change, accept and delete skills. Only for the owner's window, like the Rules page.

In this first version a skill belongs to private channels only: a team channel can't be chosen, and the list of a team
channel is empty.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, StrictBool

from wingsdesk.server import state
from wingsdesk.server.routes.sharing import guard, owner_window
from wingsdesk.server.skills import MAX_BODY_CHARS, MAX_DESCRIPTION_CHARS, MAX_NAME_CHARS, SkillError
from wingsdesk.server.store import reserved_channel
from wingsdesk.team.service import Body

routes = APIRouter(prefix="/api/skills", dependencies=[Depends(guard), Depends(owner_window)])


class Skill(Body):
    name: str = Field(max_length=MAX_NAME_CHARS + 16)
    description: str = Field(max_length=MAX_DESCRIPTION_CHARS + 200)
    body: str = Field(max_length=MAX_BODY_CHARS)
    all: StrictBool = True
    channels: list[str] = Field([], max_length=256)
    since: float | None = None  # `updated` when the editor opened: a change made elsewhere meanwhile is not overwritten


def team_channel(channel):
    from wingsdesk.server.routes import shared
    return bool(state.sharing and channel in state.sharing.rooms) or bool(shared.guest and channel in shared.guest.all)


def places(data: Skill):
    if data.all:
        return None
    wanted = list(dict.fromkeys(data.channels))
    for channel in wanted:
        if team_channel(channel):
            raise HTTPException(422, "Skills are for private channels in this version. Leave out the team channel.")
        if reserved_channel(channel) or channel not in state.room_settings.get("channels", []):
            raise HTTPException(404, "This channel was deleted. Open Skills again.")
    return wanted


def existing(number):
    skill = state.skills.get(number)
    if not skill:
        raise HTTPException(404, "This skill no longer exists.")
    return skill


def shown(skill):
    return dict({k: v for k, v in skill.items() if k != "channels"}, all=skill.get("channels") is None,
                channels=list(skill.get("channels") or ()))


@routes.get("")
async def listed(channel: str = ""):
    """Every skill, or those that hold in `channel`. The page draws them part by part, so all of them come at once."""
    if channel and team_channel(channel):
        return {"skills": [], "team": True}
    rows = state.skills.for_channel(channel) if channel else state.skills.list_all()
    return {"skills": [shown(s) for s in rows]}


@routes.get("/{number}")
async def one(number: int):
    return shown(existing(number))


@routes.post("")
async def new(data: Skill):
    try:
        skill = state.skills.create(data.name, data.description, data.body, state.room_settings.get("username", "user"), places(data))
    except SkillError as error:
        raise HTTPException(422, str(error)) from None
    return shown(skill)


@routes.put("/{number}")
async def change(number: int, data: Skill):
    before = existing(number)
    if data.since is not None and before["updated"] != data.since:
        raise HTTPException(409, "This skill was changed elsewhere while you edited it. Your words are still here: copy them, then open it again.")
    try:
        skill = state.skills.update(number, data.name, data.description, data.body, places(data))
    except SkillError as error:
        raise HTTPException(422, str(error)) from None
    if not skill:
        raise HTTPException(404, "This skill no longer exists.")
    return shown(skill)


@routes.post("/{number}/accept")
async def accept(number: int):
    existing(number)
    skill = state.skills.accept(number)
    if not skill:
        raise HTTPException(404, "This skill no longer exists.")
    return shown(skill)


@routes.delete("/{number}")
async def remove(number: int):
    skill = state.skills.delete(number)
    if not skill:
        raise HTTPException(404, "This skill no longer exists.")
    return {"deleted": True, "id": number}
