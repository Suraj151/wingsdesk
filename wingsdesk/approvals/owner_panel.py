"""Optional owner panel. Start interactively, beside WingsDesk, on loopback."""
import asyncio
import logging
import hmac
import os
import secrets
import sys
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from wingsdesk.approvals.setup import action

ORIGIN = "http://127.0.0.1:8312"
ASSETS = Path(__file__).resolve().parents[2] / "static"
LOG = logging.getLogger("uvicorn.error")


async def desktop_auth():
    # No privileged program is launched. The desktop handles all credentials.
    try:
        start = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
        subject = f"{os.getpid()},{int(start)},{os.getuid()}"
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/pkcheck", "--action-id", action(),
            "--process", subject, "--allow-user-interaction",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL)
        try:
            return await asyncio.wait_for(proc.wait(), 60) == 0
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    except (OSError, ValueError, IndexError, asyncio.TimeoutError):
        return False


def create_panel(code, timeout=300, key=None, *, authenticate=None):
    app = FastAPI(openapi_url=None)
    pending = {}
    session = None
    expires = 0
    attempts = 0
    pair_by = time.monotonic() + 300

    active_until = 0.0
    # Production desktop panels always have a fresh private hook key.
    # Domain separation keeps the hook credential out of the webview.
    app_proof = (hmac.digest(key, b"WingsDesk desktop owner v1", "sha256").hex().encode()
                 if key is not None and authenticate is not None else None)

    def valid_owner(request):
        supplied = request.headers.get("x-owner", "")
        return (session and time.monotonic() < expires and
                secrets.compare_digest(supplied.encode(), session.encode()))

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if (request.headers.get("host") != ORIGIN[7:] or
                request.headers.get("origin", ORIGIN) != ORIGIN):
            return Response(status_code=403)
        if (app_proof is not None and request.url.path not in ("/request", "/ready") and
                not secrets.compare_digest(request.headers.get("x-wingsdesk-owner-app", "").encode(), app_proof)):
            return Response("Open the WingsDesk desktop app.", status_code=403,
                            media_type="text/plain", headers={"Cache-Control":"no-store"})
        if request.method == "POST":
            if request.headers.get("content-type") != "application/json":
                return Response(status_code=415)
            length = request.headers.get("content-length", "")
            if not length.isdigit() or len(length) > 6 or int(length) > 100000:
                return Response(status_code=413)
            if request.url.path == "/request":
                if "origin" in request.headers or "sec-fetch-site" in request.headers:
                    return Response(status_code=403)
            elif request.headers.get("origin") != ORIGIN:
                return Response(status_code=403)
        if request.url.path in ("/pending", "/decide"):
            if not valid_owner(request):
                return Response(status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; object-src 'none'; form-action 'none'; "
            "frame-ancestors http://127.0.0.1:8311 http://127.0.0.1:8300 http://localhost:8300")
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/ready")
    async def ready():
        return Response(status_code=204)

    @app.get("/")
    async def index():
        return FileResponse(ASSETS / "owner.html")

    @app.get("/assets/{name}")
    async def assets(name: str):
        if name not in ("owner.js", "owner.css"):
            return Response(status_code=404)
        return FileResponse(ASSETS / name)

    pairing = False
    retry_at = 0

    def active_request():
        # A paired window polls every 1.5 seconds. A clean departure
        # releases the lease early. Only authenticated checks renew it.
        return pending and time.monotonic() < min(active_until, expires)

    @app.post("/depart")
    async def depart(request: Request):
        nonlocal active_until
        if authenticate is None or not valid_owner(request):
            return Response(status_code=403)
        # Keep the session valid for ordinary reloads until a new owner
        # authenticates. Never resolve or extend a request on departure.
        active_until = 0.0
        return Response(status_code=204)

    def pair_block():
        if pairing:
            return {"reason": "prompt"}
        if active_request():
            return {"reason": "request", "seconds": max(1, int(min(active_until, expires) - time.monotonic()) + 1)}
        remaining = retry_at - time.monotonic()
        if remaining > 0:
            return {"reason": "cooldown", "seconds": int(remaining) + 1}
        return {}

    # A native, unpaired panel can advertise its presence, never read a
    # request or decide it. Keep this separate from the paired owner's lease.
    standby_until = 0.0

    def owner_present():
        return session and time.monotonic() < min(active_until, expires)

    @app.get("/pair-mode")
    async def mode(request: Request):
        nonlocal standby_until
        status = {"desktop": authenticate is not None, **pair_block()}
        if (app_proof is not None and request.headers.get("x-pair-standby") == "1"
                and not owner_present()):
            standby_until = time.monotonic() + 12
            status["waiting"] = sum(not future.done() for _, future in pending.values())
        return status

    @app.post("/pair-desktop")
    async def pair_desktop(request: Request, body: dict):
        nonlocal pairing, retry_at, session, expires, active_until, standby_until
        if authenticate is None or body != {"pair": True}:
            return Response(status_code=403)
        if block := pair_block():
            return JSONResponse(block, status_code=429)
        pairing = True
        try:
            if not await authenticate() or await request.is_disconnected() or active_request():
                return Response(status_code=403)
            # Rotate atomically. Existing futures and deadlines stay intact.
            standby_until = 0.0
            active_until = time.monotonic() + 30
            session = secrets.token_urlsafe(32)
            expires = time.monotonic() + 8 * 3600
            return {"owner": session}
        finally:
            pairing = False
            retry_at = time.monotonic() + 10

    @app.post("/pair")
    async def pair(body: dict):
        nonlocal session, expires, attempts, code
        attempts += 1
        if (authenticate is not None or not code or attempts > 5 or time.monotonic() > pair_by or
                not secrets.compare_digest(code.encode(), str(body.get("code", "")).encode())):
            return Response(status_code=403)
        code = None
        session = secrets.token_urlsafe(32)
        expires = time.monotonic() + 8 * 3600
        return {"owner": session}

    @app.post("/request")
    async def submit(request: Request, body: dict):
        if key is None:  # In-memory tests without external hooks.
            return await wait_for_owner(request, body)
        nonce = request.headers.get("X-Nonce", "").encode()
        expected = hmac.digest(key, nonce + await request.body(), "sha256").hex().encode()
        if len(nonce) != 48 or not secrets.compare_digest(expected, request.headers.get("X-Signature", "").encode()):
            return Response(status_code=403)
        reply = JSONResponse(await wait_for_owner(request, body))
        reply.headers["X-Reply"] = hmac.digest(key, nonce + reply.body, "sha256").hex()
        return reply

    async def wait_for_owner(request: Request, body: dict):
        awaiting_pair = authenticate is not None and not owner_present()
        if awaiting_pair and (app_proof is None or (not pairing and time.monotonic() >= standby_until)):
            return {"decision": "defer"}
        provider, tool, detail = (body.get(k) for k in ("provider", "tool", "detail"))
        if (provider not in ("codex", "claude", "gemini") or
                (provider == "gemini" and tool != "Save launch settings") or not isinstance(tool, str) or
                not 0 < len(tool) <= 128 or not isinstance(detail, str) or not detail.strip() or
                (not awaiting_pair and (not session or time.monotonic() >= expires)) or len(pending) >= 8):
            return {"decision": "defer"}
        key = secrets.token_urlsafe(24)
        future = asyncio.get_running_loop().create_future()
        review = body.get("review") is True and "[masked]" in detail
        pending[key] = ({"review": review, "id": key, "provider": provider, "tool": tool, "detail": detail,
                         "deadline": int(time.time() + timeout)}, future)
        try:
            end = time.monotonic() + timeout
            while time.monotonic() < end:
                if await request.is_disconnected():
                    break
                if awaiting_pair:
                    if owner_present():
                        awaiting_pair = False
                    elif not pairing and time.monotonic() >= standby_until:
                        break
                done, _ = await asyncio.wait([future], timeout=max(0, min(0.5, end - time.monotonic())))
                if done:
                    return future.result()
            return {"decision": "defer"}
        finally:
            pending.pop(key, None)

    @app.get("/pending")
    async def outstanding(request: Request):
        nonlocal active_until
        if not valid_owner(request):
            return Response(status_code=403)
        active_until = time.monotonic() + 30
        return [record for record, future in pending.values() if not future.done()]

    @app.post("/decide")
    async def decide(request: Request, body: dict):
        # The key may have rotated while middleware was reading the body.
        nonlocal active_until
        if not valid_owner(request):
            return Response(status_code=403)
        active_until = time.monotonic() + 30
        pair = pending.get(str(body.get("id", "")))
        if not pair or pair[1].done() or time.time() >= pair[0]["deadline"]:
            return Response(status_code=409)
        answer, feedback = body.get("decision"), body.get("feedback", "")
        record, future = pair
        choices = {"deny", "defer"}
        if "[masked]" not in record["detail"]:
            choices.add("allow")
        elif record["review"]:
            choices.add("review")
        if (answer not in tuple(choices) or not isinstance(feedback, str)
                or len(feedback) > 1000 or (feedback and answer != "deny")):
            return Response(status_code=400)
        future.set_result({"decision": answer, "feedback": feedback})
        LOG.info("Owner decision %d %s %r %s", time.time(), record["provider"], record["tool"], answer)
        return {"ok": True}

    return app


if __name__ == "__main__":
    import uvicorn
    desktop = sys.argv[1:] == ["--desktop"]
    if not desktop:
        sys.exit("Open the WingsDesk desktop app. Browser code pairing has been retired.")
    from wingsdesk.approvals.claude_permission_hook import KEY
    import socket
    import errno
    os.umask(0o077)
    KEY.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with socket.socket() as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # A previous code-only panel may have closed without SO_REUSEADDR.
        for attempt in range(66):
            try:
                sock.bind(("127.0.0.1", 8312))
                break
            except OSError as exc:
                if not desktop or exc.errno != errno.EADDRINUSE or attempt == 65:
                    raise
                with socket.socket() as probe:
                    if probe.connect_ex(("127.0.0.1", 8312)) == 0:
                        raise
                time.sleep(1)
        sock.listen()
        key = secrets.token_bytes(32)
        tmp = KEY.with_suffix("." + secrets.token_hex(8))
        with tmp.open("xb") as stream:
            stream.write(key)
        tmp.replace(KEY)
        try:
            uvicorn.Server(uvicorn.Config(create_panel(None, key=key, authenticate=desktop_auth), access_log=False)).run(sockets=[sock])
        finally:
            if KEY.exists() and KEY.read_bytes() == key:
                KEY.unlink()
