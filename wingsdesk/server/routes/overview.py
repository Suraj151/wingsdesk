"""Agent overview and changed files, for the local desktop only."""

import asyncio
import contextvars
import json
import logging
import math
import threading

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.requests import Request
from fastapi.responses import JSONResponse, Response
from pydantic import Field

from wingsdesk.server import state, workspaces
from wingsdesk.server.routes import job_copy, shared
from wingsdesk.server.routes.sharing import guard, owner_window
from wingsdesk.server.broadcast import _broadcast, _progress
from wingsdesk.server.security import _overview_local
from wingsdesk.server.store import reserved_channel
from wingsdesk.sharing.guest import SharedError
from wingsdesk.team.service import Body

async def _startup():
    """The groups of one own workspace in many channels, once (see workspaces.migrate). Never on a read."""
    if getattr(state, "config", None):
        await asyncio.to_thread(workspaces.migrate, state.config)


routes = APIRouter(on_startup=[_startup])


@routes.get("/api/changes")
async def folder_changes(request: Request, agent: str = "", path: str | None = None,
                         status: bool = False, scope: str = "all", workspace: str = "", channel: str = "", job: int = 0, offset: int = 0,
                         selected: str = "", history: bool = False):
    from wingsdesk.server import changes
    headers = {"Cache-Control": "no-store"}
    if not _overview_local(request):
        return JSONResponse({"error": "Local desktop required"}, status_code=403, headers=headers)
    try:
        if offset < 0:
            raise changes.ChangesError(400, "Invalid page")
        token = None
        if job:
            if agent or workspace:
                raise changes.ChangesError(400, "Specify a job only")
            workspace, token = f"job-{job}", "copy:" + job_copy.key(job)
        elif workspace:
            if agent or not channel:
                raise changes.ChangesError(400, "Specify a workspace and its channel only")
            rows = await workspaces.entries(channel)
            token = next((row["link_id"] for row in rows if row["id"] == workspace), None)
            if not token:
                raise changes.ChangesError(404, "Unknown workspace")
        cancel = threading.Event()
        task = asyncio.create_task(asyncio.to_thread(
            changes.collect, state.config, state.registry.get_all(), workspace or agent, path,
            status=status, scope=scope, link_token=token, offset=offset, selected=selected,
            history=history, cancel=cancel))
        try:
            while not task.done():
                done, _ = await asyncio.wait([task], timeout=.25)
                if not done and await request.is_disconnected():
                    cancel.set()
            result = await task
        finally:
            cancel.set()
    except changes.ChangesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status, headers=headers)
    return JSONResponse(result, headers=headers)


@routes.get("/api/overview")
async def agent_overview(request: Request):
    if not _overview_local(request):
        return Response(status_code=403)
    from wingsdesk.agents import overview
    result = await asyncio.to_thread(overview.collect, state.config, state.registry.get_all(), state.agents.get_status())
    if request.query_params.get("quit") == "1":
        from wingsdesk.server.quit_activity import room_reasons, store_reasons
        from wingsdesk.server.mcp_bridge import mentions
        reasons = await asyncio.to_thread(store_reasons, state)
        for name in mentions.waiting_agents():
            reasons[name] = "Unread request"
        result["hosting"] = bool(state.sharing and state.sharing.one("SELECT 1 FROM members LIMIT 1"))
        result["quit_reasons"] = room_reasons(state, shared.guest, reasons)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    _progress.overview(result["agents"])
    from wingsdesk.server.usage_pause import UsagePause
    pause = getattr(state.agents, "pause", None)
    if isinstance(pause, UsagePause):
        import time
        pause.polled = time.monotonic()
        pause.observe(result["agents"])
        state.agents.release_due()
        paused = pause.view()
        for row in result["agents"]:
            if row["name"] in paused:
                row["paused"] = paused[row["name"]]
    from wingsdesk.server import agent_profile

    def profiles(rows, paused):
        agent_profile.profiles.observe_overview(rows, paused=paused)
        for row in rows:
            row["profile"] = agent_profile.profiles.measures(row["name"])  # read-only, for the owner's Profile section
    paused = [n for n, r in (getattr(pause, "agents", None) or {}).items() if isinstance(r, dict) and r.get("since")]
    await asyncio.to_thread(profiles, result["agents"], paused)
    reports = request.headers.get("X-WingsDesk-Reports")
    if reports is None:
        # Older desktop clients expect the complete list.
        jobs = await asyncio.to_thread(state.jobs.list_all, status="done")
        result["ready_jobs"] = [[j["id"], j["ready"]] for j in jobs if j.get("ready")]
    elif reports != "skip":
        try:
            after = None if reports == "baseline" else float(reports)
            if after is not None and (not math.isfinite(after) or after < 0):
                raise ValueError
        except ValueError:
            return Response(status_code=400)
        result["report_summary"] = await asyncio.to_thread(state.jobs.ready_summary, after)
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@routes.get("/api/overview/worker")
async def overview_worker(request: Request, agent: str = "", worker: str = ""):
    """The task and last report of one background worker, read when its row is opened."""
    if not _overview_local(request):
        return Response(status_code=403)
    from wingsdesk.agents import overview
    found = await asyncio.to_thread(overview.worker, state.config, state.registry.get_all(),
                                    state.agents.get_status(), agent, worker)
    return JSONResponse(found or {"error": "Not found"}, status_code=200 if found else 404,
                        headers={"Cache-Control": "no-store"})


@routes.post("/api/overview/preset")
async def overview_preset(request: Request):
    if not _overview_local(request):
        return Response(status_code=403)
    from wingsdesk.agents.launch_settings import propose
    result = await asyncio.to_thread(propose, state.config, state.registry.get_all(), await request.json())
    return JSONResponse({"result": result}, status_code=200 if result == "saved" else 409)


async def _review_response(request, key=None, path=None, channel=None, full=False, before=""):
    from wingsdesk.server import changes, reviews
    headers = {"Cache-Control": "no-store"}
    if not _overview_local(request):
        return Response(status_code=403, headers=headers)
    try:
        if key is None:
            result = await asyncio.to_thread(reviews.card_page, state.config, channel, before)
        else:
            result = await asyncio.to_thread(reviews.get, state.config, state.registry.get_all(), key, path, full=full)
    except changes.ChangesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status, headers=headers)
    except (OSError, RuntimeError, reviews.sqlite3.Error):
        return JSONResponse({"error": "Review unavailable"}, status_code=503, headers=headers)
    return JSONResponse(result, headers=headers)


@routes.get("/api/reviews")
async def review_cards(request: Request, channel: str = "general", before: str = ""):
    return await _review_response(request, channel=channel, before=before)


@routes.get("/api/reviews/{key}")
async def review_detail(request: Request, key: str):
    return await _review_response(request, key)


@routes.post("/api/reviews/{key}/file")
async def review_save(request: Request, key: str):
    """The owner's small edit in an explained file."""
    from wingsdesk.server import changes, explain, reviews
    if not _overview_local(request):
        return Response(status_code=403)
    try:
        body = await request.json()
        result = await asyncio.to_thread(explain.save, state.config, key, body.get("path"), body.get("version"), body.get("text"))
    except changes.ChangesError as exc:
        return JSONResponse({"error": str(exc)}, status_code=exc.status)
    except (ValueError, AttributeError):
        return JSONResponse({"error": "Invalid request"}, status_code=422)
    except (OSError, RuntimeError, reviews.sqlite3.Error):
        return JSONResponse({"error": "The file could not be saved. Nothing was changed."}, status_code=503)
    if result["added"] or result["removed"]:
        # Everybody in a shared channel reads the grey line: the file's name stays here.
        shared = state.sharing and result["channel"] in state.sharing.rooms
        if not shared and result["channel"] in state.room_settings.get("channels", []):
            who = state.room_settings.get("username", "user")
            state.store.add("system", f"{who} edited {body['path']} in {result['workspace']}: {result['added']} lines added, {result['removed']} removed.",
                            msg_type="system", channel=result["channel"])
    return JSONResponse(result)


@routes.get("/api/reviews/{key}/file")
async def review_file(request: Request, key: str, path: str, full: bool = False):
    return await _review_response(request, key, path, full=full)


@routes.get("/api/tags", dependencies=[Depends(guard)])
async def tags(channel: str, q: str = "", workspace: str = "", owner: str = ""):
    """Commits, reviews and session results for the # list, or one folder of a workspace for #workspace/…"""
    from wingsdesk.server import refs
    if workspace and (reserved_channel(channel) or state.sharing and channel in state.sharing.rooms):
        return {"tags": await refs.shared_paths(channel, q[:300], workspace[:128], owner[:128])}
    if workspace:
        rows, exact = await asyncio.to_thread(refs.paths, channel, q[:300], workspace[:128])
        return {"tags": rows, "exact": exact}
    if state.sharing and channel in state.sharing.rooms:  # the host's database belongs to this thread
        return {"tags": refs.search(channel, q[:80])}
    return {"tags": await asyncio.to_thread(refs.search, channel, q[:80]) if q else []}


@routes.get("/api/workspaces", dependencies=[Depends(guard)])
async def workspace_list(channel: str):
    return {"workspaces": await workspaces.entries(channel)}


@routes.get("/api/workspaces/elsewhere", dependencies=[Depends(guard)])
async def workspace_elsewhere(channel: str, include_linked: bool = False):
    """Those of every other channel of this person, for "All workspaces". A channel whose host is away is left out."""
    async def of(name):
        try:
            return [dict(row, channel=name) for row in await asyncio.wait_for(workspaces.entries(name), 3)]
        except (HTTPException, SharedError, TimeoutError):
            return []
    # One look for all private channels without a workspace: opening the database for each of them held up every other request.
    rooms, used = state.sharing.rooms if state.sharing else {}, workspaces.used(state.config)
    names = [*(c for c in state.room_settings["channels"] if c in rooms or c in used or reserved_channel(c)),
             *(c["key"] for c in (shared.guest.channels() if shared.guest else []))]
    # All private channels with one connection and one read (see workspaces.local_many); team channels ask their host.
    local = set(state.room_settings["channels"])
    # The panel already filters against its current list in distinct().
    ordered = [name for name in names if name != channel]
    if not include_linked:
        ordered.insert(0, channel)
    private = [n for n in dict.fromkeys(ordered) if n in local and n not in rooms and not reserved_channel(n)]
    mine = await asyncio.to_thread(workspaces.local_all, state.config, private) if private else {}
    # Local rows are already loaded. Only schedule requests that need a host,
    # then consume their answers in the same order as the channel list.
    remote = iter(await asyncio.gather(*(of(name) for name in ordered if name not in mine)))
    others = ([dict(row, channel=name) for row in mine[name]] if name in mine else next(remote)
                     for name in ordered)
    # One workspace in many channels is listed once, and not at all when this channel has it already (like Slack).
    here = [] if include_linked else next(others)
    seen, result = {row["own_id"] for row in here if row.get("own_id")}, []
    for row in (row for rows in others for row in rows):
        if row.get("own_id"):
            if row["own_id"] in seen:
                continue
            seen.add(row["own_id"])
        result.append(row)
    return {"workspaces": result}


async def _listed(channel):
    """Every window of this person shows the list of workspaces, also the ones that did not make the change."""
    await _listed_all([channel])


BATCH = 8  # more channels than this get one message: a workspace can be in thousands
COALESCE = .25  # seconds: a burst of changes (tagging many channels, a script) reaches each window as one message
_listing = {"pending": {}, "until": 0.0, "task": None}


async def _send_listed(channels):
    channels = _alive(channels)  # never to a channel that is gone, also one that went while it waited
    if len(channels) <= BATCH:
        for channel in channels:
            await _broadcast(json.dumps({"type": "workspaces", "channel": channel}))
    else:
        await _broadcast(json.dumps({"type": "workspaces", "channel": channels[0], "channels": channels}))


async def _listed_all(channels):
    """{"type": "workspaces", "channel": c} each; for many channels one message that names them all in `channels`.
    A throttle with leading and trailing edge: when nothing went out for COALESCE seconds the news goes out at once;
    changes within the window are merged into one message at its end. The request never waits for that. Only list news
    is merged: access that ended is sent at once (_access_removed)."""
    channels = list(dict.fromkeys(_alive(c for c in channels if c)))  # never to a channel that is gone
    if not channels:
        return
    loop = asyncio.get_running_loop()
    if _listing.get("loop") is not loop:  # the app was started again (a test, a restart): nothing waits from before
        _listing.update(loop=loop, pending={}, until=0.0, task=None)
    pending = _listing["pending"]
    if loop.time() >= _listing["until"] and not pending:
        _listing["until"] = loop.time() + COALESCE
        await _send_listed(channels)
        return
    pending.update(dict.fromkeys(channels))
    if _listing["task"] is None or _listing["task"].done():
        _listing["task"] = asyncio.create_task(_trailing())


async def _trailing():
    loop, pending = asyncio.get_running_loop(), _listing["pending"]
    try:
        await asyncio.sleep(max(0.0, _listing["until"] - loop.time()))
        channels = list(pending)
        pending.clear()
        _listing["until"] = loop.time() + COALESCE
        await _send_listed(channels)
    finally:
        pending.clear()


async def _access_removed(pairs):
    """{"type": "workspace-access-removed", "channel", "workspace"} each; for many one message with `removed`."""
    if len(pairs) <= BATCH:
        for channel, key in pairs:
            await _broadcast(json.dumps({"type": "workspace-access-removed", "channel": channel, "workspace": key}))
    else:
        await _broadcast(json.dumps({"type": "workspace-access-removed", "channel": pairs[0][0], "workspace": pairs[0][1],
                                     "removed": [dict(channel=c, workspace=k) for c, k in pairs]}))


def _group_channels(row):
    """The channels where a change to this workspace shows: active ones only (an untagged channel does not see it)."""
    return [c["channel"] for c in row.get("channels", []) if not c.get("off")] if row else []


@routes.post("/api/workspaces", dependencies=[Depends(guard)])
async def workspace_add(channel: str, body: dict):
    made = await workspaces.create(channel, body.get("name"), body.get("folder"))
    await _listed(channel)
    return made


@routes.put("/api/workspaces/{key}/link", dependencies=[Depends(guard)])
async def workspace_link(channel: str, key: str, body: dict):
    row = await workspaces.relink(channel, key, body.get("folder"))
    await _listed_all([channel, *_group_channels(row)])
    return row


@routes.post("/api/workspaces/{key}/track", dependencies=[Depends(guard)])
async def workspace_track(channel: str, key: str):
    from wingsdesk.server.changes import ChangesError
    for row in await workspaces.entries(channel):
        if row["id"] == key:
            try:
                await asyncio.to_thread(workspaces.track, state.config, row["link_id"])
            except ChangesError as exc:
                raise HTTPException(exc.status, str(exc)) from None
            # Git is on in the folder: every window, and every channel with a link to the same folder, shows it.
            shared = await asyncio.to_thread(workspaces.folder_channels, state.config, row["link_id"])
            await _listed_all([channel, *_group_channels(row), *shared])
            return {"git": True}
    raise HTTPException(404, "Unknown workspace")


@routes.delete("/api/workspaces/{key}/link", dependencies=[Depends(guard)])
async def workspace_unlink(channel: str, key: str):
    for row in await workspaces.entries(channel):
        if row["id"] == key:
            await asyncio.to_thread(workspaces.link, workspaces.directory(state.config), row["link_id"], None)
            await _listed_all([channel, *_group_channels(row)])
            return {"linked": False}
    raise HTTPException(404, "Unknown workspace")


@routes.delete("/api/workspaces/{key}", dependencies=[Depends(guard)])
async def workspace_remove(channel: str, key: str):
    row = next((r for r in await workspaces.entries(channel) if r["id"] == key), None)
    await workspaces.edit(channel, key)
    await _listed_all([channel, *_group_channels(row)])  # the chips of its other channels change
    return {"ok": True}


@routes.patch("/api/workspaces/{key}", dependencies=[Depends(guard)])
async def workspace_rename(channel: str, key: str, request: Request):
    body = await request.json()
    new = body.get("name") if isinstance(body, dict) else None
    if not isinstance(new, str):
        raise HTTPException(422, "Write a name.")
    row = next((r for r in await workspaces.entries(channel) if r["id"] == key), None)
    await workspaces.edit(channel, key, new)
    await _listed_all([channel, *_group_channels(row)])  # its chips and name in its other channels change too
    return {"ok": True}


# --- one own workspace in many channels: the owner's window only, like the Rules page ---------------------------------
_own = [Depends(guard), Depends(owner_window)]
_tagging = asyncio.Lock()  # one change at a time: of two saves with the same `previous`, the second gets 409
MOST = 4096  # channels of one workspace


class OwnChannels(Body):
    channels: list[str] = Field(max_length=MOST)
    previous: list[str] | None = Field(None, max_length=MOST)


class OwnFolder(Body):
    folder: str = Field(max_length=128)


_places = contextvars.ContextVar("places", default=None)  # workspaces.places() while many channels are checked


def _alive(channels):
    """The channels that still exist, checked against one set of all channels (not the list, once per channel)."""
    mark = _places.set(workspaces.places())
    try:
        return [c for c in channels if _known(c)]
    finally:
        _places.reset(mark)


def _known(channel):
    """'private', 'hosted' or 'joined'; None for a channel that is not there (any more)."""
    if state.sharing and channel in state.sharing.rooms:
        return "hosted"
    if workspaces.joined_alive(channel):  # not one whose host deleted it (see workspaces.channel_alive)
        return "joined"
    private = (_places.get() or workspaces.places())[0]
    if channel in private and not reserved_channel(channel):
        return "private"
    return None


def _active(row):
    return [c["channel"] for c in row["channels"] if not c["off"]]


def _group(own_id):
    row = workspaces.own_row(workspaces.directory(state.config), own_id)
    if not row or not row["channels"]:
        raise HTTPException(404, "This workspace no longer exists. Open Workspaces again.")
    return row


@routes.get("/api/workspaces/own", dependencies=_own)
async def own_list():
    return {"workspaces": await asyncio.to_thread(workspaces.own_rows, workspaces.directory(state.config))}


@routes.get("/api/workspaces/own/{own_id}", dependencies=_own)
async def own_one(own_id: str):
    """One workspace with all of its channels; a card lists the first ones only."""
    return {"workspace": await asyncio.to_thread(_group, own_id)}


@routes.put("/api/workspaces/own/{own_id}/channels", dependencies=_own)
async def own_channels(own_id: str, body: OwnChannels):
    """The channels one own workspace is active in, as the Rules page does for a rule. `channels` and `previous` are
    ACTIVE channels; a channel it was taken out of stays in the answer with off: true. Private channels change in one
    transaction; a channel that could not be changed is listed in `problems`, the others are saved."""
    wanted = body.channels
    if len(set(wanted)) != len(wanted) or body.previous is not None and len(set(body.previous)) != len(body.previous):
        raise HTTPException(422, "Each channel once.")
    # Read before the lock (the folder's Git check reads the disk); inside it only a cheap check that nothing changed.
    row = await asyncio.to_thread(_group, own_id)
    async with _tagging:
        current = await asyncio.to_thread(workspaces.active_channels, own_id)
        if current is None:
            raise HTTPException(404, "This workspace no longer exists. Open Workspaces again.")
        if set(current) != set(_active(row)):  # changed between the two reads: read it again
            row = await asyncio.to_thread(_group, own_id)
            current = _active(row)
        if body.previous is not None and set(body.previous) != set(current):
            return JSONResponse({"detail": "This workspace was changed meanwhile. Check its channels and try again.",
                                 "channels": current, "workspace": row}, status_code=409)
        if not wanted:
            raise HTTPException(409, "This is its last channel. Use Remove instead.")
        now, keep, kind_of = set(current), set(wanted), {c["channel"]: c["kind"] for c in row["channels"]}
        add = [c for c in wanted if c not in now]
        drop = [c for c in current if c not in keep]
        mark = _places.set(workspaces.places())
        try:
            kinds = {c: _known(c) for c in add}  # only what is new: the others were checked when they were added
        finally:
            _places.reset(mark)
        if missing := [c for c, kind in kinds.items() if not kind]:
            raise HTTPException(404, f"Channel #{missing[0]} no longer exists. Open Workspaces again.")
        problems, changed, removed = [], [], []
        teams_added = []
        for channel in (c for c in add if kinds[c] != "private"):
            try:
                await workspaces.tag_team(own_id, channel)
                teams_added.append(channel)
            except HTTPException as error:
                problems.append(dict(channel=channel, error=str(error.detail)))
            except Exception:  # one team channel must not undo the others
                logging.getLogger(__name__).exception("tag_team failed")
                problems.append(dict(channel=channel, error="This channel could not be changed. Try again."))
        private_drop = [c for c in drop if kind_of.get(c) == "private"]
        added, gone, trouble = await asyncio.to_thread(workspaces.change_private, own_id,
                                                       [c for c in add if kinds[c] == "private"], private_drop, teams_added)
        changed += teams_added + added + [c for c, _k, _t in gone]
        removed += gone
        problems += trouble
        standing = (now | set(changed)) - {c for c, _k, _t in gone}
        keys = {c["channel"]: c["id"] for c in row["channels"]}
        for channel in (c for c in drop if kind_of.get(c) != "private"):
            if len(standing) <= 1:
                problems.append(dict(channel=channel, error="This is its last channel. Use Remove instead."))
                continue
            try:
                token = await asyncio.to_thread(workspaces.token_in, own_id, channel)
                said = await workspaces.untag_team(own_id, channel)
                said = said if isinstance(said, dict) else {}
                if said.get("problem"):  # not taken out
                    problems.append(dict(channel=channel, error=str(said["problem"])))
                    continue
                if said.get("warning"):  # taken out; the host is told later
                    problems.append(dict(channel=channel, error=str(said["warning"])))
                standing.discard(channel)
                changed.append(channel)
                removed.append((channel, keys.get(channel), token))
            except HTTPException as error:
                problems.append(dict(channel=channel, error=str(error.detail)))
            except Exception:
                logging.getLogger(__name__).exception("untag_team failed")
                problems.append(dict(channel=channel, error="This channel could not be changed. Try again."))
        for channel, _key, token in removed:
            if token:
                workspaces.on_access_removed(channel, token)  # live views and terminals close before this answer
        await _access_removed([(c, k) for c, k, _t in removed])
    await _listed_all([*changed, *(current if changed else [])])  # the chips change in every channel it is in
    row = await asyncio.to_thread(_group, own_id) if changed else row
    if problems and not changed:
        return JSONResponse({"detail": problems[0]["error"], "problems": problems, "workspace": row}, status_code=409)
    return JSONResponse({"workspace": row, "problems": problems})  # plain data: no encoder walk over 2000 channels


@routes.put("/api/workspaces/own/{own_id}/link", dependencies=_own)
async def own_link(own_id: str, body: OwnFolder):
    """Another folder for all channels of the workspace at once. The rights given in each channel end, as for any move."""
    async with _tagging:
        await workspaces.relink_own(own_id, body.folder, answer=False)
    row = await asyncio.to_thread(_group, own_id)  # its Git check reads the disk: after the lock
    await _listed_all(_group_channels(row))
    return JSONResponse({"workspace": row})


@routes.get("/api/reviews/{key}/export", dependencies=[Depends(guard)])
async def export_review(key: str, path: list[str] = Query(default=[])):
    from wingsdesk.server import review_share, changes
    try:
        raw = await asyncio.to_thread(review_share.export, state.config, state.registry.get_all(), key, path)
    except changes.ChangesError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    return Response(raw, media_type="application/json", headers={"Cache-Control": "no-store"})
