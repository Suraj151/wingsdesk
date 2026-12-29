"""Finding people on the same private network and inviting them without a code.

Being found is on once the owner has chosen a username, and can be turned off. What the network says about a person (name, device) is only a claim.
The owner of the app decided (20 Dec 2026): an invitation goes out at once, without comparing anything. Where the name may not
say who it is (`unsure`), the page warns and suggests the invite code, which goes to the right person by another way. The user decides.

  inviter -> /ask     certificate, name, commitment to a random value       <- the other side's random value
  inviter -> /reveal  the random value and a signature over everything so far: the sender has the key of that certificate
  inviter -> /send    channel and one-time invite code

Both devices remember each other's certificate once somebody has joined.
"""
import asyncio
import base64
from collections import deque
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import tempfile
import threading
import time
import unicodedata

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
import httpx
from pydantic import BaseModel, ConfigDict, Field
import uvicorn

from wingsdesk import channel_name
from wingsdesk.sharing import network
from wingsdesk.sharing.guest import SharedError
from wingsdesk.sharing.lan import Damaged, GuestProtocol, free, identity

log = logging.getLogger(__name__)
SERVICE = "_wingsdesk-near._tcp.local."
# A closed group on the network (tests set one per run): only computers with the same group see each other, so a test
# never finds, or invites, a real WingsDesk on the same network. Empty for everybody else.
GROUP = os.environ.get("WINGSDESK_NEARBY_GROUP", "")[:32]
PIN = re.compile(r"[0-9a-f]{64}")
CODE = re.compile(r"WD1_[A-Za-z0-9_-]{60,4000}")
SENDING, VALID = 60, 900     # seconds: between the steps above, and to answer the invitation
PEOPLE, WAITING, OUT = 100, 8, 20
AGAIN, SLEPT = 30, 20        # seconds: between two announcements, and a gap that means that the computer slept
CHECK, RETRY, CLOSING = 5, 30, 5   # seconds: between two looks at name and network, after a failure, and to end at closing
ASKS, ASK_TIME = 5, 300     # invitations from one address in this many seconds
REPLY = 16 * 1024


def line(value, most=32):
    """A name from somewhere else, safe to show: one line, nothing invisible. None if it is not usable."""
    if not isinstance(value, str) or len(value) > 4 * most:
        return None
    value = " ".join(value.split())
    return value if 0 < len(value) <= most and value.isprintable() else None


def alike(name):
    """The same for names that are easy to mix up: asha, Asha and asha2."""
    plain = unicodedata.normalize("NFKC", name).casefold()
    return "".join(c for c in plain if unicodedata.category(c)[0] in "LM") or plain     # letters, and vowel signs as in Hindi


def transcript(asker, asked, first, second, name, device):
    digest = hashlib.sha256(b"WDN1")
    for part in (asker, asked, first, second, name, device):
        raw = part.encode()
        digest.update(len(raw).to_bytes(4, "big") + raw)
    return digest.digest()


def commitment(nonce):
    return hashlib.sha256(b"commit" + nonce.encode()).hexdigest()


class Identity:
    def __init__(self, folder):
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        self.path, self.pin = identity(folder)
        data = Path(self.path).read_bytes()
        self.key = serialization.load_pem_private_key(data, None)
        self.der = x509.load_pem_x509_certificate(data).public_bytes(serialization.Encoding.DER)

    def sign(self, script):
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec

        return self.key.sign(b"sign" + script, ec.ECDSA(hashes.SHA256()))


def signed(der, script, signature):
    from cryptography import x509
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec

    try:
        key = x509.load_der_x509_certificate(der).public_key()
        if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
            return False
        key.verify(signature, b"sign" + script, ec.ECDSA(hashes.SHA256()))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False
    except Exception:  # a certificate made to break the reader
        log.warning("An unreadable certificate was refused")
        return False


# --- Finding ---

class Ad:
    """What tells the network that this person can be found."""

    def __init__(self, service, ips, port, about):
        from zeroconf import IPVersion, ServiceInfo, Zeroconf

        self.zc = Zeroconf(interfaces=ips, ip_version=IPVersion.V4Only)
        self.info = ServiceInfo(SERVICE, f"{service}.{SERVICE}", addresses=[socket.inet_aton(ip) for ip in ips],
                                port=port, properties=about, server=f"{service}.local.")
        try:
            self.zc.register_service(self.info)
        except Exception:
            self.zc.close()
            raise

    def again(self):
        self.zc.update_service(self.info)

    def close(self):
        self.zc.close()


def advertise(service, ips, port, about):
    return Ad(service, ips, port, about)


class Announcing:
    """One announcement that is being made in a thread. If nobody waits for it any more (WingsDesk closes and it took
    too long), it is withdrawn as soon as it is there, so it never stays on the network."""

    def __init__(self, *about):
        self.about, self.lock, self.ad, self.off = about, threading.Lock(), None, False

    def make(self):
        ad = advertise(*self.about)
        with self.lock:
            if not self.off:
                self.ad = ad
                return ad
        ad.close()

    def drop(self):
        with self.lock:
            self.off, ad = True, self.ad
        if ad:  # made, but the answer came too late
            threading.Thread(target=ad.close, name="nearby-close", daemon=True).start()


def browse(finder):
    """Runs in its own thread while somebody looks at the list."""
    from zeroconf import IPVersion, ServiceBrowser, ServiceStateChange, Zeroconf

    ips = network.interfaces()
    if not ips:
        return
    changes, looked = deque(maxlen=500), time.monotonic()
    unanswered = {}  # service -> (when to ask again, the pause after that)
    with Zeroconf(interfaces=ips, ip_version=IPVersion.V4Only) as zc:
        ServiceBrowser(zc, SERVICE, handlers=[lambda zeroconf, service_type, name, state_change: changes.append((name, state_change))])
        while finder.wanted():
            if time.monotonic() - looked > 3:
                if network.interfaces() != ips:
                    return      # another network, other people: the finder starts again
                looked = time.monotonic()
            if changes:
                name, change = changes.popleft()
                if change is ServiceStateChange.Removed:
                    unanswered.pop(name, None)
                    finder.gone(name)
                    continue
                pause = 1
            else:
                name, (when, pause) = min(unanswered.items(), key=lambda one: one[1][0], default=(None, (0, 0)))
                if not name or time.monotonic() < when:
                    time.sleep(.2)
                    continue
            info = zc.get_service_info(SERVICE, name, timeout=1500)
            if info:
                unanswered.pop(name, None)
                finder.seen(name, info.properties, info.parsed_addresses(), info.port)
            elif name in unanswered or len(unanswered) < PEOPLE:
                # Wi-Fi loses such answers. Nobody tells a second time that this person is there, so it is asked again.
                unanswered[name] = time.monotonic() + pause, min(pause * 2, 15)


class Finder:
    LOOK = 15

    def __init__(self):
        self.lock = threading.Lock()
        self.rows, self.until, self.thread = {}, 0, None

    def wanted(self):
        return time.monotonic() < self.until

    def look(self):
        with self.lock:
            self.until = time.monotonic() + self.LOOK
            if self.thread and self.thread.is_alive():
                return
            self.rows = {}
            self.thread = threading.Thread(target=self._run, name="nearby", daemon=True)
            self.thread.start()

    def _run(self):
        while self.wanted():
            try:
                browse(self)
            except Exception:
                log.warning("Looking for people on the network failed", exc_info=True)
            with self.lock:
                self.rows = {}      # of another network, or nobody looks any more
            if self.wanted():
                time.sleep(1)

    def seen(self, service, about, addresses, port):
        def text(key):
            try:
                return (about.get(key) or b"").decode()
            except (UnicodeDecodeError, AttributeError):
                return ""
        pin, name = text(b"k"), line(text(b"n"))
        routes = []
        for ip in addresses[:8]:
            try:
                routes.append(network.Direct(ip, port))
            except ValueError:
                continue
        with self.lock:
            if text(b"v") != "1" or text(b"g") != GROUP or not PIN.fullmatch(pin) or not name or not routes:
                self.rows.pop(service, None)
            elif service in self.rows or len(self.rows) < PEOPLE:
                self.rows[service] = dict(id=pin, name=name, device=line(text(b"d"), 40) or "", routes=routes[:3])

    def gone(self, service):
        with self.lock:
            self.rows.pop(service, None)

    def people(self):
        """One entry for each certificate. Several services may claim the same one; the connection shows which is right."""
        found = {}
        with self.lock:
            for row in self.rows.values():
                if row["id"] in found:
                    found[row["id"]]["routes"] = (found[row["id"]]["routes"] + row["routes"])[:6]
                else:
                    found[row["id"]] = dict(row)
        return found


# --- What the other side may ask ---

class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Ask(Strict):
    cert: str = Field(max_length=4096)
    name: str = Field(max_length=128)
    device: str = Field(default="", max_length=160)
    commit: str = Field(pattern=r"^[0-9a-f]{64}$")


class Entry(Strict):
    id: str = Field(pattern=r"^[0-9a-f]{32}$")


class Reveal(Entry):
    nonce: str = Field(pattern=r"^[0-9a-f]{64}$")
    signature: str = Field(max_length=256)
    known: bool     # whether the inviter knows this device; kept for older versions, which compared a number otherwise


class Send(Entry):
    channel: str = Field(pattern=rf"^{channel_name.PATTERN}$")
    code: str = Field(pattern=r"^WD1_[A-Za-z0-9_-]{60,4000}$")


def near_app(near):
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)

    @app.middleware("http")
    async def private(request, next_handler):
        source = request.client.host if request.client else ""
        if (not network.private(source) or request.url.scheme != "https" or "origin" in request.headers
                or request.headers.get("host") not in near.hosts):
            return JSONResponse({"detail": "Private network required"}, status_code=403)
        length = request.headers.get("content-length", "")
        if (request.method != "POST" or "transfer-encoding" in request.headers or not length.isascii()
                or not length.isdecimal() or len(length) > 6 or int(length) > 10_000):
            return JSONResponse({"detail": "Invalid request"}, status_code=413)
        if not near.allow(("any", source), 240, 60):
            return JSONResponse({"detail": "Too many requests"}, status_code=429)
        response = await next_handler(request)
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    from fastapi import Request

    @app.post("/ask")
    async def ask(request: Request, data: Ask):
        return near.asked(request.client.host, data)

    @app.post("/reveal")
    async def reveal(data: Reveal):
        return near.revealed(data)

    @app.post("/send")
    async def send(data: Send):
        return near.sent(data)

    @app.post("/state")
    async def state(data: Entry):
        row = near.incoming.get(data.id)
        if not row:
            raise HTTPException(404, "Unavailable")
        return {"state": row["state"]}

    @app.post("/cancel")
    async def cancel(data: Entry):
        if near.incoming.pop(data.id, None):
            near.changed()
        return {"ok": True}

    return app


class Peer:
    """The connection to one person's device. It trusts only the certificate that was picked in the list."""

    def __init__(self, routes, pin):
        self.routes, self.pin, self.client = routes, pin, None

    async def open(self):
        for route in self.routes:
            try:
                context = await asyncio.to_thread(network.pinned_context, route, self.pin)
            except (OSError, ValueError, ssl.SSLError, httpx.TransportError):
                continue
            self.client = httpx.AsyncClient(base_url=route.origin, timeout=10,
                                            transport=httpx.AsyncHTTPTransport(verify=context, trust_env=False))
            return
        raise SharedError(502, "This person can’t be reached now. Their WingsDesk may be closed, or the network keeps computers apart.")

    async def call(self, path, **body):
        async with self.client.stream("POST", path, json=body) as reply:
            raw = b""
            async for part in reply.aiter_bytes():
                raw += part
                if len(raw) > REPLY:
                    raise ValueError("Reply too large")
            if reply.status_code != 200:
                raise httpx.HTTPStatusError("Refused", request=reply.request, response=reply)
            answer = json.loads(raw)
            if not isinstance(answer, dict):
                raise ValueError("Invalid reply")
            return answer

    async def close(self):
        if self.client:
            await self.client.aclose()


class Nearby:
    """`username()`: the owner's name. `invite(channel, agents)`: a one-time code as {"invite", "id"}.
    `uses(id)`: how often it still works, None when it is gone. `cancel(channel, id)`. `join(code, name, agents)`.
    `check(code, name)`: whether that name is free in the channel. `members(channel)`: {member id: name} without the owner.
    `joined(code)`: the member who used that code."""

    def __init__(self, folder, username, invite, uses, cancel, join, check, changed=lambda: None, visible=True,
                 members=lambda channel: {}, joined=lambda code: None):
        self.folder, self.username = Path(folder), username
        self.make_invite, self.uses, self.cancel_invite, self.join_channel, self.check_name = invite, uses, cancel, join, check
        self.changed = changed
        self.members, self.joined = members, joined
        self.finder = Finder()
        self.incoming, self.outgoing, self.hits = {}, {}, {}
        self.visibility_request, self.closing = 0, False
        self.wake, self.idle = asyncio.Event(), asyncio.Event()
        self.me = self.server = self.task = self.ad = self.watch = None
        self.hosts, self.shown, self.problem = set(), None, None
        # `open`: one-time codes that are out, code -> channel. After a crash nobody follows them, so they are ended at the next start.
        self.saved = dict(visible=visible, device="", known={}, blocked={}, open={})
        self.read()

    # --- What is kept ---

    def read(self):
        try:
            raw = json.loads((self.folder / "nearby.json").read_text("utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError, RecursionError):
            raw = None
        if not isinstance(raw, dict):
            # Perhaps they had turned it off, so nobody finds them until they say so again.
            log.warning("The list of known devices can't be read. Nobody in it is known any more.")
            self.saved["visible"] = False
            return
        if type(raw.get("visible")) is bool:
            self.saved["visible"] = raw["visible"]
        self.saved["device"] = line(raw.get("device"), 40) or ""
        codes = raw.get("open")
        self.saved["open"] = {k: v for k, v in codes.items() if isinstance(v, str)} if isinstance(codes, dict) else {}
        for kind in ("known", "blocked"):
            rows = raw.get(kind)
            for pin, row in (rows.items() if isinstance(rows, dict) else ()):
                if PIN.fullmatch(pin) and isinstance(row, dict) and (name := line(row.get("name"))):
                    self.saved[kind][pin] = dict(name=name, device=line(row.get("device"), 40) or "")
                    ids = row.get("members")
                    if kind == "known" and isinstance(ids, list):
                        self.saved[kind][pin]["members"] = [i for i in ids if isinstance(i, str)][-PEOPLE:]

    def write(self):
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=self.folder)   # readable by the owner only
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(self.saved, out)
            os.replace(temp, self.folder / "nearby.json")
        finally:
            Path(temp).unlink(missing_ok=True)

    def save(self, otherwise=None):
        """What was decided holds at once. `otherwise` says to the owner what a disk that can't be written means."""
        try:
            self.write()
        except OSError as exc:
            log.warning("The list of devices could not be saved: %s", type(exc).__name__)
            if otherwise:
                self.changed()
                raise SharedError(503, otherwise) from exc

    def remember(self, pin, name, device, member=None):
        """`member`: who they are in the channel they joined. They have another id in every channel."""
        ids = self.saved["known"].get(pin, {}).get("members", [])
        self.saved["known"][pin] = dict(name=name, device=device, members=(ids + [member] if member else ids)[-PEOPLE:])
        self.saved["blocked"].pop(pin, None)
        self.save()     # if it fails, the device is only new again after a restart

    def allow(self, key, most, seconds):
        now = time.monotonic()
        if len(self.hits) > 2048:
            self.hits = {k: v for k, v in self.hits.items() if v and v[-1] > now - ASK_TIME}
            if len(self.hits) > 2048:
                return False
        hits = self.hits.setdefault(key, deque())
        while hits and hits[0] <= now - seconds:
            hits.popleft()
        if len(hits) >= most:
            return False
        hits.append(now)
        return True

    def about(self, pin, name, device):
        """A known device keeps the name it had when it joined. `changed`: a known name, another device."""
        if known := self.saved["known"].get(pin):
            return dict(id=pin, name=known["name"], device=known["device"], known=True, changed=False)
        return dict(id=pin, name=name, device=device, known=False, changed=self.is_known(name))

    def is_known(self, name):
        return any(k["name"].casefold() == name.casefold() for k in self.saved["known"].values())

    def standing(self, person, channel):
        """"member": this device's person is in the channel. "name": a member has the same name, so it may be them. Or None."""
        names = self.members(channel) if isinstance(channel, str) else {}
        known = self.saved["known"].get(person["id"], {})
        if any(i in names for i in known.get("members", [])):
            return "member"
        same = any(n.casefold() == person["name"].casefold() for n in names.values())
        # Known from before the ids were kept (20 Dec 2026): then the name has to do.
        return None if not same else "member" if known and "members" not in known else "name"

    def unsure(self, person):
        """Why the name may not say who this is: "similar", "changed" (the name joined from another device before), or None."""
        mine = self.me.pin if self.me else None
        if any(alike(p["name"]) == alike(person["name"]) and p["id"] not in (person["id"], mine)
               and p["id"] not in self.saved["blocked"] for p in self.finder.people().values()):
            return "similar"
        return "changed" if person["changed"] else None

    def own_name(self):
        name = line(self.username() or "")
        if not name or name.casefold() in ("user", "host"):
            raise SharedError(409, "Choose your username first. Then teammates can find you.", reason="name")
        return name

    async def identity(self):
        if not self.me:
            try:
                self.me = await asyncio.to_thread(Identity, self.folder)
            except Damaged as exc:
                raise SharedError(503, f"The security file {exc} is damaged. Move it away and try again. "
                                       "People you invited before are new to you then.") from exc
            except (OSError, ImportError) as exc:
                raise SharedError(503, "This computer can’t prepare secure invitations. Check the free disk space.") from exc
        return self.me

    # --- Being found ---

    async def start(self):
        self.closing = False
        if self.saved["open"] and not self.outgoing:
            for code, channel in list(self.saved["open"].items()):
                self.end_code(code, channel)
            self.save()
        self.wanted()

    def wanted(self):
        """The network follows what was asked last, in the background. One worker opens and closes the port and the
        announcement, so no request waits for the network or for a lock, and quick changes of mind end in the last one."""
        self.idle.clear()
        self.wake.set()
        if self.saved["visible"] and not self.closing and (not self.watch or self.watch.done()):
            self.watch = asyncio.create_task(self.keep_visible())

    async def settled(self):
        """Until the network shows what was asked last: for closing, and for tests."""
        while (watch := self.watch) and not self.idle.is_set():
            idle = asyncio.ensure_future(self.idle.wait())
            try:
                await asyncio.wait({watch, idle}, return_when=asyncio.FIRST_COMPLETED)
            finally:
                idle.cancel()
            if watch.done() and self.watch is watch:   # it failed: the next request starts another
                self.watch = None

    async def keep_visible(self):
        told, last, previous_wait = time.monotonic(), time.time(), 0
        while True:
            self.wake.clear()
            if not self.saved["visible"] or self.closing:
                try:
                    await self.stop()
                except Exception:   # the announcement could not be withdrawn: it ends when its time runs out
                    log.warning("Hiding on the network failed", exc_info=True)
                if self.saved["visible"] and not self.closing:
                    continue    # turned on again while it closed
                # Nothing to wait for between this test and the end: a request that turns it on starts the next worker.
                self.watch, changed, self.problem = None, self.problem is not None, None
                if changed:
                    self.changed()
                return
            problem, wait = None, CHECK
            try:
                # Include sleep during network calls, even when a wake request skips the wait.
                now = time.time()
                elapsed = now - last
                last, expected = now, previous_wait
                previous_wait = 0
                if elapsed > SLEPT + expected:  # the network has forgotten this computer, and the sockets may be dead
                    await self.stop()
                ad = self.ad
                await self.ensure()
                if self.ad is not ad:
                    told = time.monotonic()
                elif ad and time.monotonic() - told >= AGAIN:
                    # The first announcement may have been lost: Wi-Fi was not ready, or a Mac was still asking its
                    # user whether WingsDesk may use the local network.
                    told = time.monotonic()
                    await asyncio.to_thread(ad.again)
            except SharedError as exc:
                problem = str(exc)
                await self.stop()   # no name any more, or no network
            except Exception:
                problem, wait = "Teammates can’t find you at the moment. WingsDesk keeps trying.", RETRY
                if problem != self.problem:     # once, not at every try
                    log.warning("Being found on the network is not possible now. Retrying.", exc_info=True)
            if self.wake.is_set():
                continue    # asked for something else meanwhile: that first
            if problem != self.problem:
                self.problem = problem
                self.changed()
            self.tidy()
            previous_wait = wait
            self.idle.set()
            try:
                await asyncio.wait_for(self.wake.wait(), wait)
            except TimeoutError:
                pass

    async def ensure(self):
        from wingsdesk.sharing.host import Listener

        name, ips = self.own_name(), await asyncio.to_thread(network.interfaces)
        shown = (name, self.saved["device"], tuple(sorted(ips)))
        if self.task and not self.task.done() and self.shown == shown:
            return
        await self.stop()
        if not ips:
            raise SharedError(503, "This computer is not in a private network now, so nobody can find you.")
        me, sockets = await self.identity(), []
        try:
            sock, port = free(ips[0], 8340)
            sockets.append(sock)
            for ip in ips[1:]:
                extra = socket.socket()
                try:
                    if not hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                        extra.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    extra.bind((ip, port))
                    extra.listen()
                    sockets.append(extra)
                except OSError:
                    extra.close()
            used = [s.getsockname()[0] for s in sockets]
            self.hosts = {f"{ip}:{port}" for ip in used}
            config = uvicorn.Config(near_app(self), http=GuestProtocol, limit_concurrency=64, ssl_certfile=me.path,
                                    ssl_keyfile=me.path, proxy_headers=False, ws="none", lifespan="off", access_log=False,
                                    log_config=None, timeout_graceful_shutdown=2, timeout_keep_alive=30)
            config.load()
            self.server = Listener(config)
            self.task = self.server.run_on(sockets)
            while not self.server.started:
                if self.task.done():
                    raise OSError("Listener stopped")
                await asyncio.sleep(.01)
            if self.wake.is_set():
                return  # turned off, or another name, while the port opened: nothing is announced for that
            about = {"v": "1", "n": name, "d": self.saved["device"], "k": me.pin, **({"g": GROUP} if GROUP else {})}
            job = Announcing(secrets.token_hex(8), used, port, about)
            try:
                self.ad = await asyncio.to_thread(job.make)
            except asyncio.CancelledError:
                job.drop()
                raise
        except BaseException:
            await self.stop()   # first: a listener that is running closes its sockets itself
            for sock in sockets:
                sock.close()
            raise
        self.shown = shown

    async def stop(self):
        ad, task, server, self.ad, self.task, self.shown = self.ad, self.task, self.server, None, None, None
        self.hosts = set()
        try:
            if ad:
                await asyncio.to_thread(ad.close)
        finally:
            if task:
                await server.stop(task)

    async def settings(self, visible=None, device=None):
        if visible is not None and type(visible) is not bool or device is not None and not isinstance(device, str):
            raise SharedError(422, "Invalid request")
        if device and device.strip() and not line(device, 40):
            raise SharedError(422, "Use at most 40 letters, numbers or spaces for the device name.")
        # A slow first identity must never override a later decision to hide.
        if visible is not None:
            self.visibility_request += 1
        request = self.visibility_request
        if visible:
            self.own_name()
            await self.identity()
        if visible is not None and request != self.visibility_request:
            return self.state()
        return self.apply_settings(visible, device)

    def apply_settings(self, visible, device):
        """Kept and answered at once; the network follows in the background (`wanted`)."""
        before = self.saved["visible"], self.saved["device"]
        if device is not None:
            self.saved["device"] = line(device, 40) or ""
        if visible is not None:
            self.saved["visible"] = visible
        if visible is False:
            self.hide()   # first of all, whether or not it can be saved
            self.save("Nobody can find you now, but this could not be saved. After a restart you may be visible again. Check the free disk space.")
            self.changed()
            return self.state()
        try:
            self.write()
        except OSError:
            self.saved["visible"], self.saved["device"] = before
            raise
        if self.saved["visible"]:
            self.wanted()   # at once, not at the next look: the page shows whether it worked
        self.changed()
        return self.state()

    def hide(self, forget=True):
        self.problem = None
        self.wanted()
        if forget:  # an invitation that is already here can still be answered
            self.incoming = {k: r for k, r in self.incoming.items() if r["state"] != "waiting"}

    async def close(self):
        self.closing = True
        self.wanted()
        if watch := self.watch:
            # An announcement that has begun ends first, or it would stay on the network.
            done, _ = await asyncio.wait({watch}, timeout=CLOSING)
            if not done:
                log.warning("The announcement on the network did not end in time.")
                watch.cancel()
                await asyncio.gather(watch, return_exceptions=True)
            self.watch = None
        await self.stop()
        from wingsdesk.sharing.host import end_lingering
        await end_lingering()
        self.finder.until = 0

        async def end(row):
            if row["watch"]:
                row["watch"].cancel()
                await asyncio.gather(row["watch"], return_exceptions=True)
            if row["state"] in ("sent", "sending"):
                self.withdraw(row)
                try:
                    await asyncio.wait_for(row["peer"].call("/cancel", id=row["theirs"]), 1)
                except (httpx.HTTPError, ValueError, TimeoutError):
                    pass
            await row["peer"].close()
        rows, self.outgoing = list(self.outgoing.values()), {}
        await asyncio.gather(*(end(row) for row in rows), return_exceptions=True)

    # --- Somebody invites the owner of this computer ---

    def tidy(self):
        now, before = time.time(), len(self.incoming)
        self.incoming = {k: r for k, r in self.incoming.items() if r["expires_at"] > now}
        if len(self.incoming) != before:
            self.changed()

    def asked(self, source, data):
        self.tidy()
        if not self.allow(("ask", source), ASKS, ASK_TIME):
            raise HTTPException(429, "Too many invitations")
        name, device = line(data.name), line(data.device, 40) or ""
        try:
            der = base64.b64decode(data.cert, validate=True)
        except ValueError:
            der = b""
        if not name or not der:
            raise HTTPException(422, "Invalid request")
        open_rows = [r for r in self.incoming.values() if r["state"] in ("asked", "waiting", "ready")]
        if len(open_rows) >= WAITING:
            raise HTTPException(429, "Too many invitations")
        key, mine = secrets.token_hex(16), secrets.token_hex(32)
        self.incoming[key] = dict(id=key, pin=hashlib.sha256(der).hexdigest(), der=der, name=name, device=device, commit=data.commit,
                                  nonce=mine, state="asked", channel=None, code=None, expires_at=int(time.time()) + 30)
        return dict(id=key, nonce=mine)

    def revealed(self, data):
        self.tidy()
        row = self.incoming.get(data.id)
        if not row or row["state"] != "asked":
            raise HTTPException(404, "Unavailable")
        script = transcript(row["pin"], self.me.pin, data.nonce, row["nonce"], row["name"], row["device"])
        try:
            signature = base64.b64decode(data.signature, validate=True)
        except ValueError:
            signature = b""
        if not hmac.compare_digest(commitment(data.nonce), row["commit"]) or not signed(row["der"], script, signature):
            del self.incoming[data.id]
            raise HTTPException(403, "Not verified")
        if row["pin"] in self.saved["blocked"]:     # the same answer as "Not now"
            row["state"] = "declined"
            return dict(known=False)
        # A second try replaces the first: one card for each device. An invitation that has arrived stays.
        for key in [k for k, r in self.incoming.items() if r["pin"] == row["pin"] and r["state"] == "waiting"]:
            del self.incoming[key]
        known = data.known and row["pin"] in self.saved["known"]
        row.update(state="waiting", expires_at=int(time.time()) + SENDING)
        return dict(known=known)

    def sent(self, data):
        self.tidy()
        row = self.incoming.get(data.id)
        if row and row["state"] == "declined":
            return dict(ok=True)
        if not row or row["state"] != "waiting":
            raise HTTPException(404, "Unavailable")
        row.update(state="ready", channel=data.channel, code=data.code, expires_at=int(time.time()) + VALID)
        self.changed()
        return dict(ok=True)

    def waiting(self, key, *states):
        self.tidy()
        row = self.incoming.get(key) if isinstance(key, str) else None
        if not row or row["state"] not in states:
            raise SharedError(410, "This invitation is no longer open. Ask for a new one.")
        return row

    async def name(self, key, name):
        return await self.check_name(self.waiting(key, "ready")["code"], name)

    async def join(self, key, name, agents=None):
        row = self.waiting(key, "ready")
        row["state"] = "joining"    # a second click must not use the one-time code again
        try:
            result = await self.join_channel(row["code"], name, agents)
        except SharedError as exc:
            if exc.status == 410:
                self.incoming.pop(key, None)
            else:
                row["state"] = "ready"
            self.changed()
            raise
        except BaseException:
            row["state"] = "ready"
            raise
        row.update(state="joined", code=None)
        if row["pin"] not in self.saved["known"]:
            self.remember(row["pin"], row["name"], row["device"])
        self.changed()
        return result

    def decline(self, key, block=False):
        row = self.waiting(key, "ready")
        row.update(state="declined", code=None)
        if block:
            self.saved["known"].pop(row["pin"], None)
            self.saved["blocked"][row["pin"]] = dict(name=row["name"], device=row["device"])
            self.save("This device is blocked now, but that could not be saved. After a restart it may invite you again. Check the free disk space.")
        self.changed()
        return self.state()

    # --- The owner of this computer invites somebody ---

    def people(self, channel=None):
        if not network.interfaces():
            return dict(people=[], problem="Connect to a private network to find people.")
        self.finder.look()
        mine = self.me.pin if self.me else None
        rows = [dict(about, unsure=self.unsure(about), standing=self.standing(about, channel)) for p in self.finder.people().values()
                if p["id"] != mine and p["id"] not in self.saved["blocked"] for about in [self.about(p["id"], p["name"], p["device"])]]
        return dict(people=sorted(rows, key=lambda r: (not r["known"], r["name"].casefold(), r["device"], r["id"])),
                    problem=None)

    async def invite(self, person, channel, agents=None):
        if not isinstance(channel, str) or not channel_name.JOINABLE.fullmatch(channel):
            raise SharedError(422, "This channel can’t be shared.")
        name, me = self.own_name(), await self.identity()
        found = self.finder.people().get(person) if isinstance(person, str) else None
        if not found or found["id"] == me.pin:
            raise SharedError(404, "This person is no longer in the list. Search again.")
        about = self.about(person, found["name"], found["device"])
        if self.standing(about, channel) == "member":
            raise SharedError(409, f"{about['name']} is already in #{channel}.", reason="member")
        for key in [k for k, r in self.outgoing.items() if r["state"] not in ("sending", "sent")]:
            if len(self.outgoing) >= OUT:
                del self.outgoing[key]
        if len(self.outgoing) >= OUT:
            raise SharedError(409, "Many invitations are open. Cancel one first.")
        if any(r["person"]["id"] == person and r["channel"] == channel and r["state"] in ("sending", "sent") for r in self.outgoing.values()):
            raise SharedError(409, "You have already invited this person. Wait for the answer, or cancel it first.")
        device, nonce, peer = self.saved["device"], secrets.token_hex(32), Peer(found["routes"], person)
        key = secrets.token_hex(16)
        row = self.outgoing[key] = dict(id=key, person=about, channel=channel, agents=agents,
                                        state="sending", expires_at=int(time.time()) + SENDING, peer=peer, theirs=None, code=None, watch=None, member=None)
        try:
            await peer.open()
            answer = await peer.call("/ask", cert=base64.b64encode(me.der).decode(), name=name, device=device, commit=commitment(nonce))
            theirs, other = answer.get("id"), answer.get("nonce")
            if not isinstance(theirs, str) or not re.fullmatch(r"[0-9a-f]{32}", theirs) or not isinstance(other, str) or not PIN.fullmatch(other):
                raise ValueError("Invalid reply")
            script = transcript(me.pin, person, nonce, other, name, device)
            await peer.call("/reveal", id=theirs, nonce=nonce, signature=base64.b64encode(me.sign(script)).decode(),
                                     known=row["person"]["known"])
            row["theirs"] = theirs
            await self.deliver(row)
        except BaseException as exc:
            self.outgoing.pop(key, None)
            await peer.close()
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429:
                raise SharedError(429, "This person has many invitations open. Try again in a few minutes.") from None
            if isinstance(exc, (httpx.HTTPError, ValueError)):
                raise SharedError(502, "The invitation could not be sent. Search again and try once more.") from None
            raise
        row["watch"] = asyncio.create_task(self.follow(row))
        self.changed()
        return self.public_out(row)

    async def deliver(self, row):
        made = await self.make_invite(row["channel"], row["agents"])
        row["code"] = made["id"]
        if self.outgoing.get(row["id"]) is not row:     # cancelled while the code was being made
            self.withdraw(row)
            raise SharedError(410, "This invitation is no longer open.")
        self.saved["open"][row["code"]] = row["channel"]
        self.save()
        try:
            await row["peer"].call("/send", id=row["theirs"], channel=row["channel"], code=made["invite"])
        except BaseException:
            self.withdraw(row)
            raise
        row.update(state="sent", expires_at=int(time.time()) + VALID)

    def withdraw(self, row):
        """The code of an invitation that nobody will use any more must not stay open."""
        code, row["code"] = row["code"], None
        if code:
            self.end_code(code, row["channel"])
            self.save()

    def end_code(self, code, channel):
        try:
            self.cancel_invite(channel, code)
        except HTTPException:
            pass    # used up, expired or cancelled by hand
        except SharedError:
            return  # the channels are closed already: at the next start
        self.saved["open"].pop(code, None)

    def own(self, key, *states):
        row = self.outgoing.get(key) if isinstance(key, str) else None
        if not row or states and row["state"] not in states:
            raise SharedError(410, "This invitation is no longer open.")
        return row

    async def cancel(self, key):
        row = self.outgoing.pop(key, None) if isinstance(key, str) else None
        if row:
            if row["watch"]:
                row["watch"].cancel()
            if row["state"] in ("sent", "sending"):
                self.withdraw(row)
                try:
                    await row["peer"].call("/cancel", id=row["theirs"])
                except (httpx.HTTPError, ValueError):
                    pass    # their card ends by itself, and the code no longer works
            await row["peer"].close()
            self.changed()
        return self.state()

    async def follow(self, row):
        """Whether they joined is known here: their one-time code is used up. Only a refusal has to be asked for."""
        while row["state"] == "sent":
            await asyncio.sleep(2)
            if row["code"] and self.uses(row["code"]) == 0:
                row["state"] = "joined"
            elif time.time() >= row["expires_at"]:
                row["state"] = "expired"
            else:
                try:
                    answer = await row["peer"].call("/state", id=row["theirs"])
                    if answer.get("state") == "declined" and row["state"] == "sent":
                        row["state"] = "declined"
                except httpx.HTTPStatusError as exc:
                    # Their app was restarted and the card is gone. Unless they joined just before.
                    if exc.response.status_code == 404 and row["state"] == "sent":
                        row["state"] = "joined" if row["code"] and self.uses(row["code"]) == 0 else "failed"
                except (httpx.HTTPError, ValueError):
                    pass    # away for a moment: the invitation ends by its own time
        if row["state"] == "joined":
            row["member"] = self.joined(row["code"])
            self.remember(row["person"]["id"], row["person"]["name"], row["person"]["device"], row["member"])
        self.withdraw(row)
        await row["peer"].close()
        self.changed()

    # --- For the page ---

    def public_out(self, row):
        return {k: row[k] for k in ("id", "person", "channel", "state", "expires_at")}

    def public_in(self, row):
        about = self.about(row["pin"], row["name"], row["device"])
        about.pop("id")
        return dict(id=row["id"], **about,
                    channel=row["channel"], state="ready" if row["state"] == "joining" else row["state"], expires_at=row["expires_at"])

    def state(self):
        self.tidy()
        name = line(self.username() or "")
        return dict(visible=self.saved["visible"], name=name, device=self.saved["device"], problem=self.problem,
                    incoming=[self.public_in(r) for r in self.incoming.values() if r["state"] in ("ready", "joining")],
                    outgoing=[self.public_out(r) for r in self.outgoing.values() if r["state"] != "sending"
                              and not (r["state"] == "joined" and r["member"] not in self.members(r["channel"]))],     # they left again
                    known=[dict(id=k, name=r["name"], device=r["device"]) for k, r in self.saved["known"].items()],
                    blocked=[dict(id=k, **r) for k, r in self.saved["blocked"].items()])

    def drop(self, kind, key):
        if not isinstance(key, str) or self.saved[kind].pop(key, None) is None:
            raise SharedError(404, "This entry is already gone.")
        self.save("This is done, but it could not be saved. After a restart the entry may be back. Check the free disk space.")
        self.changed()
        return self.state()
