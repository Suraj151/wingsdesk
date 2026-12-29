"""Two real apps that share a channel are killed, frozen, moved to another address and mixed with the version before.

They run in a small network of their own, so nothing reaches the real one. Linux only, some minutes:
    python tests/recovery_two_apps.py [--host FOLDER] [--guest FOLDER]     another version's folder for one of the two
"""
import argparse
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests import sharing_server  # noqa: E402

OWN = "ip link set lo up; ip link add d0 type dummy; ip addr add 10.9.0.1/24 dev d0; ip link set d0 up multicast on; ip route add default dev d0; exec \"$@\""


def ip(*words):
    subprocess.run(["ip", *words], check=True)


class App(sharing_server.Server):
    def __init__(self, folder, root, name):
        self.code = root
        super().__init__(folder)
        self.name = name

    def start(self):
        before, sharing_server.ROOT = sharing_server.ROOT, self.code
        try:
            super().start()
        finally:
            sharing_server.ROOT = before

    def kill(self):
        self.process.kill()
        self.process.wait()

    def freeze(self, on=True):
        self.process.send_signal(signal.SIGSTOP if on else signal.SIGCONT)

    def upload(self, path, data):
        mark = secrets.token_hex(8)
        body = (f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="a.bin"\r\nContent-Type: application/octet-stream\r\n\r\n').encode() + data + f"\r\n--{mark}--\r\n".encode()
        with urlopen(Request(f"http://127.0.0.1:{self.port}{path}", body, {"Content-Type": f"multipart/form-data; boundary={mark}", **self.desktop}), timeout=30) as r:
            return json.load(r)["file"]["file_id"]


def wait(check, what, seconds=90):
    began = time.monotonic()
    while time.monotonic() - began < seconds:
        try:
            if value := check():
                return value
        except OSError:
            pass
        time.sleep(.1)
    raise AssertionError(f"waited too long: {what}")


class World:
    def __init__(self, root, host, guest):
        self.host, self.guest = App(root / "host", host, "Maya"), App(root / "guest", guest, "Ben")
        self.key = self.join("Ben")

    def join(self, name):
        code = self.host.api("POST", "/api/sharing/one/invites", {})["invite"]
        key = self.guest.api("POST", "/api/shared/join", {"invite": code, "name": name})["channel"]["key"]
        self.key = key
        self.live()
        return key

    def mine(self, key=None):
        return next(c for c in self.guest.api("GET", "/api/shared")["channels"] if c["key"] == (key or self.key))

    def live(self, seconds=90):
        began = time.monotonic()
        wait(lambda: self.mine()["status"] == "live", "ben is connected", seconds)
        return round(time.monotonic() - began, 1)

    def at_guest(self):
        return [m["text"] for m in self.guest.api("GET", f"/api/shared/{self.key}/messages?limit=200")["messages"] if m["kind"] == "person"]

    def at_host(self):
        return [m["text"] for m in self.host.api("GET", "/api/messages?limit=10000&channel=one") if m["type"] == "chat"]

    def post(self, text, number):
        self.guest.api("POST", f"/api/shared/{self.key}/messages", {"text": text, "client_id": number})

    def same(self, texts):
        self.live()
        want = sorted(texts)
        wait(lambda: sorted(t for t in self.at_guest() if t in texts) == want == sorted(t for t in self.at_host() if t in texts),
             f"each message once at both: {len(want)}, {len(self.at_guest())}, {len(self.at_host())}", 60)


def both_pages_open(w):
    from tests.page_socket import Page
    with Page(w.host) as host, Page(w.guest) as guest:
        text = "both pages " + secrets.token_hex(8)
        w.post(text, text)
        w.same([text])
        host.send()
        guest.send()


def killed_while_posting(w):
    for victim in (w.host, w.guest, w.host):
        sent, stop = [], threading.Event()

        def write():
            for n in range(1000):
                text = f"{victim.name} {secrets.token_hex(3)} {n}"
                while not stop.is_set():
                    try:
                        w.post(text, text)
                        sent.append(text)
                        break
                    except HTTPError as error:
                        assert error.code in (429, 502, 503) or b"session token" in error.read(), error.code  # ben’s own app was started again
                        time.sleep(.3)
                    except OSError:
                        time.sleep(.1)
                if stop.is_set():
                    return
                time.sleep(.02)
        thread = threading.Thread(target=write)
        thread.start()
        time.sleep(1.2)
        victim.kill()
        time.sleep(.5)
        victim.start()
        time.sleep(4)
        stop.set()
        thread.join()
        assert len(sent) > 10
        w.same(sent[-60:])


def killed_during_upload(w):
    for victim in (w.host, w.guest):
        data, errors = os.urandom(20_000_000), []

        def send():
            try:
                w.guest.upload(f"/api/shared/{w.key}/upload", data)
            except OSError as error:
                errors.append(error)
        thread = threading.Thread(target=send)
        thread.start()
        time.sleep(.08)
        victim.kill()
        thread.join()
        victim.start()
        w.live()
        file = w.guest.upload(f"/api/shared/{w.key}/upload", data[:3_000_000])
        w.guest.api("POST", f"/api/shared/{w.key}/messages", {"text": f"file {victim.name}", "client_id": file, "file_ids": [file]})
        with urlopen(Request(f"http://127.0.0.1:{w.host.port}/api/sharing/one/files/{file}", headers=w.host.desktop)) as r:
            assert r.read() == data[:3_000_000]
        print("   interrupted" if errors else "   the upload was faster", "| pieces left at the host:",
              len([p for p in (w.host.data / "shared-files").iterdir()]) - 1 - (victim is w.guest))


def other_address(w):
    ip("addr", "add", "10.9.0.77/24", "dev", "d0")
    ip("addr", "del", "10.9.0.1/24", "dev", "d0")
    began = time.monotonic()
    wait(lambda: w.at_host() is not None and "moved" in (w.post("moved", "moved") or w.at_host()), "a message after the move", 120)
    print("   connected again after", round(time.monotonic() - began, 1), "s")
    w.guest.kill()
    w.guest.start()
    print("   and after a restart of ben in", w.live(), "s")
    w.host.kill()
    ip("addr", "add", "10.9.0.5/24", "dev", "d0")
    ip("addr", "del", "10.9.0.77/24", "dev", "d0")
    w.host.start()
    print("   moved while the host was closed:", w.live(120), "s")


def either_order(w):
    for first, second in ((w.host, w.guest), (w.guest, w.host)):
        for app in (first, second):
            app.stop()
        first.start()
        time.sleep(3)
        second.start()
        print(f"   {first.name} first:", w.live(), "s")
        w.post("after " + first.name, "after " + first.name)
        w.same(["after " + first.name])


def asleep(w):
    for app, other in ((w.guest, w.host), (w.host, w.guest)):
        app.freeze()
        time.sleep(35)
        app.freeze(False)
        began = time.monotonic()
        text = "woke " + app.name
        wait(lambda: w.post(text, text) or True, "a message after the sleep")
        w.same([text])
        print(f"   {app.name} slept:", round(time.monotonic() - began, 1), "s")


def removed_while_away(w):
    w.guest.stop()
    ben = next(m["member_id"] for m in w.host.api("GET", "/api/sharing/one")["members"] if m["name"] == "Ben")
    w.host.api("POST", "/api/sharing/one/revoke", {"member_id": ben})
    w.host.kill()  # inside the minute in which somebody would still answer
    w.host.start()
    w.guest.start()
    time.sleep(6)
    old = w.key
    print("   ben sees:", {k: w.mine()[k] for k in ("status", "unsure")} if "unsure" in w.mine() else w.mine()["status"])
    began = time.monotonic()
    code = w.host.api("POST", "/api/sharing/one/invites", {})["invite"]
    while True:
        try:
            w.key = w.guest.api("POST", "/api/shared/join", {"invite": code, "name": "Ben"})["channel"]["key"]
            break
        except HTTPError as error:
            assert time.monotonic() - began < 90, error.read()
            time.sleep(1)
    print("   the new code worked after", round(time.monotonic() - began, 1), "s; the old entry:", w.mine(old)["status"])
    w.live()


def jobs(w):
    for n in range(4):
        row = w.guest.api("POST", f"/api/channel-work/{w.key}/jobs", {"title": f"job {n}"})
        w.host.kill()
        w.host.start()
        w.live()
        assert f"job {n}" in json.dumps(w.guest.api("GET", f"/api/channel-work/{w.key}")), row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=sharing_server.ROOT, type=Path)
    parser.add_argument("--guest", default=sharing_server.ROOT, type=Path)
    parser.add_argument("--only", default="")
    parser.add_argument("--inside", action="store_true")
    args = parser.parse_args()
    if not args.inside:
        os.execvp("unshare", ["unshare", "-rn", "sh", "-c", OWN, "sh", sys.executable, "-B", __file__, "--inside", *sys.argv[1:]])
    failed = []
    with tempfile.TemporaryDirectory() as root:
        w = World(Path(root), args.host, args.guest)
        try:
            for case in (both_pages_open, killed_while_posting, killed_during_upload, jobs, other_address, either_order, asleep, removed_while_away):
                if args.only in case.__name__:
                    print(case.__name__, flush=True)
                    try:
                        case(w)
                    except Exception as error:
                        failed.append(case.__name__)
                        print("   FAILED", type(error).__name__, error, error.read() if isinstance(error, HTTPError) else "", flush=True)
                        for app in (w.host, w.guest):
                            app.freeze(False)
                            if app.process.poll() is not None:
                                app.start()
        finally:
            for app in (w.host, w.guest):
                app.stop()
                odd = [line for line in app.log().splitlines() if "Traceback" in line or "Error" in line]
                print(app.name, "log:", len(odd), "errors", sorted(set(odd))[:8])
    print("recovery_two_apps:", "failed: " + ", ".join(failed) if failed else "all passed")
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
