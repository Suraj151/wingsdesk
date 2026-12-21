"""Optional single-channel team service. Serve behind TLS, separately from the desktop."""
from contextlib import closing, contextmanager
from hashlib import sha256
import hmac
import asyncio
import json
from pathlib import Path
import secrets
import sqlite3
from threading import Lock
import time

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from wingsdesk.message_limits import MESSAGE_CHARS
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing import Annotated

PAGE = 100
INVITE_SECONDS = 900


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Join(Body):
    invite: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=64)


class Revoke(Body):
    member_id: str = Field(min_length=1, max_length=64)


class Agents(Body):
    agents: list[Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_-]{0,63}$")]] = Field(max_length=64)


class Message(Body):
    client_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1, max_length=MESSAGE_CHARS)


def _hash(value):
    return sha256(value.encode()).digest()


def _name(value):
    value = value.strip()
    if not value or not value.isprintable() or len(value) > 64 or any(c in value for c in "@/"):
        raise HTTPException(422, "Choose a valid display name")
    return value


_MESSAGES = """SELECT m.id, m.member_id, u.name, m.text, m.client_id
               FROM messages m JOIN members u ON m.member_id=u.member_id"""


def owner_proof(token, nonce):
    return hmac.new(token.encode("ascii"), b"wingsdesk-team-proof:" + nonce.encode("ascii"), sha256).hexdigest()


def create_app(db_path, room="Team", owner="Host", owner_token=None):
    """Bootstrap once. The caller retains the owner token outside this database."""
    path = Path(db_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(mode=0o600, exist_ok=True)
    # SQLite permits one writer. Queue it here instead of making dozens of
    # concurrent requests back off against each other in SQLite's busy handler.
    database_lock = Lock()
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @contextmanager
    def transaction(write=True):
        with database_lock:
            with closing(sqlite3.connect(path)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    with transaction() as db:
        db.execute("CREATE TABLE IF NOT EXISTS settings(room TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS members(
            member_id TEXT PRIMARY KEY, name TEXT, name_key TEXT UNIQUE,
            token BLOB UNIQUE, admin INTEGER, agents TEXT DEFAULT '[]')""")
        db.execute("CREATE TABLE IF NOT EXISTS invites(code BLOB PRIMARY KEY, expires INTEGER)")
        db.execute("""CREATE TABLE IF NOT EXISTS messages(
            id INTEGER PRIMARY KEY, member_id TEXT, client_id TEXT, text TEXT,
            UNIQUE(member_id,client_id))""")
        existing = db.execute("SELECT room FROM settings").fetchone()
        if existing:
            room = existing["room"]
            if owner_token is not None and not db.execute(
                    "SELECT 1 FROM members WHERE admin=1 AND token=?", (_hash(owner_token),)).fetchone():
                raise ValueError("Invalid owner credential for existing room")
        else:
            owner_token = owner_token or secrets.token_urlsafe(32)
            owner = _name(owner)
            db.execute("INSERT INTO settings VALUES(?)", (room,))
            db.execute("INSERT INTO members(member_id,name,name_key,token,admin) VALUES(?,?,?,?,1)",
                       (secrets.token_hex(16), owner, owner.casefold(), _hash(owner_token)))
    app.state.owner_token = owner_token

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        # Validation details can echo invite secrets or message bodies.
        return JSONResponse({"detail": "Invalid request"}, status_code=422)

    # A single host process wakes long polls after committed writes. Never hold
    # a worker, connection or transaction while waiting for the next event.
    changed = asyncio.Event()
    # Serialize presence changes with their SQLite transactions. A snapshot
    # authenticated before revocation must finish before the grant is removed.
    # No lock spans a long poll, network operation or await.
    presence_lock = Lock()
    published = {}  # member ID -> last sync, only while advertising agents
    app.state.published = published
    # Lets a long poll return at once when the people list changed since the
    # caller's last reply. Random per run, so a restart never repeats a value.
    run, people = secrets.token_hex(4), 0

    def people_changed():
        # After the commit and with presence_lock held, so no change is missed.
        nonlocal people
        people += 1

    @app.get("/info")
    def info():
        return {"room": room}

    @app.get("/proof")
    def proof(nonce: str = Query(pattern="^[a-f0-9]{64}$")):
        """Lets the owner's desktop check this service before sending it the owner key."""
        if not owner_token:
            raise HTTPException(404, "No owner key")
        return {"proof": owner_proof(owner_token, nonce)}

    @app.middleware("http")
    async def private(request, call_next):
        nonlocal changed
        response = await call_next(request)
        if response.status_code == 200 and request.url.path in ("/leave", "/revoke", "/join", "/agents", "/messages"):
            changed.set()
            changed = asyncio.Event()
        response.headers["Cache-Control"] = "no-store"
        return response

    def authenticate(db, auth, admin=False):
        scheme, _, value = auth.partition(" ")
        member = db.execute("SELECT member_id,admin FROM members WHERE token=?", (_hash(value),)).fetchone()
        if scheme.lower() != "bearer" or not member:
            raise HTTPException(401, "Invalid membership")
        if admin and not member["admin"]:
            raise HTTPException(403, "Owner required")
        return member

    @app.post("/invites")
    def invite(authorization: str = Header("")):
        with transaction() as db:
            authenticate(db, authorization, admin=True)
            code = secrets.token_urlsafe(32)
            now = int(time.time())
            db.execute("DELETE FROM invites WHERE expires<=?", (now,))
            db.execute("INSERT INTO invites VALUES(?,?)", (_hash(code), now + INVITE_SECONDS))
            return {"invite": code, "expires_at": now + INVITE_SECONDS}

    @app.post("/join")
    def join(body: Join):
        name = _name(body.name)
        with transaction() as db:
            if not db.execute("DELETE FROM invites WHERE code=? AND expires>?",
                              (_hash(body.invite), int(time.time()))).rowcount:
                raise HTTPException(403, "Invalid or expired invite")
            token, mid = secrets.token_urlsafe(32), secrets.token_hex(16)
            try:
                db.execute("INSERT INTO members(member_id,name,name_key,token,admin) VALUES(?,?,?,?,0)",
                           (mid, name, name.casefold(), _hash(token)))
            except sqlite3.IntegrityError:
                raise HTTPException(409, "Choose a different display name") from None
        with presence_lock:
            people_changed()
        return {"token": token, "member_id": mid, "name": name, "room": room}

    @app.post("/revoke")
    def revoke(body: Revoke, authorization: str = Header("")):
        with presence_lock:
            with transaction() as db:
                authenticate(db, authorization, admin=True)
                if not db.execute("UPDATE members SET token=NULL, name_key=NULL, agents='[]' WHERE member_id=? AND admin=0",
                                  (body.member_id,)).rowcount:
                    raise HTTPException(404, "Unknown or protected member")
            published.pop(body.member_id, None)
            people_changed()
        return {"ok": True}

    @app.post("/leave")
    def leave(authorization: str = Header("")):
        with presence_lock:
            with transaction() as db:
                me = authenticate(db, authorization)
                mid = me["member_id"]
                if me["admin"]:
                    # The host keeps ownership even when its desktop disconnects.
                    db.execute("UPDATE members SET agents='[]' WHERE member_id=?", (mid,))
                else:
                    db.execute("UPDATE members SET token=NULL, name_key=NULL, agents='[]' WHERE member_id=?", (mid,))
            published.pop(mid, None)
            people_changed()
        return {"ok": True}

    @app.put("/agents")
    def agents(body: Agents, authorization: str = Header("")):
        with presence_lock:
            with transaction() as db:
                mid = authenticate(db, authorization)["member_id"]
                db.execute("UPDATE members SET agents=? WHERE member_id=?",
                           (json.dumps(list(dict.fromkeys(body.agents))), mid))
            if body.agents:
                published[mid] = time.monotonic()
            else:
                published.pop(mid, None)
            people_changed()
        return {"ok": True}

    def insert_message(db, body, authorization):
        mid = authenticate(db, authorization)["member_id"]
        if not body.text.strip() or not body.client_id.strip():
            raise HTTPException(422, "Empty message or client ID")
        db.execute("INSERT OR IGNORE INTO messages(member_id,client_id,text) VALUES(?,?,?)",
                   (mid, body.client_id, body.text))
        row = db.execute(_MESSAGES + " WHERE m.member_id=? AND m.client_id=?",
                         (mid, body.client_id)).fetchone()
        if row["text"] != body.text:
            raise HTTPException(409, "Client ID already used")
        return dict(row)

    def commit_messages(batch):
        # Validation and idempotency conflicts affect only the corresponding
        # caller. A database error rolls back the entire transaction.
        results = []
        with transaction() as db:
            for body, auth, _ in batch:
                try:
                    results.append(insert_message(db, body, auth))
                except HTTPException as error:
                    results.append(error)
        return results

    pending = []
    flushes = set()

    async def flush(batch):
        # A short coalescing window shares one durable commit across a burst.
        # Only resolve requests after SQLite has committed successfully.
        nonlocal pending
        await asyncio.sleep(.006)
        if batch is pending:
            pending = []
        try:
            results = await asyncio.to_thread(commit_messages, batch)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Team message transaction failed")
            results = [HTTPException(503, "Could not save messages. Retry with the same ID.")
                       for _ in batch]
        for (_, _, future), result in zip(batch, results):
            if not future.done():
                future.set_result(result)

    @app.post("/messages")
    async def post(body: Message, authorization: str = Header("")):
        nonlocal pending
        if len(pending) >= 64:
            pending = []
        if not pending:
            task = asyncio.create_task(flush(pending))
            flushes.add(task)
            task.add_done_callback(flushes.discard)
        future = asyncio.get_running_loop().create_future()
        pending.append((body, authorization, future))
        result = await future
        if isinstance(result, HTTPException):
            raise result
        return result

    def snapshot(since, authorization, wait_for_messages=False, seen=None):
        with presence_lock, transaction(write=False) as db:
            me = authenticate(db, authorization)
            now = time.monotonic()
            mid = me["member_id"]
            for publisher in list(published):
                if now - published[publisher] >= 90:
                    del published[publisher]
                    people_changed()
            if mid in published:
                published[mid] = now
            # Avoid decoding the whole roster only to discard it before sleeping.
            version = f"{run}.{people}"
            if wait_for_messages and seen in (None, version) and not db.execute("SELECT 1 FROM messages WHERE id>? LIMIT 1", (since,)).fetchone():
                return None
            members = [dict(member_id=m["member_id"], name=m["name"], agents=json.loads(m["agents"])
                            if m["member_id"] in published else [])
                       for m in db.execute("SELECT member_id,name,agents FROM members WHERE token IS NOT NULL")]
            rows = db.execute(_MESSAGES + " WHERE m.id>? ORDER BY m.id LIMIT ?", (since, PAGE + 1)).fetchall()
            result = dict(room=room, member_id=me["member_id"], owner=bool(me["admin"]),
                          members=members, messages=[dict(row) for row in rows[:PAGE]], more=len(rows) > PAGE,
                          people=version)
        # All fields are already JSON primitives. Encode outside the lock and
        # off the event loop, avoiding FastAPI's recursive conversion per reader.
        return JSONResponse(result)

    @app.get("/sync")
    async def sync(since: int = Query(0, ge=0, le=2**63 - 1), wait: int = Query(0, ge=0, le=25),
                   people: str | None = Query(None, max_length=64), authorization: str = Header("")):
        event = changed
        result = await asyncio.to_thread(snapshot, since, authorization, bool(wait), people)
        if result is None:
            try:
                await asyncio.wait_for(event.wait(), timeout=wait)
            except asyncio.TimeoutError:
                pass
            result = await asyncio.to_thread(snapshot, since, authorization)
        return result

    return app
