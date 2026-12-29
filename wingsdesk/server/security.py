"""Who may call the server: the token, origin and loopback checks."""

import hmac
from pathlib import Path

from fastapi.requests import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from wingsdesk.server.routes.uploads import IMAGE_UPLOAD_EXTS


def _extract_agent_token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth and auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-agent-token", "").strip()


def _resolve_authenticated_agent(request: Request) -> dict | None:
    from wingsdesk.server.state import registry
    if not registry:
        return None
    token = _extract_agent_token(request)
    if not token:
        return None
    return registry.resolve_token(token)


# --- Security middleware ---
# Paths that don't require the session token (public assets).
_PUBLIC_PREFIXES = ("/", "/static/")


def _install_security_middleware(token: str, cfg: dict):
    """Add token validation and origin checking middleware to the app."""
    from wingsdesk.server import state as _self
    from wingsdesk.server.app import app
    _self.session_token = token
    port = cfg.get("server", {}).get("port", 8300)
    allowed_origins = {
        f"http://127.0.0.1:{port}",
        f"http://localhost:{port}",
    }

    used_registrations = {}

    class SecurityMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: Request, call_next):
            path = request.url.path

            # Static assets, index page, and uploaded images are public.
            # The index page injects the token client-side via same-origin script.
            # Images keep their public preview URLs. Other attachments require
            # the browser session token, like the rest of the API.
            from wingsdesk.server import gate as desktop_gate
            key = _self.desktop_key
            supplied = request.headers.get("x-session-token") or ""
            token_ok = bool(_self.session_token) and hmac.compare_digest(supplied.encode(), _self.session_token.encode())
            desktop = token_ok or desktop_gate.has_cookie(request.cookies, key)
            if path == "/" or path.startswith("/static/"):
                return await call_next(request)  # GET / itself decides: app for the desktop, notice otherwise

            # Image previews: only the desktop page (cookie) or a token holder; never a plain browser tab.
            if path.startswith("/uploads/") and Path(path).suffix.lower() in IMAGE_UPLOAD_EXTS:
                if desktop or not desktop_gate.from_browser(request.headers):
                    return await call_next(request)
                return JSONResponse({"error": "forbidden: open the WingsDesk desktop app"}, status_code=403)

            # Role list: agent wrappers read it natively; browsers only from the desktop page.
            if path.startswith("/api/roles") and request.method == "GET":
                if desktop or not desktop_gate.from_browser(request.headers):
                    return await call_next(request)
                return JSONResponse({"error": "forbidden: open the WingsDesk desktop app"}, status_code=403)

            # Agent registration/heartbeat: loopback only (no remote agent minting), never from a browser.
            if path.startswith(("/api/register", "/api/deregister/", "/api/heartbeat/")):
                if desktop_gate.from_browser(request.headers):
                    return JSONResponse({"error": "forbidden: agent registration is not available to browsers"},
                                        status_code=403)
                client_ip = request.client.host if request.client else ""
                if client_ip not in ("127.0.0.1", "::1", "localhost"):
                    return JSONResponse(
                        {"error": f"forbidden: agent registration is restricted to local loopback. Source {client_ip} is not allowed."},
                        status_code=403,
                    )
                if path.rstrip("/") == "/api/register":
                    size = request.headers.get("content-length")
                    if size and (not size.isdecimal() or len(size) > 10 or int(size) > 65536):
                        return JSONResponse({"error": "registration too large"}, status_code=413)
                    proof = request.headers.get("x-wingsdesk-registration", "")
                    if not token_ok:
                        if not proof:
                            return JSONResponse({"error": "Update WingsDesk and restart the agent to register with launcher credentials"}, status_code=403)
                        body = bytearray()
                        async for chunk in request.stream():
                            if len(body) + len(chunk) > 65536:
                                return JSONResponse({"error": "registration too large"}, status_code=413)
                            body.extend(chunk)
                        if not desktop_gate.consume_registration(key, bytes(body), proof, used_registrations):
                            return JSONResponse({"error": "invalid launcher credentials"}, status_code=403)
                        request._body = bytes(body)
                return await call_next(request)

            # --- Origin check (blocks cross-origin / DNS-rebinding attacks) ---
            origin = request.headers.get("origin")
            if origin and origin not in allowed_origins:
                return JSONResponse(
                    {"error": "forbidden: origin not allowed"},
                    status_code=403,
                )

            # --- Token check ---
            # Allow registered agents to authenticate via Bearer token
            # for /api/messages and /api/send (no browser session needed).
            auth_header = request.headers.get("authorization", "")
            if auth_header.lower().startswith("bearer ") and (path in ("/api/messages", "/api/send") or path.startswith("/api/rules/")):
                bearer = auth_header[7:].strip()
                if _self.registry and _self.registry.resolve_token(bearer):
                    return await call_next(request)

            if not token_ok:
                return JSONResponse(
                    {"error": "forbidden: invalid or missing session token"},
                    status_code=403,
                )

            return await call_next(request)

    # Added first, so it runs inside the token check: a slow answer is fetched later without holding a connection.
    from wingsdesk.server.checked_input import CheckedInput
    from wingsdesk.server.respond_async import RespondAsync
    app.add_middleware(CheckedInput)
    app.add_middleware(RespondAsync)
    app.add_middleware(SecurityMiddleware)


def _overview_local(request: Request):
    from wingsdesk.server.state import session_token
    return (request.client and request.client.host in ("127.0.0.1", "::1", "localhost")
            and session_token and hmac.compare_digest(request.headers.get("x-session-token", "").encode(), session_token.encode()))
