"""Private-interface TLS listener for the guest API only."""

import asyncio
from collections import deque
from datetime import datetime, timedelta, timezone
import errno
import hashlib
import logging
import os
from pathlib import Path
import tempfile
import threading
from uvicorn.protocols.http.h11_impl import H11Protocol
import secrets
import socket
import time

from fastapi import HTTPException
import uvicorn

from wingsdesk.sharing import network
from wingsdesk.sharing.safe_db import make_tables

# Members keep two long polls open each (/sync and /quick, guest.py) and send on a third now and then. An idle TLS connection
# costs about 100 KB here (measured with 236 members: +23 MB), so room for 1,000 members costs some 250 MB only while they
# are connected. Beyond this the listener answers 503 (uvicorn's limit_concurrency).
MEMBERS = 1000
CONNECTIONS = 2 * MEMBERS + 560
# One address is one device on a private network; more than this from one of them is abuse. Tests set it higher.
PER_ADDRESS = int(os.environ.get("WINGSDESK_LAN_PER_ADDRESS") or 256)


def room_for_connections(needed=CONNECTIONS + 512):
    """Each connection is an open file: a soft limit of 1024 (the usual desktop default) would end the listener first."""
    try:
        import resource
    except ImportError:  # Windows has no such limit for sockets
        return None
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != resource.RLIM_INFINITY and soft < needed:
        new = needed if hard == resource.RLIM_INFINITY else min(needed, hard)
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (new, hard))
        except (ValueError, OSError):
            return soft
        return new
    return soft


CLOSING = 5  # seconds that closing waits for an announcement on the network to end
TELL = 730 * 86400  # seconds that a member who is away can still hear that a channel was deleted: people are gone for a year

log = logging.getLogger(__name__)


class Damaged(ValueError):
    """channel.pem can't be used. Members know this computer by it, so it is never replaced without asking."""


def identity(folder):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID

    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / "channel.pem"
    if not path.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "WingsDesk channel")])
        now = datetime.now(timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256())
        )
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
            temp = out.name
            out.write(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
            out.write(cert.public_bytes(serialization.Encoding.PEM))
            out.flush()
            os.fsync(out.fileno())
        try:
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    data = path.read_bytes()
    try:
        cert = x509.load_pem_x509_certificate(data)
        if serialization.load_pem_private_key(data, None).public_key() != cert.public_key():
            raise ValueError("key and certificate don't match")
    except (ValueError, TypeError) as exc:
        raise Damaged(str(path)) from exc
    return str(path), cert.fingerprint(hashes.SHA256()).hex()


class GuestProtocol(H11Protocol):
    """Reject excess connections before dispatching HTTP requests."""

    def shutdown(self):
        # An idle TLS peer may never acknowledge close_notify after a route change.
        # Give it a grace period without interrupting a response in progress.
        idle = self.cycle is None or self.cycle.response_complete
        super().shutdown()
        if idle and not self.transport.get_write_buffer_size():
            asyncio.get_running_loop().call_later(0.5, self._finish_idle_shutdown)

    def _finish_idle_shutdown(self):
        if self in self.connections and self.transport.is_closing():
            self.transport.abort()

    def connection_made(self, transport):
        super().connection_made(transport)
        if (
            not self.client
            or not network.private(self.client[0])
            or sum(1 for c in self.connections if c.client and c.client[0] == self.client[0]) > PER_ADDRESS
        ):
            transport.abort()


class Announcing:
    """One announcement that is being made in a thread. If nobody waits for it any more (WingsDesk closes and it took
    too long), it is withdrawn as soon as it is there, so it never stays on the network."""

    def __init__(self, *about):
        self.about, self.lock, self.zc, self.off = about, threading.Lock(), None, False

    def make(self):
        zc = advertise(*self.about)
        with self.lock:
            if not self.off:
                self.zc = zc
                return zc
        if zc:
            zc.close()

    def drop(self):
        with self.lock:
            self.off, zc = True, self.zc
        if zc:  # made, but the answer came too late
            threading.Thread(target=zc.close, name="lan-close", daemon=True).start()


def advertise(service, ips, port):
    from zeroconf import Zeroconf, ServiceInfo, IPVersion

    zc = Zeroconf(interfaces=ips, ip_version=IPVersion.V4Only)
    try:
        zc.register_service(
            ServiceInfo(
                network.SERVICE,
                service + "." + network.SERVICE,
                addresses=[socket.inet_aton(ip) for ip in ips],
                port=port,
                server=service + ".local.",
            )
        )
        return zc
    except Exception:
        zc.close()
        raise


def free(address, taken):
    """Another port, for good. From a fixed range first: a port the system picks is one it also gives to outgoing
    connections, so it could be in use when this computer opens it again after a restart."""
    for port in [*range(taken + 1, taken + 60), 0]:
        sock = socket.socket()
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((address, port))
            sock.listen()
            return sock, sock.getsockname()[1]
        except OSError:
            sock.close()
            if not port:
                raise


class Lan:
    def __init__(self, host, folder):
        self.host, self.folder = host, folder
        make_tables(host.db, """
            CREATE TABLE IF NOT EXISTS lan_listener(port INTEGER,service TEXT);
            CREATE TABLE IF NOT EXISTS lan_invites(hash BLOB PRIMARY KEY REFERENCES invites(hash) ON DELETE CASCADE);
            CREATE TABLE IF NOT EXISTS lan_members(id TEXT PRIMARY KEY REFERENCES members(id) ON DELETE CASCADE);
        """)
        self.lock = asyncio.Lock()
        self.watch = self.task = None
        # The announcement on the network (zeroconf) follows what the listener wants, in a worker of its own: announcing
        # takes about 1.6 s and withdrawing 0.25 s, and nobody holding `lock` waits for that.
        self.wanted_ad, self.ad, self.ad_job, self.ad_wake, self.announcer = None, None, None, asyncio.Event(), None
        self.attempts = {}
        self.until = 0
        self.routes = ()
        self.route = None
        self.problem = None  # what the owner must know: {"kind": "identity", "file"} or {"kind": "port", "port"}

    def gone(self):
        """Somebody was removed or left. Their app asks once more before it believes that, so somebody must answer:
        without this the port would close within seconds when it was the last member."""
        self.until = time.monotonic() + 60

    def needed(self):
        return bool(
            self.task and time.monotonic() < self.until
            or self.host.one("SELECT 1 FROM lan_members LIMIT 1")
            # Members who were away when the owner deleted their channel or removed them: they are told when they are back.
            or self.host.one("SELECT 1 FROM ended WHERE lan AND NOT told AND at>? LIMIT 1", time.time() - TELL)
            or self.host.one(
                "SELECT 1 FROM lan_invites JOIN invites USING(hash) WHERE uses>0 AND expires>? LIMIT 1",
                time.time(),
            )
        )

    def limit(self, source, limit):
        now = time.monotonic()
        if len(self.attempts) >= 2048:
            self.attempts = {k: v for k, v in self.attempts.items() if v and v[-1] > now - 60}
            if len(self.attempts) >= 2048 and source not in self.attempts:
                return False
        hits = self.attempts.setdefault(source, deque())
        while hits and hits[0] < now - 60:
            hits.popleft()
        if len(hits) >= limit:
            return False
        hits.append(now)
        return True

    def check(self, secret, lan):
        key = hashlib.sha256(secret.encode()).digest()
        if lan and not self.limit(key, 180):
            raise HTTPException(429, "Too many attempts")
        if bool(self.host.one("SELECT 1 FROM lan_invites WHERE hash=?", key)) != lan:
            raise HTTPException(410, "Invite unavailable")

    async def start(self):
        if self.needed() and (not self.watch or self.watch.done()):
            self.watch = asyncio.create_task(self.monitor())

    async def monitor(self):
        wait, tries = .5, 0
        while True:
            async with self.lock:
                if not self.needed():
                    await self.stop()
                    self.report(None)
                    return
                try:
                    await self.ensure()
                    wait, tries = .5, 0
                    self.report(None)
                except (HTTPException, OSError, ValueError, ImportError) as exc:
                    if isinstance(exc, Damaged):
                        self.report(dict(kind="identity", file=str(exc)))
                    elif getattr(exc, "errno", None) == errno.EADDRINUSE:
                        if tries >= 10:  # a restart of the app needs it for a moment
                            self.report(dict(kind="port", port=self.host.one("SELECT port FROM lan_listener")[0]))
                    else:
                        self.report(None)
                    # Often the port is busy only for a moment, for example after a restart. Members wait, so it is tried
                    # every second at first and every 5 seconds after a minute.
                    log.warning("Team channel network unavailable. Retrying.")
                    pause, tries = wait, tries + 1
                    wait = 1 if tries < 60 else 5
                else:
                    pause = 5
            await asyncio.sleep(pause)

    def report(self, problem):
        if problem != self.problem:
            self.problem = problem
            for channel in list(self.host.rooms):
                self.host.policy.changed(channel)

    async def renew(self):
        """The owner's decision: everyone must join again. The damaged file stays beside the new one."""
        async with self.lock:
            path = Path(self.folder) / "channel.pem"
            try:
                await asyncio.to_thread(identity, self.folder)
            except Damaged:
                await asyncio.to_thread(path.rename, path.with_name(f"channel.pem.damaged-{time.strftime('%Y%m%d-%H%M%S')}"))
                await asyncio.to_thread(identity, self.folder)
            self.report(None)
        await self.start()

    async def invite(self, channel, options):
        async with self.lock:
            try:
                await self.ensure()
                result = self.host.invite(channel, options, lan=True)
            except ImportError as exc:
                raise HTTPException(503, "Run the WingsDesk update once, then try again.") from exc
            except Damaged as exc:
                self.report(dict(kind="identity", file=str(exc)))
                raise HTTPException(503, "The security file of your team channels is damaged. The channel says what you can do.") from exc
            except (OSError, ValueError) as exc:
                raise HTTPException(
                    503, "Could not start encrypted channel sharing. Check the network and saved port."
                ) from exc
            finally:
                if not self.needed():
                    await self.stop()
            await self.start()
            secret = result["invite"]
            dest = network.Destination(self.pin, self.service, result["channel_id"], self.routes)
            result["invite"] = dest.encode(secret)
            return result

    def announce(self, about):
        """`about`: (service, addresses, port) to announce, or None. Answers at once; the announcer follows."""
        self.wanted_ad = about
        self.ad_wake.set()
        if not self.announcer or self.announcer.done():
            self.announcer = asyncio.create_task(self.announcing())

    async def announcing(self):
        while True:
            self.ad_wake.clear()
            wanted = self.wanted_ad
            if self.ad and self.ad[0] != wanted:
                (_, zc), self.ad = self.ad, None
                if zc:
                    try:
                        await asyncio.to_thread(zc.close)
                    except Exception:
                        log.warning("The local discovery announcement could not be withdrawn", exc_info=True)
                continue
            if wanted and not self.ad:
                service, ips, port = wanted
                self.ad_job = job = Announcing(service, list(ips), port)    # zeroconf takes a list only
                try:
                    zc = await asyncio.to_thread(job.make)
                except asyncio.CancelledError:
                    job.drop()
                    raise
                except Exception:
                    zc = None
                    log.warning("Local discovery unavailable. Direct channel links still work.")
                finally:
                    self.ad_job = None
                self.ad = wanted, zc
                continue
            if not wanted:  # nothing announced and nothing wanted; no wait between this test and the end
                self.announcer = None
                return
            await self.ad_wake.wait()

    async def ensure(self):
        from wingsdesk.sharing.host import Listener, guest_app

        ips = await asyncio.to_thread(network.interfaces)
        # Extra interfaces (containers, VPNs) must not interrupt existing long polls.
        if (
            ips
            and self.task
            and not self.task.done()
            and self.route
            and self.route.ip == ips[0]
            and all(r.ip in ips for r in self.routes)
        ):
            return
        await self.stop()
        if not ips:
            raise HTTPException(503, "Connect to a private IPv4 network before inviting people.")
        path, self.pin = await asyncio.to_thread(identity, self.folder)
        saved = self.host.one("SELECT port,service FROM lan_listener")
        self.service = saved[1] if saved else secrets.token_hex(16)
        sockets = []
        try:
            port = saved[0] if saved else 8311
            for address in ips:
                sock = socket.socket()
                sockets.append(sock)
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                else:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                try:
                    sock.bind((address, port))
                    sock.listen()
                except OSError:
                    if saved or len(sockets) > 1:
                        raise
                    sock.close()
                    sock, port = free(address, port)
                    sockets[0] = sock
            self.routes = tuple(network.Direct(ip, port, network.hostname()) for ip in ips)
            route = self.routes[0]
            config = uvicorn.Config(
                guest_app(self.host, route),
                http=GuestProtocol,
                limit_concurrency=CONNECTIONS,
                ssl_certfile=path,
                ssl_keyfile=path,
                proxy_headers=False,
                ws="none",
                lifespan="off",
                access_log=False,
                log_config=None,
                timeout_graceful_shutdown=2,
            )
            room_for_connections()
            config.load()
            self.server = Listener(config)
            self.task = self.server.run_on(sockets)
            while not self.server.started:
                if self.task.done():
                    raise OSError("Listener stopped")
                await asyncio.sleep(0.01)
        except BaseException:
            await self.stop()   # first: a listener that is running closes its sockets itself
            for sock in sockets:
                sock.close()
            raise
        self.route = route
        if not saved:
            with self.host.db:
                self.host.db.execute("INSERT INTO lan_listener VALUES(?,?)", (port, self.service))
        self.announce((self.service, tuple(ips), port))

    async def stop(self):
        if self.task:
            task, self.task = self.task, None
            self.server.should_exit = True
            for event in self.host.events.values():
                event.set()
            await self.server.stop(task)
        self.routes = ()
        self.route = None
        self.announce(None)

    async def close(self):
        if self.watch:
            async with self.lock:
                self.watch.cancel()
            await asyncio.gather(self.watch, return_exceptions=True)
        await self.stop()
        if announcer := self.announcer:
            # An announcement that has begun ends first, or it would stay on the network.
            done, _ = await asyncio.wait({announcer}, timeout=CLOSING)
            if not done:
                log.warning("The local discovery announcement did not end in time.")
                announcer.cancel()
                await asyncio.gather(announcer, return_exceptions=True)
        from wingsdesk.sharing.host import end_lingering
        await end_lingering()
