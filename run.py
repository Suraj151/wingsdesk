"""Entry point — starts MCP server (port 8200) + web UI (port 8300)."""

import argparse
import hashlib
import os
import asyncio
import secrets
import sys
import threading
import time
import logging
from pathlib import Path

# Ensure the project directory is on the import path
ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))


def _parse_args():
    parser = argparse.ArgumentParser(
        description="Start WingsDesk (web UI + MCP server).",
        epilog="Flags override config.toml for this invocation. The same flags "
               "are also accepted by wrapper.py and wrapper_api.py so a launcher "
               "can isolate per-project instances by passing matching values to "
               "each process.",
    )
    parser.add_argument("--data-dir",      default=None, help="Override server.data_dir (path)")
    parser.add_argument("--port",          default=None, help="Override server.port (int)")
    parser.add_argument("--mcp-http-port", default=None, help="Override mcp.http_port (int)")
    parser.add_argument("--mcp-sse-port",  default=None, help="Override mcp.sse_port (int)")
    parser.add_argument("--upload-dir",    default=None, help="Override images.upload_dir (path)")
    parser.add_argument("--allow-network", action="store_true",
                        help="Allow binding to non-localhost hosts (with confirmation).")
    return parser.parse_args()


def _keep_errors(folder):
    """The window starts this server without a terminal, so what goes wrong is kept in a small file: server-errors.log."""
    from logging.handlers import RotatingFileHandler

    class Private(RotatingFileHandler):
        def _open(self):  # also the next one, when this one is full
            os.close(os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600))
            return super()._open()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        handler = Private(folder / "server-errors.log", maxBytes=500_000, backupCount=1, encoding="utf-8")
    except OSError:
        return
    handler.setLevel(logging.ERROR)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(name)s] %(levelname)s: %(message)s"))
    logging.getLogger().addHandler(handler)


def _wait_for_ports(*ports, limit=0.5):
    """Return as soon as the agents' ports answer, so the window opens sooner. Never wait longer than the limit."""
    import socket
    until = time.monotonic() + limit
    for port in ports:
        while time.monotonic() < until:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
                break
            except OSError:
                time.sleep(0.01)


def _answers(port):
    import socket
    try:
        socket.create_connection(("127.0.0.1", int(port)), timeout=0.3).close()
        return True
    except OSError:
        return False


def main():
    from wingsdesk.server.config import desktop_tools
    desktop_tools()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    # Parse flags for --help support; the actual env propagation happens via
    # the shared config_loader.apply_cli_overrides helper so run.py and the
    # wrappers use identical extraction logic.
    _parse_args()

    from wingsdesk.server.config import apply_cli_overrides, load_config
    apply_cli_overrides()

    from wingsdesk import former_name
    former_name.own_folders()
    former_name.move_state()
    from wingsdesk import paths, places
    try:
        paths.ready(ROOT)
        config = load_config(ROOT)
    except places.RecoveryRequired as exc:
        print(f"\n  WingsDesk did not start, so that no chat is lost. {exc}\n")
        sys.exit(1)
    except FileNotFoundError as exc:
        print(f"Error: {exc.filename} not found")
        sys.exit(1)

    # --- Security: generate a random session token (in-memory only) ---
    session_token = secrets.token_hex(32)

    # Configure the FastAPI app (creates shared store)
    from wingsdesk.server.app import app, configure
    from wingsdesk.server.events import set_event_loop
    server_cfg = config.get("server", {})
    chat_data = ROOT / server_cfg.get("data_dir", "./data")
    _keep_errors(chat_data)
    ownership = former_name.only_server(chat_data, wait=10)  # kept until this server ends
    alone = ownership.__enter__()
    if alone is False:
        # Two servers would give two messages the same number, and each would write over what the other saved.
        print(f"\n  Another WingsDesk server is already using this data: {chat_data}")
        print("  Close it first, or choose another folder with --data-dir.\n")
        sys.exit(former_name.IN_USE)
    if alone and not _answers(server_cfg.get("port", 8300)):
        former_name.move_chat(chat_data)  # nobody else is writing the chat file
    from wingsdesk.server.channels import RenameUnfinished
    try:
        configure(config, session_token=session_token)
    except RenameUnfinished as exc:
        print(f"\n  {exc}\n")
        sys.exit(former_name.RENAME_UNFINISHED)  # the window explains it

    # Desktop-only UI: a fresh per-port key that only the desktop app can read.
    from wingsdesk.server import state as _app_module
    from wingsdesk.server import gate as desktop_gate
    _app_module.desktop_key = desktop_gate.new_key()  # saved to disk only after the port is bound

    # Share stores with the MCP bridge
    from wingsdesk.server.state import store, rules, summaries, jobs, room_settings, registry, router as app_router, agents as app_agents, session_engine, session_store
    from wingsdesk.server import mcp_bridge
    mcp_bridge.store = store
    mcp_bridge.rules = rules
    mcp_bridge.summaries = summaries
    mcp_bridge.jobs = jobs
    mcp_bridge.room_settings = room_settings
    mcp_bridge.registry = registry
    mcp_bridge.config = config
    mcp_bridge.router = app_router
    mcp_bridge.agents = app_agents

    # Enable cursor and role persistence across restarts
    data_dir = ROOT / config.get("server", {}).get("data_dir", "./data")
    mcp_bridge._CURSORS_FILE = data_dir / "mcp_cursors.json"
    mcp_bridge._load_cursors()
    mcp_bridge.mentions.keep_in(data_dir / "unread_mentions.json")
    from wingsdesk.server import catchup
    catchup.marks = catchup.Marks(data_dir / "catchup_marks.json")
    mcp_bridge._ROLES_FILE = data_dir / "roles.json"
    mcp_bridge._load_roles()

    # Start MCP servers in background threads
    http_port = config.get("mcp", {}).get("http_port", 8200)
    sse_port = config.get("mcp", {}).get("sse_port", 8201)
    mcp_bridge.mcp_http.settings.port = http_port
    mcp_bridge.mcp_sse.settings.port = sse_port

    threading.Thread(target=mcp_bridge.run_http_server, daemon=True).start()
    threading.Thread(target=mcp_bridge.run_sse_server, daemon=True).start()
    _wait_for_ports(http_port, sse_port)
    logging.getLogger(__name__).info("MCP streamable-http on port %d, SSE on port %d", http_port, sse_port)

    # Mount static files
    from fastapi.responses import HTMLResponse
    from wingsdesk.server.static_assets import Assets, fingerprinted

    static_dir = ROOT / "static"

    # A per-session discriminator lets an app opened from a second checkout
    # distinguish this room without returning the local path to the browser.
    room_tag = hashlib.sha256((session_token + os.path.normcase(str(data_dir.resolve()))).encode()).hexdigest()

    from fastapi import Request as _Request

    host = config.get("server", {}).get("host", "127.0.0.1")
    port = config.get("server", {}).get("port", 8300)

    @app.get("/")
    async def index(request: _Request):
        key = _app_module.desktop_key
        if not desktop_gate.local_host(request.headers.get("host", ""), port) or not desktop_gate.is_desktop(request.headers, key):
            # Ordinary browser tabs get a notice only: no session token, no room data.
            return HTMLResponse(desktop_gate.NOTICE_HTML, status_code=403, headers={"Cache-Control": "no-store"})
        # Read index.html fresh each request so changes take effect without restart.
        # Inject the session token into the HTML so the browser client can use it.
        # This is safe: same-origin policy prevents cross-origin pages from reading
        # the response body, so only the user's own browser tab gets the token.
        html = fingerprinted((static_dir / "index.html").read_text("utf-8"), static_dir)
        injected = html.replace(
            "</head>",
            f'<script>window.__SESSION_TOKEN__="{session_token}";</script>\n</head>',
        )
        response = HTMLResponse(injected, headers={"Cache-Control": "no-store", "X-WingsDesk-Room": room_tag})
        response.set_cookie(desktop_gate.COOKIE, desktop_gate.cookie_value(key), httponly=True,
                            samesite="strict", path="/")
        return response

    app.mount("/static", Assets(directory=str(static_dir)), name="static")

    # Capture the event loop for the store→WebSocket bridge
    @app.on_event("startup")
    async def on_startup():
        set_event_loop(asyncio.get_running_loop())
        if (paths.current(ROOT).data / "desktop-pairing.json").is_file() and host in ("localhost", "127.0.0.1") and port == 8300:
            from wingsdesk.approvals.setup import start_panel
            app.state.owner_panel = await start_panel(ROOT)
        # Resume any sessions that were active before restart
        if session_engine:
            session_engine.resume_active_sessions()

    @app.on_event("shutdown")
    async def stop_owner_panel():
        if getattr(app.state, "owner_panel", None):
            from wingsdesk.approvals.setup import stop_panel
            await stop_panel(app.state.owner_panel)

    # Run web server
    import uvicorn

    # --- Security: warn if binding to a non-localhost address ---
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"\n  !! SECURITY WARNING — binding to {host} !!")
        print("  This exposes WingsDesk to your local network.")
        print()
        print("  Risks:")
        print("  - No TLS: traffic (including session token) is plaintext")
        print("  - Anyone on your network can sniff the token and gain full access")
        print("  - With the token, anyone can @mention agents and trigger tool execution")
        print("  - If agents run with auto-approve, this means remote code execution")
        print()
        print("  Only use this on a trusted home network. Never on public/shared WiFi.")
        if "--allow-network" not in sys.argv:
            print("  Pass --allow-network to start anyway, or set host to 127.0.0.1.\n")
            sys.exit(1)
        else:
            print()
            try:
                confirm = input("  Type YES to accept these risks and start: ").strip()
            except (EOFError, KeyboardInterrupt):
                confirm = ""
            if confirm != "YES":
                print("  Aborted.\n")
                sys.exit(1)

    print(f"\n  WingsDesk")
    print(f"  Web UI:  http://{host}:{port}")
    print(f"  MCP HTTP: http://{host}:{http_port}/mcp  (Claude, Codex)")
    print(f"  MCP SSE:  http://{host}:{sse_port}/sse   (Gemini)")
    print(f"  Data:    {data_dir}")
    print(f"  Agents auto-trigger on @mention")


    # websockets-sansio, where this uvicorn has it: the older "websockets"
    # implementation fails an internal check when it waits on a slow page from two
    # places at once, and stops sending to it.
    import uvicorn.config as _uvicorn_config
    ws_impl = "websockets-sansio" if "websockets-sansio" in getattr(_uvicorn_config, "WS_PROTOCOLS", {}) else "auto"
    # Bind first, then publish the desktop key: a second server that cannot bind the
    # port exits here and never replaces the running server's key file.
    import socket as _socket
    sock = _socket.socket(_socket.AF_INET6 if ":" in host else _socket.AF_INET)
    sock.setsockopt(_socket.SOL_SOCKET, _socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as exc:
        sock.close()
        print(f"  Port {port} is not available: {exc}")
        sys.exit(1)
    desktop_gate.write_key(port, key=_app_module.desktop_key)
    # No per-request access log: the page polls every few seconds; errors and startup lines are still logged.
    # Compressing the chat history only costs time when the page is on this computer.
    # A request that is still open, such as the check for updates on a slow network, must not hold up closing the app:
    # the window waits 8 seconds and then ends the server by force.
    from wingsdesk.server.calm_server import Calm
    server = Calm(uvicorn.Config(app, log_level="info", access_log=False, ws=ws_impl, timeout_graceful_shutdown=3,
                                           ws_per_message_deflate=host not in ("127.0.0.1", "localhost", "::1")))
    # Uvicorn also logs websocket URLs through its error logger.

    class SessionFilter(logging.Filter):
        def filter(self, record):
            message = record.getMessage()
            if session_token in message:
                record.msg = message.replace(session_token, "[redacted]")
                record.args = ()
            return True

    for name in ("uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).addFilter(SessionFilter())
    server.run(sockets=[sock])


if __name__ == "__main__":
    main()
