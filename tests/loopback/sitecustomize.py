"""No test opens a door to the network: every server of a test, and of every program it starts, listens on 127.0.0.1 only and
never on 8300 or 8312, where the WingsDesk in use on this computer listens.

Python loads this file by itself at the start of every program that has this folder on PYTHONPATH (tests/__init__.py and
tests/browser/live_harness.py put it there). Only the test with two real computers needs the network: WD_TEST_LAN=1."""
import errno
import importlib.abc
import importlib.util
import os
import random
import secrets
import socket
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
LAN = os.environ.get("WD_TEST_LAN") == "1"
IN_USE = (8300, 8312)
LOCAL = "127.0.0.1"


def guard():
    """A listener elsewhere is refused loudly. A port of the app in use counts as taken, so the code under test takes the next."""
    real = socket.socket.bind
    if LAN or getattr(real, "only_loopback", False):
        return

    def bind(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and self.type & 0xF == socket.SOCK_STREAM:
            host, port = address[0], address[1]
            if not (host in ("localhost", "::1") or str(host).startswith("127.")):
                raise RuntimeError(f"A test may listen on {LOCAL} only, not on {host!r}:{port}. For two computers: WD_TEST_LAN=1")
            if port in IN_USE:
                raise OSError(errno.EADDRINUSE, "Port of the WingsDesk in use")
        return real(self, address)
    bind.only_loopback = True
    socket.socket.bind = bind


def _network(module):
    """A whole server of a test has one network: this computer."""
    module.private = lambda ip: isinstance(ip, str) and ip.startswith("127.")
    module.interfaces = lambda: [LOCAL]
    module.subnet = lambda address: "127.0.0.0/8"


def _lan(module):
    kind = next(c for c in vars(module).values() if isinstance(c, type) and "ensure" in vars(c))
    ensure = kind.ensure

    async def own_port(self):
        while not self.host.one("SELECT port FROM lan_listener"):  # not the usual one, which other installations use too
            port = random.SystemRandom().randrange(20000, 32000)
            with socket.socket() as s:
                try:
                    s.bind((LOCAL, port))
                except OSError:
                    continue
            with self.host.db:
                self.host.db.execute("INSERT INTO lan_listener VALUES(?,?)", (port, secrets.token_hex(16)))
        return await ensure(self)
    kind.ensure = own_port


AFTER = {"wingsdesk.sharing.network": _network, "wingsdesk.sharing.lan": _lan}


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name not in AFTER:
            return None
        sys.meta_path.remove(self)
        try:
            spec = importlib.util.find_spec(name)
        finally:
            sys.meta_path.insert(0, self)
        run = spec.loader.exec_module
        spec.loader.exec_module = lambda module: (run(module), AFTER[name](module))[0]
        return spec


def children():
    """Every program started from here gets this file too."""
    paths = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p and p != HERE]
    os.environ["PYTHONPATH"] = os.pathsep.join([HERE, *paths])


guard()
if __name__ == "sitecustomize" and not LAN:  # a started program, not the tests themselves: they fake their network as they need it
    sys.meta_path.insert(0, _Finder())
