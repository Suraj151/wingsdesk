"""People on the same network, for the owner's own page. The work is in sharing/nearby.py."""
import asyncio
import json
import logging
import os

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from wingsdesk.server import state
from wingsdesk.server.broadcast import _broadcast
from wingsdesk.server.routes import shared
from wingsdesk.server.routes.sharing import current, guard, owner_window
from wingsdesk.sharing.guest import SharedError
from wingsdesk.sharing.host import InviteOptions
from wingsdesk.sharing.nearby import VALID, Nearby

near: Nearby | None = None
closing = False


def _changed():
    # No names here: the page asks again, and only the owner's window gets an answer.
    asyncio.create_task(_broadcast(json.dumps({"type": "nearby"})))


async def _invite(channel, agents):
    if channel == "general" or channel not in state.room_settings["channels"]:
        raise SharedError(409, "Create another channel to share.")
    try:
        options = InviteOptions(agents=agents, uses=1, expires_in=VALID)
    except ValueError:
        raise SharedError(422, "Invalid request") from None
    try:
        return await current(create=True).lan.invite(channel, options)
    except HTTPException as exc:
        raise SharedError(exc.status_code, str(exc.detail)) from exc


def _uses(code):
    row = state.sharing.one("SELECT uses FROM invites WHERE public_id=?", code) if state.sharing else None
    return row[0] if row else None


def _members(channel):
    return state.sharing.member_names(channel) if state.sharing else {}


def _joined(code):
    return state.sharing.joined(code) if state.sharing else None


def _cancel(channel, code):
    if closing:     # never open the channels again for this
        raise SharedError(503, "WingsDesk is closing.")
    current(create=True).cancel(channel, code)


async def _join(code, name, agents):
    return await (await shared._guest()).join(code, name, agents)


async def _name(code, name):
    return await (await shared._guest()).name(code, name)


def _near():
    global near
    if near is None:
        near = Nearby(shared._data() / "nearby", lambda: state.room_settings.get("username"), _invite, _uses,
                      _cancel, _join, _name, _changed, members=_members, joined=_joined,
                      visible=os.environ.get("WINGSDESK_NEARBY") != "off")    # the value until somebody uses the switch
    return near


async def startup():
    global closing
    closing = False
    if state.store is None:
        return
    try:
        await _near().start()
    except Exception:  # everything else still works
        logging.getLogger(__name__).exception("Being found on the network is off")


async def shutdown():
    global near, closing
    closing = state.sharing is None     # whether the channels were closed first depends on the order of the routers
    last, near = near, None
    if last:
        await last.close()
    closing = True


routes = APIRouter(prefix="/api/nearby", dependencies=[Depends(guard), Depends(owner_window)], on_startup=[startup], on_shutdown=[shutdown])


async def _answer(request, work, *fields):
    headers = {"Cache-Control": "no-store"}
    try:
        body = {}
        if request.method == "POST":
            try:
                raw = await request.body()
                body = json.loads(raw) if raw else {}
            except (ValueError, RecursionError):
                body = None
            if not isinstance(body, dict):
                raise SharedError(400, "Invalid request")
        result = work(_near(), *(body.get(f) for f in fields))
        return JSONResponse(await result if asyncio.iscoroutine(result) else result, headers=headers)
    except SharedError as exc:
        return JSONResponse({"error": str(exc), **exc.more}, status_code=exc.status, headers=headers)
    except OSError:
        logging.getLogger(__name__).exception("Nearby people")
        return JSONResponse({"error": "This could not be saved. Check the free disk space."}, status_code=503, headers=headers)


@routes.get("")
async def overview(request: Request):
    return await _answer(request, lambda n: n.state())


@routes.get("/people")
async def people(request: Request, channel: str = ""):
    return await _answer(request, lambda n: n.people(channel))


@routes.post("/settings")
async def settings(request: Request):
    return await _answer(request, lambda n, *a: n.settings(*a), "visible", "device")


@routes.post("/invite")
async def invite(request: Request):
    return await _answer(request, lambda n, *a: n.invite(*a), "person", "channel", "agents")


@routes.post("/outgoing/{key}/cancel")
async def cancel(request: Request, key: str):
    return await _answer(request, lambda n: n.cancel(key))


@routes.post("/incoming/{key}/join")
async def join(request: Request, key: str):
    return await _answer(request, lambda n, *a: n.join(key, *a), "name", "agents")


@routes.post("/incoming/{key}/name")
async def name(request: Request, key: str):
    return await _answer(request, lambda n, *a: n.name(key, *a), "name")


@routes.post("/incoming/{key}/decline")
async def decline(request: Request, key: str):
    return await _answer(request, lambda n: n.decline(key))


@routes.post("/incoming/{key}/block")
async def block(request: Request, key: str):
    return await _answer(request, lambda n: n.decline(key, True))


@routes.post("/forget")
async def forget(request: Request):
    return await _answer(request, lambda n, i: n.drop("known", i), "id")


@routes.post("/unblock")
async def unblock(request: Request):
    return await _answer(request, lambda n, i: n.drop("blocked", i), "id")
