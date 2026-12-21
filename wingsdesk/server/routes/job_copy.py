"""A job's own copy of a project. Only for this computer's own page, and only for jobs of private channels."""

import asyncio
import json
import sqlite3

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse

from wingsdesk.server import job_copies, state, workspaces
from wingsdesk.server.broadcast import _broadcast
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.routes.sharing import guard, owner_window
from wingsdesk.server.store import reserved_channel

routes = APIRouter(prefix="/api/jobs/{job_id}/copy", dependencies=[Depends(guard), Depends(owner_window)])


def _job(job_id):
    job = state.jobs.get(job_id)
    if not job:
        raise HTTPException(404, "This job no longer exists.")
    channel = job.get("channel", "general")
    if reserved_channel(channel) or state.sharing and channel in state.sharing.rooms:
        raise HTTPException(403, "Separate copies are only for private channels.")
    return job


def key(job_id):
    return job_copies.key(_job(job_id))


async def _run(act, *args):
    try:
        return await asyncio.to_thread(act, state.config, *args)
    except ChangesError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except (OSError, RuntimeError, ValueError, sqlite3.Error):
        job_copies.log.exception("A job's copy")
        raise HTTPException(503, "That did not work. Try again.") from None


async def _changed(job_id):
    await _broadcast(json.dumps({"type": "job_copy", "job_id": job_id}))


def _choices(config, channel):
    """The channel's projects, and what is missing for those that can't be copied yet."""
    result = []
    for row in workspaces.local(config, channel):
        missing = "choose its folder first" if not row["linked"] else "start change tracking first" if not row["git"] else ""
        if not missing:
            try:
                missing = "" if workspaces.has_commit(workspaces.root(config, row["link_id"])) else "make a first commit first"
            except ChangesError:
                missing = "its folder is gone"
        result.append(dict(id=row["id"], name=row["name"], missing=missing))
    return result


@routes.get("")
async def show(job_id: int, removing: bool = False):
    job = _job(job_id)

    def look(config):
        row = job_copies.find(config, job)
        if not row:
            return dict(copy=None)
        return dict(copy=job_copies.status(config, row, removing=removing))
    return await _run(look)


@routes.get("/choices")
async def choices(job_id: int):
    return dict(workspaces=await _run(_choices, _job(job_id).get("channel", "general")))


async def _chosen(job, workspace):
    """Only a workspace of the job's own channel."""
    rows = await _run(workspaces.local, job.get("channel", "general"))
    chosen = next((r for r in rows if r["id"] == workspace), None)
    if not chosen:
        raise HTTPException(404, "This workspace is no longer in the channel.")
    return chosen


@routes.get("/size")
async def size(job_id: int, workspace: str):
    """How much space a copy of this project needs, or why there can't be one. Asked for the chosen project only."""
    chosen = await _chosen(_job(job_id), workspace)
    return dict(size=job_copies._mb((await _run(job_copies.examine, chosen))[3]))


@routes.post("")
async def make(job_id: int, workspace: str = Body(embed=True, max_length=64)):
    job = _job(job_id)
    if job["status"] == "archived":
        raise HTTPException(409, "This job is closed. Open it again first.")
    chosen = await _chosen(job, workspace)
    row = await _run(job_copies.create, job, chosen)
    if not state.jobs.get(job_id):  # deleted while the copy was made
        await _run(job_copies.remove, job, 0)
        raise HTTPException(404, "This job no longer exists.")
    await _changed(job_id)
    return dict(copy=await _run(job_copies.status, row))


@routes.get("/bring")
async def preview(job_id: int):
    return await _run(job_copies.preview, _job(job_id))


@routes.post("/bring")
async def bring(job_id: int, seen: str = Body(embed=True, max_length=64)):
    job = _job(job_id)

    def act(config):
        try:
            return job_copies.bring(config, job, seen)
        except job_copies.Clash as exc:
            return JSONResponse(dict(error=str(exc), clashes=exc.files), status_code=409)
    result = await _run(act)
    await _changed(job_id)
    return result


@routes.delete("")
async def remove(job_id: int, changes: int | None = None, seen: str = ""):
    job = _job(job_id)
    if len(seen) != 64:
        raise HTTPException(409, "Open the job and review the copy again before removing it.")
    result = await _run(job_copies.remove, job, changes, seen)
    await _changed(job_id)
    return result


async def before_delete(job_id):
    """A job never takes unfinished work with it. Returns why it can't be deleted yet."""
    job = state.jobs.get(job_id)

    def act(config):
        row = job_copies.find(config, job) if job else None
        if not row:
            return ""
        now = job_copies.status(config, row)
        if now["changes"] != 0 or now["commits"]:
            return f"“{job['title']}” still has its separate copy, with work in it. Open the job and remove the copy first."
        job_copies.remove(config, job, 0)
        return ""
    try:
        return await asyncio.to_thread(act, state.config)
    except (ChangesError, OSError, RuntimeError, ValueError, sqlite3.Error):
        return "The separate copy of this job could not be removed. The job was not deleted."
