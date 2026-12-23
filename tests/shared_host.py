"""A small stand-in for another person's WingsDesk: its guest routes, in memory, with faults on request."""
import asyncio
from email import message_from_bytes
import secrets
import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
import httpx

PORT = 45999


class Room:
    def __init__(self, channel="design", owner="Asha"):
        self.id, self.channel, self.owner = secrets.token_hex(16), channel, owner
        self.people, self.invites = {}, {}  # token -> member, secret -> uses left
        self.messages, self.removed, self.sent = [], {}, {}
        self.agents, self.asked = None, {}  # [(id, name, label)] or None for an older host; (member, agent) -> state
        self.files, self.pictures = {}, {}  # ID -> (description, bytes), member ID -> PNG
        self.revision, self.news = 1, asyncio.Event()

    def bump(self):
        self.revision += 1
        self.news.set()
        self.news = asyncio.Event()

    def members(self):
        return [{"member_id": "owner", "name": self.owner, "role": "owner", "agents": []}, *self.people.values()]


class FakeHost:
    """`fault` answers instead of the host: a response, or a function. `cut` loses one reply after the work."""

    def __init__(self):
        self.rooms, self.last, self.fault, self.cut = [], 0, None, False
        self.requests = []
        self.quick = None  # sharing/quick.py when this host has quick messages (start_quick); None: an older host
        self.app = app = FastAPI()
        refuse = lambda status: JSONResponse({"detail": "SECRET detail"}, status)

        def find(request):
            token = request.headers.get("authorization", "").removeprefix("Bearer ")
            return next(((r, r.people[token]) for r in self.rooms if token in r.people), (None, None))

        def invited(secret):
            return next((r for r in self.rooms if r.invites.get(secret)), None)

        @app.middleware("http")
        async def gate(request: Request, call_next):
            self.requests.append((request.method, str(request.url)))
            if self.fault:
                return await self.fault(request) if callable(self.fault) and not isinstance(self.fault, Response) else self.fault
            response = await call_next(request)
            if self.cut and request.method == "POST":
                self.cut = False
                raise httpx.ReadError("connection lost")
            return response

        @app.post("/preview")
        async def preview(request: Request):
            room = invited((await request.json())["invite"])
            if room is None:
                return refuse(410)
            return {"channel": room.channel, "channel_id": room.id, "owner": room.owner,
                    "member_count": len(room.members())}

        @app.post("/name")
        async def name(request: Request):
            body = await request.json()
            room = invited(body["invite"])
            if room is None:
                return refuse(410)
            if body["name"].lower() in ("codex", "all"):
                return {"available": False, "reason": "reserved", "suggestion": "bad name!"}
            if body["name"].lower() in [m["name"].lower() for m in room.members()]:
                return {"available": False, "reason": "taken", "suggestion": body["name"] + "2"}
            return {"available": True}

        @app.post("/join")
        async def join(request: Request):
            body = await request.json()
            room = invited(body["invite"])
            if room is None:
                return refuse(410)
            if body["name"].lower() in [m["name"].lower() for m in room.members()]:
                return refuse(409)
            room.invites[body["invite"]] -= 1
            token = secrets.token_urlsafe(32)
            member = self.enter(room, body["name"], token)
            return {"channel": room.channel, "channel_id": room.id, "owner": room.owner,
                    "member_id": member["member_id"], "token": token}

        @app.get("/sync")
        async def sync(request: Request, since: int = 0, wait: float = 0, revision: int | None = None):
            room, member = find(request)
            if member and wait and revision == room.revision and not any(m["id"] > since for m in room.messages):
                try:
                    await asyncio.wait_for(room.news.wait(), wait)
                except asyncio.TimeoutError:
                    pass
                room, member = find(request)
            if not member:
                return refuse(403)
            rows = [m for m in room.messages if not isinstance(m["id"], int) or m["id"] > since]
            return {"channel": room.channel, "channel_id": room.id, "owner": room.owner, "members": room.members(),
                    **({} if room.agents is None else {"agent_access": [
                        dict(id=i, name=n, label=t, state=room.asked.get((member["member_id"], i), "none")) for i, n, t in room.agents]}),
                    "allow_agents": False, "revision": room.revision, "messages": rows[:100], "more": len(rows) > 100,
                    "removed": [i for i, at in room.removed.items() if at > (revision or 0)], **({"quick": True} if self.quick else {})}

        @app.get("/quick")
        async def quick(request: Request, after: str = "", wait: int = 0):
            room, member = find(request)
            if not member or not self.quick:
                return refuse(403 if self.quick else 404)
            return await self.quick.take(room.id, member["member_id"], after, min(wait, 20), lambda: None)

        @app.post("/agents/{agent_id}/request")
        async def ask(request: Request, agent_id: str):
            room, member = find(request)
            if not member or agent_id not in [a[0] for a in room.agents or []]:
                return refuse(404 if member else 403)
            state = room.asked.setdefault((member["member_id"], agent_id), "waiting")
            room.bump()
            return {"state": state}

        @app.post("/messages")
        async def post(request: Request):
            room, member = find(request)
            if not member:
                return refuse(403)
            body = await request.json()
            if not set(body.get("file_ids", ())) <= set(room.files):
                return refuse(404)
            more = {"attachments": [room.files[i][0] for i in body["file_ids"]]} if "file_ids" in body else {}
            if "reply_to" in body:
                more["reply_to"] = body["reply_to"]
            return {"message": self.say(room, member["name"], body["text"], member["member_id"], body["client_id"], **more)}

        @app.post("/upload")
        async def upload(request: Request):
            room, member = find(request)
            if not member:
                return refuse(403)
            body = await request.body()
            if int(request.headers["content-length"]) != len(body):
                return refuse(413)
            form = message_from_bytes(b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + body)
            part = next(p for p in form.get_payload() if p.get_param("name", header="content-disposition") == "file")
            return {"file": self.store(room, part.get_filename(), part.get_payload(decode=True), part.get_content_type())}

        @app.get("/files/{file_id}")
        async def download(request: Request, file_id: str):
            room, member = find(request)
            if not member or file_id not in room.files:
                return refuse(404 if member else 403)
            file, data = room.files[file_id]
            return Response(data, media_type=file["mime"])

        @app.put("/avatar")
        async def picture(request: Request):
            room, member = find(request)
            room.pictures[member["member_id"]] = await request.body()
            member["avatar_rev"] = secrets.token_hex(8)
            room.bump()
            return Response(status_code=200)

        @app.delete("/avatar")
        async def no_picture(request: Request):
            room, member = find(request)
            room.pictures.pop(member["member_id"], None)
            member.pop("avatar_rev", None)
            room.bump()
            return {"ok": True}

        @app.get("/avatars/{member_id}")
        async def avatar(request: Request, member_id: str):
            room, member = find(request)
            return Response(room.pictures[member_id], media_type="image/png") if member_id in room.pictures else refuse(404)

        @app.post("/leave")
        async def leave(request: Request):
            room, member = find(request)
            if not member:
                return refuse(403)
            self.remove(room, member["member_id"])
            return {"ok": True}

    def start_quick(self):
        """Quick messages, as the host keeps them in memory: called again, it is a host that started anew."""
        from wingsdesk.sharing.quick import Quick
        self.quick = Quick(lambda room: {"owner", *(m["member_id"] for r in self.rooms if r.id == room for m in r.people.values())},
                           lambda *args: None)

    def room(self, *args):
        self.rooms.append(Room(*args))
        return self.rooms[-1]

    def invite(self, room, uses=1):
        secret = secrets.token_urlsafe(32)
        room.invites[secret] = uses
        return f"http://127.0.0.1:{PORT}/#{secret}"

    def enter(self, room, name, token=None):
        member = {"member_id": secrets.token_hex(16), "name": name, "role": "member", "agents": []}
        room.people[token or secrets.token_urlsafe(32)] = member
        room.bump()
        return member

    def remove(self, room, member_id):
        room.people = {t: m for t, m in room.people.items() if m["member_id"] != member_id}
        room.bump()

    def say(self, room, sender, text, member_id="owner", client_id=None, **more):
        client_id = client_id or secrets.token_hex(8)
        if (member_id, client_id) not in room.sent:
            self.last += 1
            room.sent[member_id, client_id] = {
                "id": self.last, "sender": sender, "text": text, "time": time.strftime("%H:%M:%S"),
                "timestamp": time.time(), "type": "chat", "channel": room.channel, "member_id": member_id,
                "client_id": client_id, "kind": "person", "owner_member_id": None, **more}
            room.messages.append(room.sent[member_id, client_id])
            room.bump()
        return room.sent[member_id, client_id]

    def store(self, room, name, data, mime):
        file = {"file_id": secrets.token_hex(20), "name": name, "size": len(data), "mime": mime,
                "kind": "image" if mime.startswith("image/") else "file"}
        room.files[file["file_id"]] = file, data
        return file

    def delete(self, room, *ids):
        room.bump()
        room.messages = [m for m in room.messages if m["id"] not in ids]
        room.removed.update(dict.fromkeys(ids, room.revision))
