"""Desktop-only access to the chat UI.

The chat server serves its web app only to the WingsDesk desktop app. At every
start the server writes a fresh random key to a private per-port file in the
user's state directory; the desktop app reads it and sends it on ``GET /`` as
``X-WingsDesk-Desktop``. Ordinary browser tabs, which cannot read the file,
get a short notice and no session token, so every API and the WebSocket (which
require that token) stay closed to them.

After a valid ``GET /`` the server also sets an HttpOnly, SameSite=Strict cookie
so the desktop page's own subresources (for example image previews, which
cannot carry headers) keep working. Native clients (agent wrappers, hooks,
health probes) send neither an Origin nor Sec-Fetch headers and are unaffected.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from pathlib import Path
import secrets
import time

HEADER = "x-wingsdesk-desktop"
COOKIE = "wingsdesk_desktop"

NOTICE_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WingsDesk</title>
<style>
  :root { color-scheme: dark light; }
  body { margin: 0; min-height: 100vh; display: grid; place-items: center;
         font: 15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
         background: #15141b; color: #e8e6f0; }
  main { max-width: 30rem; padding: 2rem; text-align: center; }
  h1 { font-size: 1.4rem; margin: 0 0 .75rem; }
  p { margin: .5rem 0; color: #b9b5c9; }
  @media (prefers-color-scheme: light) { body { background: #f6f5fa; color: #1d1b26; } p { color: #555064; } }
</style></head>
<body><main>
<h1>Open the WingsDesk desktop app</h1>
<p>This chat room is available only in the WingsDesk desktop app.</p>
<p>Start <strong>WingsDesk</strong> from your applications menu or desktop shortcut.</p>
</main></body></html>
"""


def key_path(port: int, home: Path | None = None) -> Path:
    return (home or Path.home()) / ".local" / "state" / "wingsdesk" / f"desktop-{int(port)}.key"


def new_key() -> str:
    return secrets.token_hex(32)


def write_key(port: int, home: Path | None = None, key: str | None = None) -> str:
    """Save this server start's 64-hex-character key (mode 0600, atomic).

    run.py calls this only after it has bound the chat port, so a second server that
    fails to bind can never replace the running server's key."""
    path = key_path(port, home)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise RuntimeError(f"Refusing a linked desktop key path: {path}")
    key = key or new_key()
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            stream.write(key)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return key


def is_desktop(headers, key: str) -> bool:
    value = headers.get(HEADER, "")
    return bool(key) and len(value) == len(key) and hmac.compare_digest(value.encode(), key.encode())


def registration_proof(key: str, body: bytes) -> str:
    stamp = f"{int(time.time())}.{secrets.token_hex(16)}"
    return stamp + "." + _signature(key, stamp, body)


def _signature(key, stamp, body):
    return hmac.new(key.encode(), b"native registration " + stamp.encode() + b" " + body, hashlib.sha256).hexdigest()


def consume_registration(key, body, proof, used):
    """Verify and consume on the server event loop with no intervening await."""
    if not key or len(proof) > 128:
        return False
    try:
        stamp, signature = proof.rsplit(".", 1)
        issued, nonce = stamp.split(".")
        issued = int(issued)
    except ValueError:
        return False
    now = int(time.time())
    if not now - 30 <= issued <= now + 5 or not hmac.compare_digest(
            signature.encode(), _signature(key, stamp, body).encode()):
        return False
    for name in [name for name, expiry in used.items() if expiry < now]:
        del used[name]
    if stamp in used:
        return False
    used[stamp] = issued + 30
    return True


def local_host(host, port):
    return host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}")


def local_socket(ws, port, *, native=False):
    """Desktop pages use local HTTP. Native chat clients may omit Origin."""
    host = ws.headers.get("host", "")
    origin = ws.headers.get("origin")
    return (local_host(host, port)
            and ((native and origin is None) or origin == "http://" + host))


def socket_token(ws):
    # Session credentials stay out of URLs and access logs.
    for protocol in ws.headers.get("sec-websocket-protocol", "").split(","):
        if protocol.strip().startswith("session."):
            return protocol.strip()[8:]
    return ""


def cookie_value(key: str) -> str:
    return hmac.new(key.encode(), b"wingsdesk desktop cookie", hashlib.sha256).hexdigest()


def has_cookie(cookies, key: str) -> bool:
    value = cookies.get(COOKIE, "")
    expected = cookie_value(key) if key else ""
    return bool(expected) and len(value) == len(expected) and hmac.compare_digest(value.encode(), expected.encode())


def from_browser(headers) -> bool:
    """Browsers add Origin and/or Sec-Fetch-* headers; native HTTP clients do not."""
    return any(headers.get(h) for h in ("origin", "sec-fetch-site", "sec-fetch-mode", "sec-fetch-dest"))
