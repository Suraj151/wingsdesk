"""On-demand local search. No persistent index or background polling."""
import asyncio
import heapq
import json
import math
import re
import threading

from fastapi import Query, Request
from fastapi.responses import JSONResponse


_CODE = re.compile(r"```|~~~|`[^`\n]+`")
_LIMIT = 50


def _entries(store, jobs, scope):
    if scope != "jobs":
        for m in reversed(store.get_since(-1)):
            if not m.get("deleted"):
                yield m, m.get("channel", "general"), None
    if scope != "chat":
        for job in jobs.list_all():
            channel = job.get("channel", "general")
            yield dict(id=None, sender=job.get("created_by", ""), timestamp=job["created_at"],
                       text=job["title"] + "\n" + job.get("body", "")), channel, job
            for m in list(job.get("messages", [])):
                if not m.get("deleted"):
                    yield m, channel, job


def _key(hit):
    # IDs are unique within a job. Chat sorts first when timestamps tie.
    return (hit["timestamp"], -(hit["job_id"] or 0), hit["id"] if hit["id"] is not None else -1)


def _matches(store, jobs, scope, q, agent, channel, start, end, file, code, before=None):
    term = q.strip().casefold()
    sender = agent.strip().lstrip("@").casefold()
    room = channel.strip().lstrip("#").casefold()
    # Most chat history is chronological. After finding a page plus one,
    # skip older rows before scanning text. Imported history can arrive out
    # of order, so still check every timestamp, including job messages.
    newest = []
    for m, where, job in _entries(store, jobs, scope):
        if room and where.casefold() != room:
            continue
        if sender and sender != m["sender"].casefold():
            continue
        ts = m.get("timestamp", 0)
        if start is not None and ts < start or end is not None and ts >= end:
            continue
        key = (ts, -job["id"] if job else 0, m["id"] if m["id"] is not None else -1)
        if before is not None and key >= before:
            continue
        if len(newest) > _LIMIT and key <= newest[0]:
            continue
        attachments = m.get("attachments") or []
        if file and not attachments:
            continue
        text = m.get("text", "")
        if code and not _CODE.search(text):
            continue
        names = [a.get("name", "") for a in attachments if isinstance(a, dict)]
        if names:
            text += " · " + ", ".join(names)
        pos = text.casefold().find(term) if term else 0
        if pos < 0:
            continue
        if len(newest) <= _LIMIT:
            heapq.heappush(newest, key)
        else:
            heapq.heapreplace(newest, key)
        left = max(0, pos - 70)
        excerpt = ("…" if left else "") + text[left:left + 320].strip()
        if left + 320 < len(text):
            excerpt += "…"
        yield dict(id=m["id"], channel=where, sender=m["sender"], timestamp=ts,
                   job_id=job["id"] if job else None, title=job["title"] if job else "",
                   excerpt=excerpt)


def install(app, local, store_fn, jobs_fn):
    slot = threading.BoundedSemaphore(1)
    headers = {"Cache-Control": "no-store"}

    def run(*args):
        if not slot.acquire(blocking=False):
            return JSONResponse({"error": "Search busy. Try again."}, status_code=503, headers=headers)
        try:
            hits = heapq.nlargest(_LIMIT + 1, _matches(store_fn(), jobs_fn(), *args),
                                  key=_key)
            page = {"results": hits[:_LIMIT], "more": len(hits) > _LIMIT}
            if page["more"]:
                page["next"] = json.dumps(_key(hits[_LIMIT - 1]))
            return JSONResponse(page, headers=headers)
        finally:
            slot.release()

    @app.get("/api/search")
    async def search(request: Request, q: str = Query("", max_length=200),
                     agent: str = Query("", max_length=100), channel: str = Query("", max_length=100),
                     scope: str = Query("all", pattern="^(all|jobs|chat)$"),
                     start: int | None = None, end: int | None = None,
                     file: bool = False, code: bool = False, before: str = Query("", max_length=128)):
        if not local(request):
            return JSONResponse({"error": "Local desktop required"}, status_code=403, headers=headers)
        if start is not None and end is not None and end <= start:
            return JSONResponse({"error": "Check the date range."}, status_code=400, headers=headers)
        cursor = None
        if before:
            try:
                data = json.loads(before)
                if (not isinstance(data, list) or len(data) != 3 or type(data[0]) not in (int, float)
                        or not math.isfinite(data[0]) or any(type(n) is not int for n in data[1:])):
                    raise ValueError
                cursor = tuple(data)
            except ValueError:
                return JSONResponse({"error": "Invalid search position."}, status_code=400, headers=headers)
        return await asyncio.to_thread(run, scope, q, agent, channel, start, end, file, code, cursor)
