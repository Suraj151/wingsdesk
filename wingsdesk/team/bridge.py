"""Desktop-only team client. Team traffic never enters the local message router."""
import asyncio
import hmac
import json
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from wingsdesk.team.agents import TeamAgents

LOCAL = "http://127.0.0.1:8310"


def _origin(value):
    try:
        url = urlsplit(value)
        if (not url.hostname or url.username is not None or url.password is not None
                or url.path not in ("", "/") or url.query or url.fragment
                or any(c.isspace() or c == chr(92) for c in value)
                or url.port == 0 or (url.scheme != "https" and not (
                    url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")))):
            raise ValueError
        return url.scheme + "://" + url.netloc
    except (TypeError, ValueError, AttributeError):
        raise HTTPException(400, "Use an HTTPS team address or loopback HTTP") from None


def _invite(data):
    invite = data.get("invite")
    if not isinstance(invite, str):
        raise HTTPException(400, "Missing invitation")
    host, _, code = invite.strip().rpartition("#")
    if not code or len(code) > 128:
        raise HTTPException(400, "Invalid invitation")
    return _origin(host or data.get("url", "")), code


class Unreachable(HTTPException):
    """No answer at all, unlike a refusal, an unexpected answer or a failed identity check."""


def _tls(exc):
    import ssl
    while exc and not isinstance(exc, ssl.SSLError):
        exc = exc.__cause__ or exc.__context__
    return exc is not None


def _owner_key(token):
    """Whether a saved membership is the owner's own team on this computer. Unsure counts as yes."""
    from wingsdesk.team import host as team_host
    try:
        return ((team_host.DEFAULT_DIR / "owner.key").exists()
                and hmac.compare_digest(token.encode(), team_host.owner_token(team_host.DEFAULT_DIR).encode()))
    except (OSError, ValueError):
        return True


class Connection:
    def __init__(self, url, token="", transport=None):
        import httpx
        self.url = url
        self.token = token
        import ssl
        self.client = httpx.AsyncClient(base_url=url, trust_env=False, transport=transport,
                                        verify=ssl.create_default_context() if url.startswith("https:") else True,
                                        timeout=6, limits=httpx.Limits(max_connections=5))
        self.picker = TeamAgents()
        self.advertised = None
        self.owner = False
        self.lock = asyncio.Lock()
        self.polls = set()

    async def drain_polls(self):
        # A full pool of long polls could otherwise block the leave request.
        polls = tuple(self.polls)
        for task in polls:
            task.cancel()
        if polls:
            await asyncio.gather(*polls, return_exceptions=True)

    async def call(self, method, route, body=None, params=None):
        import httpx
        headers = {"Accept-Encoding": "identity"}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        timeout = 6 + (params or {}).get("wait", 0)
        try:
            async with asyncio.timeout(timeout + 1):
                async with self.client.stream(method, route, headers=headers, json=body,
                                              params=params, timeout=timeout) as response:
                    raw = bytearray()
                    async for chunk in response.aiter_raw():
                        if len(raw) + len(chunk) > 12 * 1024 * 1024:
                            raise HTTPException(502, "Room response too large")
                        raw.extend(chunk)
                    if response.status_code >= 400:
                        code = response.status_code
                        raise HTTPException(code, {401: "Room access expired", 403: "Access denied",
                            409: "Name or message ID already used", 410: "Invitation expired",
                            422: "Invalid room request"}.get(code, "Room request failed"))
                    result = json.loads(raw)
                    if not isinstance(result, dict) or not response.is_success:
                        raise ValueError
                    return result
        except (ValueError, httpx.HTTPError, TimeoutError, RuntimeError) as exc:
            silent = isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, TimeoutError)) and not _tls(exc)
            raise (Unreachable if silent else HTTPException)(502, "Cannot reach or verify the team host") from None

    async def publish(self, names):
        if self.advertised != names:
            await self.call("PUT", "/agents", {"agents": names})
            self.advertised = names


def install(app, local, snapshot, scope, *, transport=None, credentials=None):
    current = None
    service = None
    change = asyncio.Lock()

    async def ensure_service(token):
        # Called with `change` held. Only ever the default service, on this computer.
        nonlocal service
        if transport is None:
            from wingsdesk.team import host as team_host
            service = await asyncio.to_thread(team_host.start_local) or service
            await asyncio.to_thread(team_host.verify_local, token)

    def vault():
        nonlocal credentials
        if credentials is None:
            from wingsdesk.team.credentials import CredentialStore
            credentials = CredentialStore(str(Path(scope()).resolve()))
        return credentials

    async def guard(request: Request):
        if not local(request):
            raise HTTPException(403, "Local desktop required")

    router = APIRouter(prefix="/api/team", dependencies=[Depends(guard)])

    def respond(data):
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    async def connected():
        nonlocal current
        async with change:
            if current is None:
                try:
                    saved = await asyncio.to_thread(vault().read)
                except OSError:
                    saved = None
                if not saved:
                    raise HTTPException(409, "Join a team first")
                if saved["url"] == LOCAL and transport is None:
                    from wingsdesk.team import host as team_host
                    try:
                        # Without the owner key the service cannot be identified, so stop here.
                        _, key = await asyncio.to_thread(team_host.local_credentials)
                        await ensure_service(key)
                    except (OSError, ValueError):
                        # Never send a saved key to an unidentified program on this port.
                        raise HTTPException(502, "Could not open the team room on this computer") from None
                current = await asyncio.to_thread(Connection, _origin(saved["url"]), saved["token"], transport)
            return current

    async def sync_room(conn, since=0, wait=0, people=None, *, joining=False):
        async with conn.lock:
            if not joining and current is not conn:
                raise HTTPException(409, "Team changed")
            await conn.publish(conn.picker.shared(*snapshot()))
            params = {"since": since, "wait": wait} | ({"people": people} if people else {})
            poll = asyncio.create_task(conn.call("GET", "/sync", params=params))
            conn.polls.add(poll)
        try:
            result = await poll
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            raise HTTPException(409, "Team changed") from None
        finally:
            conn.polls.discard(poll)
        if not all(k in result for k in ("room", "member_id", "members", "messages", "owner", "more")):
            raise HTTPException(502, "Unexpected team response")
        conn.owner = bool(result["owner"])
        result["room"] = {"name": result["room"], "host": conn.url, "host_reads_chat": True}
        # After a host restart or a long sleep the host has forgotten presence.
        mine = next((m for m in result["members"] if m["member_id"] == result["member_id"]), None)
        if mine is not None and mine["agents"] != conn.advertised:
            async with conn.lock:
                if current is conn:
                    conn.advertised = None
                    await conn.publish(conn.picker.shared(*snapshot()))
                    mine["agents"] = conn.advertised
        return result

    @router.post("/join/preview")
    async def preview(data: dict):
        url, _ = _invite(data)
        conn = await asyncio.to_thread(Connection, url, transport=transport)
        try:
            info = await conn.call("GET", "/info")
            return respond({"room": {"name": info.get("room"), "host": url, "host_reads_chat": True}})
        finally:
            await conn.client.aclose()

    @router.post("/host")
    @router.post("/join")
    async def join(request: Request, data: dict):
        nonlocal current
        async with change:
            if current:
                raise HTTPException(409, "Leave your current team first")
            hosting = request.url.path.endswith("/host")
            if hosting:
                url = _origin(data.get("url", LOCAL))
                token = data.get("token")
                if not token and "url" not in data:
                    from wingsdesk.team import host as team_host
                    try:
                        address, token = await asyncio.to_thread(team_host.prepare)
                        url = _origin(address)
                        if url == LOCAL:
                            await ensure_service(token)
                    except (OSError, ValueError):
                        raise HTTPException(409, "Could not start the team room on this computer") from None
                if not isinstance(token, str) or not token:
                    raise HTTPException(409, "Missing team owner key")
            else:
                url, code = _invite(data)
                token = ""
            conn = await asyncio.to_thread(Connection, url, token, transport)
            try:
                if not hosting:
                    member = await conn.call("POST", "/join", {"invite": code, "name": data.get("name")})
                    conn.token = member.get("token")
                    if not isinstance(conn.token, str) or not conn.token:
                        raise HTTPException(502, "Missing membership")
                result = await sync_room(conn, joining=True)
                if hosting and not result["owner"]:
                    raise HTTPException(403, "Owner credential required")
                try:
                    await asyncio.to_thread(vault().save, url, conn.token)
                except OSError:
                    conn.session_only = result["session_only"] = True
                current = conn
                return respond(result)
            finally:
                if current is not conn:
                    await conn.client.aclose()

    @router.get("/sync")
    async def sync(since: int = Query(0, ge=0), wait: int = Query(0, ge=0, le=15),
                   people: str | None = Query(None, max_length=64)):
        conn = await connected()
        result = await sync_room(conn, since, wait, people)
        if current is not conn:
            raise HTTPException(409, "Team changed")
        return respond(result)

    @router.get("/agents")
    async def options():
        conn = await connected()
        async with conn.lock:
            return respond({"agents": conn.picker.options(*snapshot())})

    @router.put("/agents")
    async def select(data: dict):
        conn = await connected()
        async with conn.lock:
            if current is not conn:
                raise HTTPException(409, "Team changed")
            state = snapshot()
            try:
                rows = conn.picker.select(*state, data.get("agents"))
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from None
            try:
                await conn.publish(conn.picker.shared(*state))
            except HTTPException:
                conn.picker = TeamAgents()
                conn.advertised = None
                raise
            return respond({"agents": rows})

    @router.post("/invites")
    async def invite():
        conn = await connected()
        result = await conn.call("POST", "/invites", {})
        result["invite"] = conn.url + "#" + result["invite"]
        return respond(result)

    @router.post("/messages")
    async def message(data: dict):
        conn = await connected()
        return respond(await conn.call("POST", "/messages",
                                      {k: data.get(k) for k in ("client_id", "text")}))

    @router.post("/revoke")
    async def revoke(data: dict):
        conn = await connected()
        return respond(await conn.call("POST", "/revoke", {"member_id": data.get("member_id")}))

    @router.post("/leave")
    async def leave(data: dict | None = None):
        # "forget" is the person's second confirmation. It only counts while the team gives no answer.
        nonlocal current
        async with change:
            conn = current
            if conn is None:
                try:
                    saved = await asyncio.to_thread(vault().read)
                except OSError:
                    saved = None
                if saved:
                    conn = current = await asyncio.to_thread(
                        Connection, _origin(saved["url"]), saved["token"], transport)
            if conn:
                async with conn.lock:
                    await conn.drain_polls()
                    try:
                        await conn.call("POST", "/leave", {})
                    except Unreachable as exc:
                        if conn.owner or await asyncio.to_thread(_owner_key, conn.token):
                            raise
                        if (data or {}).get("forget") is not True:
                            return JSONResponse({"detail": exc.detail, "unreachable": True}, 502,
                                                headers={"Cache-Control": "no-store"})
                    except HTTPException as exc:
                        if exc.status_code != 401:  # Already revoked or left.
                            raise
                    conn.picker = TeamAgents()
                    conn.advertised = []
                    current = None
                    await conn.client.aclose()
            if not getattr(conn, "session_only", False):
                try:
                    await asyncio.to_thread(vault().clear)
                except OSError:
                    raise HTTPException(503, "Cannot remove saved membership") from None
            return respond({"ok": True})

    async def shutdown():
        nonlocal current, service
        async with change:
            if service:
                from wingsdesk.team import host as team_host
                await asyncio.to_thread(team_host.stop_local, service)
                service = None
            if current:
                conn = current
                async with conn.lock:
                    current = None
                    await conn.drain_polls()
                    await conn.client.aclose()

    app.include_router(router)
    app.router.on_shutdown.append(shutdown)
