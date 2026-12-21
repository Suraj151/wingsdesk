"""Run the optional team service separately from the local desktop server."""
import argparse
import hmac
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request

import uvicorn


PORT = 8310
LOCAL = f"http://127.0.0.1:{PORT}"
DEFAULT_DIR = Path.home() / ".local" / "state" / "wingsdesk" / "team"


def _check_private(path):
    info = path.lstat()
    if path.is_symlink() or (os.name == "posix" and
                             (info.st_uid != os.getuid() or info.st_mode & 0o077)):
        raise ValueError(f"Use an owner-only directory and key file: {path}")


def owner_token(directory):
    """Initialize an owner key once, or reuse it without disclosing it to stdout."""
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_private(directory)
    key = directory / "owner.key"
    if not key.exists():
        if (directory / "team.sqlite3").exists():
            raise ValueError("Existing team database requires the original owner.key")
        # Publish only a complete key, without replacing a concurrent creator's key.
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as temp:
            temp.write(secrets.token_hex(32).encode("ascii"))
        try:
            os.link(temp.name, key)
        except FileExistsError:
            pass
        finally:
            os.unlink(temp.name)
    _check_private(key)
    if not key.is_file() or key.stat().st_size != 64:
        raise ValueError("Invalid team owner key")
    value = key.read_text(encoding="ascii")
    if not re.fullmatch("[a-f0-9]{64}", value):
        raise ValueError("Invalid team owner key")
    return value


def local_credentials():
    """Read the host-selected endpoint only from the owner's private directory."""
    _check_private(DEFAULT_DIR)
    endpoint = DEFAULT_DIR / "endpoint"
    _check_private(endpoint)
    if not (DEFAULT_DIR / "owner.key").exists():
        raise ValueError("Missing owner key")
    return endpoint.read_text(encoding="ascii"), owner_token(DEFAULT_DIR)


def prepare():
    """The room address and owner key, creating the key for a first local room."""
    token = owner_token(DEFAULT_DIR)
    if not (DEFAULT_DIR / "endpoint").exists():
        return LOCAL, token
    return local_credentials()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def verify_local(token):
    """Check that the program on the local port holds the owner key, without sending it."""
    nonce = secrets.token_hex(32)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    try:
        with opener.open(f"{LOCAL}/proof?nonce={nonce}", timeout=5) as response:
            proof = json.loads(response.read(4096))["proof"]
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        raise ValueError("Another program is using the team port") from None
    from wingsdesk.team.service import owner_proof
    if not isinstance(proof, str) or not proof.isascii() or not hmac.compare_digest(proof, owner_proof(token, nonce)):
        raise ValueError("Another program is using the team port")


def _listening():
    try:
        socket.create_connection(("127.0.0.1", PORT), 0.5).close()
        return True
    except OSError:
        return False


def start_local(timeout=15):
    """Start the default loopback service. Returns the process, or None if nothing needed starting."""
    endpoint = DEFAULT_DIR / "endpoint"
    if endpoint.exists() and endpoint.read_text(encoding="ascii") != LOCAL:
        return None  # The owner runs a custom (TLS) host; never replace its address.
    if _listening():
        return None
    child = subprocess.Popen([sys.executable, "-m", "wingsdesk.team.host"], cwd=Path(__file__).resolve().parents[2], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and child.poll() is None:
        if _listening():
            return child
        time.sleep(0.1)
    stop_local(child)
    raise OSError("The team service did not start")


def stop_local(child):
    if child and child.poll() is None:
        child.terminate()
        try:
            child.wait(5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1", help="Bind IP. LAN hosting requires TLS.")
    parser.add_argument("--hostname", help="DNS name on the trusted TLS certificate")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--room", default="Team", help="Initial room name")
    parser.add_argument("--owner", default="Host", help="Initial host display name")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--cert", help="TLS server certificate chain in PEM format")
    parser.add_argument("--key", help="TLS server private key in PEM format")
    args = parser.parse_args(argv)
    try:
        address = ipaddress.ip_address(args.host)
    except ValueError:
        parser.error("--host must be a numeric IP address")
    if args.hostname and (not args.cert or not re.fullmatch(r"[a-zA-Z0-9.-]+", args.hostname)):
        parser.error("Use a DNS hostname with TLS")
    if address.is_unspecified and not args.hostname:
        parser.error("Specify --hostname or bind to a specific IP")
    if not 1 <= args.port <= 65535:
        parser.error("Invalid port")
    if bool(args.cert) != bool(args.key) or (not address.is_loopback and not args.cert):
        parser.error("Provide both --cert and --key for TLS on non-loopback addresses")
    try:
        if args.cert:
            ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER).load_cert_chain(args.cert, args.key)
        token = owner_token(args.data_dir)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    from wingsdesk.team.service import create_app
    app = create_app(args.data_dir / "team.sqlite3", room=args.room, owner=args.owner, owner_token=token)
    host = args.hostname or (f"[{address}]" if address.version == 6 else str(address))
    endpoint = f"{'https' if args.cert else 'http'}://{host}:{args.port}"
    with tempfile.NamedTemporaryFile(dir=args.data_dir, delete=False) as descriptor:
        descriptor.write(endpoint.encode("ascii"))
    os.replace(descriptor.name, args.data_dir / "endpoint")
    uvicorn.run(app, host=str(address), port=args.port, ssl_certfile=args.cert, ssl_keyfile=args.key,
                access_log=False, proxy_headers=False)


if __name__ == "__main__":
    main()
