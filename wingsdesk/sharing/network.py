"""Versioned channel routes. Addresses are hints, the saved TLS pin is authoritative."""

import asyncio
import base64
from dataclasses import dataclass
import hashlib
import ipaddress
import json
import re
import socket
import secrets
import ssl
import time
from urllib.parse import urlsplit

import httpx

PRIVATE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
SERVICE = "_wingsdesk._tcp.local."
LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
HEX = re.compile(r"[0-9a-f]{32}")
SECRET = re.compile(r"[A-Za-z0-9_-]{32,128}")


def private(value):
    try:
        return isinstance(value, str) and any(ipaddress.IPv4Address(value) in net for net in PRIVATE)
    except ValueError:
        return False


def interfaces():
    import ifaddr

    ips = list(
        dict.fromkeys(ip.ip for adapter in ifaddr.get_adapters() for ip in adapter.ips if private(ip.ip))
    )
    # Ask the routing table for a source address. No datagram is sent.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            preferred = probe.getsockname()[0]
        if preferred in ips:
            ips.remove(preferred)
            ips.insert(0, preferred)
    except OSError:
        pass
    return ips[:8]


def subnet(address):
    import ifaddr

    for adapter in ifaddr.get_adapters():
        for ip in adapter.ips:
            if ip.ip == address:
                net = ipaddress.ip_network((address, ip.network_prefix), strict=False)
                if any(net.subnet_of(allowed) for allowed in PRIVATE):
                    return str(net)
    return None


def hostname():
    name = socket.gethostname().split(".")[0]
    return name + ".local" if LABEL.fullmatch(name) else ""


@dataclass(frozen=True)
class Direct:
    ip: str
    port: int
    host: str = ""

    def __post_init__(self):
        if not private(self.ip) or type(self.port) is not int or not 1024 <= self.port <= 65535:
            raise ValueError("Invalid LAN address")
        if (
            not isinstance(self.host, str)
            or self.host
            and not (self.host.endswith(".local") and LABEL.fullmatch(self.host[:-6]))
        ):
            raise ValueError("Invalid local hostname")

    @property
    def origin(self):
        return f"https://{self.ip}:{self.port}"

    def wire(self):
        return dict(kind="direct", ip=self.ip, port=self.port, host=self.host)


@dataclass(frozen=True)
class Destination:
    pin: str
    service: str
    channel: str
    routes: tuple[Direct, ...]

    def encode(self, secret=None):
        data = dict(
            v=1,
            pin=self.pin,
            service=self.service,
            channel=self.channel,
            routes=[r.wire() for r in self.routes],
        )
        if secret:
            data["invite"] = secret
        raw = json.dumps(data, separators=(",", ":")).encode()
        if secret:
            # One bearer code. The key travels with the ciphertext, so anyone holding
            # the code can read it. The host independently validates the invite secret.
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            key = AESGCM.generate_key(bit_length=128)
            nonce = secrets.token_bytes(12)
            raw = key + nonce + AESGCM(key).encrypt(nonce, raw, b"WD1")
            return "WD1_" + base64.urlsafe_b64encode(raw).decode().rstrip("=")
        return self.routes[0].origin + "/#wd1." + base64.urlsafe_b64encode(raw).decode().rstrip("=")

    @classmethod
    def decode(cls, value, *, saved=False):
        if not isinstance(value, str) or len(value) > 4096 or not value.isascii():
            raise ValueError
        part = urlsplit(value).fragment if saved else value
        if not re.fullmatch(r"wd1\.[a-zA-Z0-9_-]+" if saved else r"WD1_[a-zA-Z0-9_-]{60,}", part):
            raise ValueError
        try:
            raw = base64.urlsafe_b64decode(part[4:] + "===")
            if base64.urlsafe_b64encode(raw).decode().rstrip("=") != part[4:]:
                raise ValueError
            if not saved:
                from cryptography.exceptions import InvalidTag
                from cryptography.hazmat.primitives.ciphers.aead import AESGCM

                try:
                    raw = AESGCM(raw[:16]).decrypt(raw[16:28], raw[28:], b"WD1")
                except InvalidTag:
                    raise ValueError from None
            body = json.loads(raw)
        except (ValueError, RecursionError):
            raise ValueError from None
        if not isinstance(body, dict) or type(body.get("v")) is not int or body["v"] != 1:
            raise ValueError
        for key in ("pin", "service", "channel"):
            if not isinstance(body.get(key), str) or not (
                re.fullmatch("[0-9a-f]{64}", body[key]) if key == "pin" else HEX.fullmatch(body[key])
            ):
                raise ValueError
        secret = body.get("invite")
        if (
            saved
            and "invite" in body
            or not saved
            and (not isinstance(secret, str) or not SECRET.fullmatch(secret))
        ):
            raise ValueError
        routes = direct_routes(body.get("routes"))
        if not routes or saved and value != routes[0].origin + "/#" + part:
            raise ValueError
        return cls(body["pin"], body["service"], body["channel"], routes), secret


def direct_routes(rows):
    if not isinstance(rows, list) or len(rows) > 8:
        raise ValueError
    return tuple(
        Direct(r.get("ip"), r.get("port"), r.get("host", ""))
        for r in rows
        if isinstance(r, dict) and r.get("kind") == "direct"
    )


def discover(service):
    from zeroconf import Zeroconf, IPVersion

    ips = interfaces()
    if not ips:
        return []
    with Zeroconf(interfaces=ips, ip_version=IPVersion.V4Only) as zc:
        info = zc.get_service_info(SERVICE, service + "." + SERVICE, timeout=3000)  # it ends as soon as the host answers; busy Wi-Fi needs more than one second
        if info and 1024 <= info.port <= 65535:
            return [Direct(ip, info.port) for ip in info.parsed_addresses() if private(ip)][:3]
    return []


class Mismatch(httpx.ConnectError):
    pass


def pinned_context(route, pin):
    # Credential-free TLS handshake. Subsequent connections trust only this self-signed leaf.
    pem = ssl.get_server_certificate((route.ip, route.port), timeout=2)
    der = ssl.PEM_cert_to_DER_cert(pem)
    if hashlib.sha256(der).hexdigest() != pin:
        raise Mismatch("The host certificate has changed.")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_verify_locations(cadata=pem)
    return context


class PinnedTransport(httpx.AsyncBaseTransport):
    def __init__(self, destination):
        self.destination = destination
        self.lock = asyncio.Lock()
        self.current = None
        self.last = destination.routes[0]
        self.routes = destination.routes
        self.mismatch = False
        self.failed = None  # (time.monotonic() when the last search for the host ended without one, its error)

    async def candidates(self):
        yield self.last
        for route in self.routes:
            if route != self.last:
                yield route
        try:
            for route in await asyncio.to_thread(discover, self.destination.service):
                yield route
        except (ImportError, OSError, ValueError):
            pass
        for route in self.routes[:1]:
            if route.host:
                try:
                    addresses = await asyncio.wait_for(
                        asyncio.get_running_loop().getaddrinfo(
                            route.host, route.port, family=socket.AF_INET, type=socket.SOCK_STREAM
                        ),
                        2,
                    )
                except OSError:
                    continue
                for *_, (ip, port) in addresses[:3]:
                    if private(ip):
                        yield Direct(ip, port, route.host)

    async def connect(self):
        # One search at a time, and its answer is everybody's who waited for it (single flight): when the host is
        # gone, the requests that queued behind a search that found nothing fail with it at once, instead of searching
        # again one after another for seconds each. The next request after that searches anew.
        asked = time.monotonic()
        async with self.lock:
            if self.current:
                return self.current
            if self.failed and self.failed[0] >= asked:
                raise type(self.failed[1])(str(self.failed[1]))  # a new one: an error object raised in many tasks keeps growing its traceback
            try:
                return await self._search()
            except httpx.ConnectError as error:
                self.failed = (time.monotonic(), error)
                raise

    async def _search(self):
        tried = set()
        self.mismatch = False
        async for route in self.candidates():
            if route.origin in tried:
                continue
            tried.add(route.origin)
            try:
                context = await asyncio.to_thread(pinned_context, route, self.destination.pin)
            except Mismatch:
                self.mismatch = True
                continue
            except (OSError, ValueError):
                continue
            self.last = route
            self.mismatch = False
            self.current = (route, httpx.AsyncHTTPTransport(verify=context, trust_env=False))
            return self.current
        if self.mismatch:
            raise Mismatch("Host identity could not be verified.")
        raise httpx.ConnectError("Host unreachable")

    async def handle_async_request(self, request):
        route, transport = await self.connect()
        request.url = request.url.copy_with(host=route.ip, port=route.port)
        request.headers["Host"] = f"{route.ip}:{route.port}"
        try:
            return await transport.handle_async_request(request)
        except httpx.TransportError:
            # Never replay a write. A new sync can resolve another address.
            async with self.lock:
                if self.current and self.current[1] is transport:
                    self.current = None
                    await transport.aclose()
            raise

    async def aclose(self):
        async with self.lock:
            if self.current:
                await self.current[1].aclose()
                self.current = None
