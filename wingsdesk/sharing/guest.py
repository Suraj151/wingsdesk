"""Channels that other people shared with this person.

Each membership has its own credential, connection and long poll. The host is not trusted: every reply is
bounded and checked, and only known fields go on to the page. Messages and files are stored on the host's
computer only: here they pass through memory to the open pages, and nothing writes them to disk. They never
enter this computer's chat store, router or agents; nothing here imports them.
"""
import asyncio
from collections import deque
import hashlib
import json
import logging
import os
from pathlib import Path
import random
import re
import secrets
import tempfile
import time
from urllib.parse import quote, urlsplit

import wingsdesk.channel_name as channel_name
import wingsdesk.sharing.network as network
import wingsdesk.sharing.reads as reads
import wingsdesk.sharing.safe_db as safe_db
import wingsdesk.sharing.tags as tagging
import wingsdesk.usernames as usernames
from wingsdesk.card_answer import card_answer
from wingsdesk.message_limits import MESSAGE_CHARS, TOO_LONG
from wingsdesk.team.credentials import CredentialStore

log = logging.getLogger(__name__)

PREFIX = "shared-"
KEY = re.compile(r"shared-[0-9a-f]{16}")
# Memberships: high enough that no person reaches it. It bounds the open connections (one for each
# membership), the messages kept in memory and the size of the saved list.
CHANNELS = 1000
KEEP, KEEP_CHARS = 500, 2_000_000              # Newest messages kept in memory, for each membership
REPLY_BYTES = 4 * 1024 * 1024
TEXT, NAME, MEMBERS, AGENTS = MESSAGE_CHARS, 64, 500, 64
FILES = 20                                     # For one message
FILE_BYTES = 100 * 1024 * 1024                 # The host sets the normal limit; this one always holds
FILE_TIME, TRANSFERS = 600, 4                  # Seconds for one upload; transfers at once for each membership
PICTURE_BYTES, PICTURE_SIDE = 64 * 1024, 128   # A person's own picture (PNG)
WAIT, TIMEOUT, RETRY_MAX = 15, 8, 60           # Seconds
RECEIPT_MAX = 1800
SURE = 3  # seconds between the first refusal and believing it
HIGHEST = 2 ** 53 - 1                          # Larger numbers change in JavaScript
_SECRET = re.compile(r"[A-Za-z0-9_-]{16,128}")
_TOKEN = re.compile(r"[\x21-\x7e]{16,512}")
_USERNAME = usernames.NAME
_FILE = re.compile(r"[A-Za-z0-9_-]{1,128}(\.[A-Za-z0-9_-]{1,32})?")
_FORM = re.compile(r"multipart/form-data; ?boundary=[A-Za-z0-9'()+_,./:=?\"-]{1,80}")
# Only these can be shown in the page. Everything else, also SVG and HTML, is a download.
IMAGES = {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"}


class SharedError(Exception):
    """A plain sentence for the page, and its HTTP status. Never contains what the host sent."""
    def __init__(self, status, text, **more):
        super().__init__(text)
        self.status, self.more = status, more


class Refused(Exception):
    """The host answered with an error status."""
    def __init__(self, status, retry_after=None):
        super().__init__(status)
        self.status, self.retry_after = status, retry_after  # seconds, if the host said when to ask again


class Offline(Exception):
    """No answer, or one that is not a valid answer."""


# --- checks on what the page and the host send ---

def _line(value, most=NAME):
    """One line of visible text, or None."""
    if not isinstance(value, str) or not 0 < len(value) <= most or not value.strip() or not value.isprintable():
        return None
    return value


def _id(value, most=128):
    return value if isinstance(value, str) and 0 < len(value) <= most and value.isascii() and value.isprintable() else None


def _need(value):
    if value is None:
        raise Offline
    return value


def _number(value):
    return value if type(value) is int and 0 <= value <= HIGHEST else None


def parse_invite(invite):
    """Unpack a LAN code or a legacy loopback invite. Plain HTTP stays local."""
    try:
        if isinstance(invite, str) and invite.startswith("WD1_"):
            dest, secret = network.Destination.decode(invite)
            return dest.encode(), secret
        if not isinstance(invite, str) or len(invite) > 512:
            raise ValueError
        invite = invite.strip()
        if not invite.isascii() or not invite.isprintable() or " " in invite or "\\" in invite:
            raise ValueError
        url = urlsplit(invite)
        if (url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1") or url.username is not None
                or url.password is not None or url.path not in ("", "/") or url.query or not url.port
                or not _SECRET.fullmatch(url.fragment)):
            raise ValueError
    except ImportError:
        raise SharedError(503, "Run the WingsDesk update once, then try again.") from None
    except ValueError:
        raise SharedError(400, "This is not a complete invite. Copy the whole invite and paste it again.") from None
    host = "[::1]" if url.hostname == "::1" else url.hostname
    return f"http://{host}:{url.port}", url.fragment


def _saved_url(url):
    """The same rule for an address read back from storage."""
    try:
        if isinstance(url, str) and url.startswith("https://"):
            try:
                network.Destination.decode(url, saved=True)
                return True
            except ValueError:
                return False
        return parse_invite(f"{url}/#{'x' * 16}")[0] == url
    except SharedError:
        return False


def is_picture(data):
    """A small PNG, judged by its own header."""
    return (len(data) <= PICTURE_BYTES and data[:16] == b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" and len(data) > 24
            and all(0 < int.from_bytes(data[i:i + 4]) <= PICTURE_SIDE for i in (16, 20)))


def _file(raw):
    """The known fields of one attachment, or None."""
    if not isinstance(raw, dict) or not isinstance(raw.get("file_id"), str) or not _FILE.fullmatch(raw["file_id"]):
        return None
    name, size, mime = _line(raw.get("name"), 255), _number(raw.get("size")), raw.get("mime")
    if name is None or size is None:
        return None
    mime = mime if isinstance(mime, str) and re.fullmatch(r"[a-z0-9.+-]{1,64}/[a-z0-9.+-]{1,100}", mime) else None
    return {"file_id": raw["file_id"], "name": name, "size": size, "mime": mime or "application/octet-stream",
            "kind": "image" if mime in IMAGES else "file"}


def _message(raw, channel):
    """The known fields of one message, or None when it cannot be shown."""
    if not isinstance(raw, dict):
        return None
    number, sender, text = _number(raw.get("id")), _line(raw.get("sender")), raw.get("text")
    if (number is None or sender is None or not isinstance(text, str) or len(text) > TEXT
            or raw.get("type", "chat") != "chat"):
        return None
    kind, when = raw.get("kind"), raw.get("timestamp")
    message = {"id": number, "sender": sender, "text": text, "time": _line(raw.get("time"), 40), "type": "chat",
               "channel": channel, "member_id": _id(raw.get("member_id")), "client_id": _id(raw.get("client_id")),
               "kind": kind if kind in ("person", "agent", "system") else "person",
               "owner_member_id": _id(raw.get("owner_member_id"))}
    if kind == "agent":
        message["owner"] = _line(raw.get("owner"))
    if kind == "system" and isinstance(raw.get("file"), str) and re.fullmatch("[0-9a-f]{24}", raw["file"]):
        message["file"] = raw["file"]  # which file a grey line is about, without its name
    # Seconds since 1970, from 2000 to a day ahead (clocks differ). Left out when unusable, never made up.
    if type(when) in (int, float) and 946_684_800 <= when <= time.time() + 86400:
        message["timestamp"] = when
    if _number(raw.get("reply_to")) is not None:
        message["reply_to"] = raw["reply_to"]
    if tags := [r for r in tagging.shape(raw.get("refs")) if r["type"] in tagging.SHARED]:
        message["refs"] = tags
    files = raw.get("attachments")
    if isinstance(files, list) and (files := [f for f in map(_file, files[:FILES]) if f]):
        message["attachments"] = files
    if kind != "system" and (reactions := _reactions(raw.get("reactions"))):
        message["reactions"] = reactions
    return message


def _reactions(raw):
    """{name: emoji} as the host sent it, without what is no name or no emoji; at most 50 people."""
    from wingsdesk.reactions import reaction_emoji
    if not isinstance(raw, dict):
        return {}
    return {name: emoji for name, emoji in list(raw.items())[:50]
            if isinstance(name, str) and _line(name) == name and reaction_emoji(emoji)}


def _cards(raw):
    """{number: question} of the host's agents that this person may answer as a co-owner. A host before that sends none."""
    cards = {}
    for c in raw[:100] if isinstance(raw, list) else ():
        if (not isinstance(c, dict) or _number(c.get("id")) is None or not isinstance(c.get("choices"), list) or not 0 < len(c["choices"]) <= 50
                or not all(isinstance(x, str) and len(x) <= TEXT for x in c["choices"])):
            continue
        cards[c["id"]] = {"id": c["id"], "choices": c["choices"]}
        if c.get("resolved") is True and isinstance(c.get("chosen"), str):
            cards[c["id"]].update(resolved=True, chosen=c["chosen"][:TEXT], custom=c.get("custom") is True, by=_line(c.get("by")) or "", by_id=_id(c.get("by_id")))
    return cards


def _members(raw):
    if not isinstance(raw, list) or len(raw) > MEMBERS:
        raise Offline
    people = []
    for m in raw:
        if not isinstance(m, dict) or not isinstance(m.get("agents", []), list):
            raise Offline
        person = {"member_id": _need(_id(m.get("member_id"))), "name": _need(_line(m.get("name"))),
                  "role": "owner" if m.get("role") == "owner" else "member",
                  "agents": [a for a in m.get("agents", [])[:AGENTS] if _line(a)]}
        picture = m.get("avatar_rev")
        if _number(picture) is not None or _id(picture):
            person["avatar_rev"] = picture
        people.append(person)
    return people


_AGENT = re.compile(r"[A-Za-z0-9_-]{1,64}")


def _access(raw,maximum=AGENTS):
    """The host's agents and whether this person may use them. None from a host that cannot share agents."""
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) > maximum:
        raise Offline
    rows = []
    for a in raw:
        if (isinstance(a, dict) and isinstance(a.get("id"), str) and _AGENT.fullmatch(a["id"]) and _line(a.get("name"))
                and a.get("state") in ("none", "waiting", "allowed", "declined")):
            rows.append({"id": a["id"], "name": a["name"], "label": _line(a.get("label")) or a["name"], "state": a["state"]})
            if _id(a.get("owner_id")) and _line(a.get("owner")):
                rows[-1].update(owner_id=a["owner_id"],owner=a["owner"],tag=a["owner"]+"/"+a["name"],
                                online=a.get("online") is True)
    return rows


class Link:
    """One host address, with or without a credential. No proxies and no redirects."""

    def __init__(self, url, token="", transport=None):
        import httpx
        self.url, self._token = url, token
        self.network = None
        if url.startswith("https://"):
            dest, _ = network.Destination.decode(url, saved=True)
            self.network = transport = network.PinnedTransport(dest)
            url = dest.routes[0].origin
        self.client = httpx.AsyncClient(base_url=url, trust_env=False, follow_redirects=False, transport=transport,
                                        timeout=TIMEOUT, limits=httpx.Limits())

    def headers(self, **more):
        headers = {"Accept-Encoding": "identity", **more}
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        return headers

    @staticmethod
    def check(status, retry_after=None):
        if 400 <= status < 500 or status == 507:
            raise Refused(status, reads.seconds(retry_after))
        if status != 200:
            raise Offline  # Also a redirect, which is never followed.

    async def read(self, method, route, *, most=None, wait=0, total=None, headers=None, **body):
        """One bounded reply."""
        import httpx
        most = most or REPLY_BYTES
        try:
            async with asyncio.timeout(total or TIMEOUT + wait + 1):
                async with self.client.stream(method, route, headers=self.headers(**(headers or {})),
                                              timeout=TIMEOUT + wait, **body) as response:
                    self.check(response.status_code, response.headers.get("retry-after"))
                    raw = bytearray()
                    async for chunk in response.aiter_raw(65536):
                        if len(raw) + len(chunk) > most:
                            raise Offline
                        raw.extend(chunk)
                    return bytes(raw)
        except network.Mismatch:
            if not self._token:
                raise SharedError(409, "The host identity does not match the invite code.", reason="identity") from None
            raise Offline from None
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, RuntimeError):
            raise Offline from None

    async def call(self, method, route, body=None, **options):
        try:
            result = json.loads(await self.read(method, route, json=body, **options))
        except UnicodeEncodeError:  # half an emoji: it can't be sent
            raise Refused(422) from None
        except (ValueError, RecursionError):
            raise Offline from None
        if not isinstance(result, dict):
            raise Offline
        return result


class Download:
    """One file on its way from the host to the page, piece by piece. Call close() when done."""

    def __init__(self, response, name, transfers):
        self.response, self.transfers = response, transfers
        mime = response.headers.get("content-type", "").split(";")[0].strip().lower()
        image = mime in IMAGES
        size = response.headers.get("content-length", "")
        self.size = int(size) if re.fullmatch(r"[0-9]{1,15}", size) else None
        self.headers = {
            "Content-Type": mime if image else "application/octet-stream", "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "default-src 'none'; sandbox",
            "Content-Disposition": f"{'inline' if image else 'attachment'}; filename*=UTF-8''{quote(name, safe='')}"}
        if self.size is not None:
            self.headers["Content-Length"] = str(self.size)

    async def chunks(self):
        sent = 0
        async for chunk in self.response.aiter_raw(65536):
            sent += len(chunk)
            if sent > (FILE_BYTES if self.size is None else self.size):
                raise Offline
            yield chunk

    async def close(self):
        if self.transfers:
            self.transfers.release()
            self.transfers = None
            await self.response.aclose()


def retry_wait(delay, offline_for):
    """Keep reconnects staggered, with a short window after a live connection drops."""
    if offline_for is not None and offline_for < 60 and delay >= 4:
        return 3 + random.random()
    return delay * (.75 + random.random() / 2)


class Membership:
    def __init__(self, guest, key, link, row, saved=True):
        self.guest, self.key, self.link, self.saved = guest, key, link, saved
        self.member_id, self.name = row["member_id"], row["name"]
        self.channel, self.owner, self.channel_id = row["channel"], row["owner"], row.get("channel_id")
        self.live_supported = False
        self.states_supported, self.agent_states, self.clock, self.clock_ahead = False, {}, (None, 0), 0  # what the other members' agents do (live.py)
        self.agent_zip = self.agent_images = self.own_delete = False
        self.once = False                  # The host makes nothing twice when the same request comes again (server/once.py)
        self.unanswered = deque(maxlen=200)  # ids of requests to a host that would
        self.agent_tags = False            # The host knows agents as owner/agent
        self.members, self.allow_agents, self.status = [], False, "connecting"  # then live, offline or removed
        self.own = ""                      # Not empty: a co-owner of the host's computer. Changes with what there is to see
        self.cards = {}                    # Questions of the host's agents that this person may answer as a co-owner
        self.agent_access = None           # The host's agents and whether this person may use them
        self.last = self.revision = None   # Newest message seen; the host's version of the channel
        self.messages, self.chars = {}, 0  # ID -> message, oldest first
        self.complete = False              # Memory reaches back to the first message
        self.doubt = None                  # When the host first said that this person is not a member
        self.ended = None                  # "deleted" or "removed", as the host said it for certain
        self.heard = False                 # The host knows that this computer has saved the end
        self.silent = False                # Since that doubt the host has not answered at all
        self.gone = {}                     # Removed IDs, so a late reply cannot bring one back
        self.wake, self.ready, self.older = asyncio.Event(), asyncio.Event(), asyncio.Lock()
        self.transfers = asyncio.Semaphore(TRANSFERS)
        self.picture = None    # What the host has of this person's picture: (picture or None,)
        self.task = None
        self.work_version = None
        self.letters = self.team = 0
        self.reads = reads.Reads(lambda wait: Refused(429, wait))
        self.quick = None      # The loop that takes quick messages, with a host that has them
        self.quick_wake = asyncio.Event()  # the host answers again: the loop asks at once, without its wait

    def public(self):
        return {**({"problem": "unreachable"} if self.silent else {}), "deleted": self.ended == "deleted",
                **({"problem":"identity"} if self.link.network and self.link.network.mismatch else {}),
                **(self.guest.local.public(self) if self.guest.local else {}), "live":self.live_supported,"key": self.key, "channel": self.channel, "owner": self.owner,
                "me": {"member_id": self.member_id, "name": self.name}, "members": self.members,
                "allow_agents": self.allow_agents, "agent_tags": self.agent_tags, "agent_access": self.agent_access, "cards": list(self.cards.values()), "own": bool(self.own), "own_version": self.own, "status": self.status, "unsure": self.doubt is not None}

    def row(self):
        return {"key": self.key, "member_id": self.member_id, "name": self.name, "channel": self.channel,
                "owner": self.owner, "channel_id": self.channel_id,
                # Known by its certificate, so this counts also after a restart, when the host may be gone.
                **({"ended": self.ended, "heard": self.heard} if self.ended and self.link.network else {})}

    # --- reading from the host ---
    async def fetch(self, since, wait=0):
        params = {"since": since, "wait": wait}
        if getattr(self, "presence_version", None) is not None:
            params["presence_since"] = self.presence_version
        if self.work_version is not None:
            params["work_since"]=self.work_version
        if self.revision is not None:
            params["revision"] = self.revision
        raw = await self.link.call("GET", "/sync", params=params, wait=wait)
        if self.link.network:
            dest = self.link.network.destination
            if raw.get("channel_id") != dest.channel:
                raise Offline
            try:
                routes = network.direct_routes(raw.get("routes", []))
            except ValueError:
                routes = ()
            if routes and routes != dest.routes:
                updated = network.Destination(dest.pin, dest.service, dest.channel, routes)
                if self.saved:
                    try:
                        await asyncio.to_thread(self.guest.credentials(self.key).save, updated.encode(), self.link._token)
                    except OSError:
                        raise Offline from None
                self.link.network.routes = routes
                self.link.network.destination = updated
                self.link.url = updated.encode()
        channel = _need(_line(raw.get("channel"), channel_name.MOST))
        rows, removed, revision = raw.get("messages"), raw.get("removed", []), raw.get("revision")
        if (not isinstance(rows, list) or len(rows) > 1000 or not isinstance(removed, list)
                or type(raw.get("more")) is not bool
                or not (revision is None or _number(revision) is not None or _id(revision))):
            raise Offline
        channel_id = _id(raw.get("channel_id"))
        if self.channel_id and channel_id and channel_id != self.channel_id:
            raise Offline  # Another channel than the one this person joined.
        removed = [i for i in removed if _number(i) is not None]
        # An unreadable message is left out, but its number still counts, so it cannot hold up the rest.
        numbers = [n for m in rows if isinstance(m, dict) and (n := _number(m.get("id"))) is not None and n > since]
        if raw["more"] and not numbers:
            raise Offline  # Asking again would never end.
        found = {m["id"]: m for m in (_message(r, channel) for r in rows) if m and m["id"] > since}
        for r in rows:
            if isinstance(r,dict) and r.get("kind")!="person" and _number(r.get("id")) in found:
                found[r["id"]]["no_trigger"] = True
        for number in (*self.gone, *removed):
            found.pop(number, None)
        changed = raw.get("reactions")
        reactions = {int(k): _reactions(v) for k, v in list(changed.items())[:1000]
                     if isinstance(k, str) and k.isdecimal() and len(k) < 17 and int(k) not in removed} if isinstance(changed, dict) else {}
        return {"presence_version": _number(raw.get("presence_version")), "presence": raw.get("presence"), "agent_states": raw.get("agent_states"), "now": raw.get("now"), "work_version":_number(raw.get("work_version")),"handoffs":raw.get("handoffs"),"asked":raw.get("asked"),"work_mentions":raw.get("work_mentions"),"letters":_number(raw.get("letters")),"team":_number(raw.get("team")),"quick":raw.get("quick") is True,"once":raw.get("once") is True,"live_names":raw.get("live_names"), "live":raw.get("live") is True, "signals":raw.get("signals"), "inbox": raw["inbox"] if isinstance(raw.get("inbox"),list) else [], "cards": _cards(raw.get("cards")), "own": _line(raw.get("own")) or "", "barred": [n for n in raw["barred"][:MEMBERS*AGENTS] if _line(n)] if isinstance(raw.get("barred"),list) else [], "channel": channel, "owner": _need(_line(raw.get("owner"))), "members": _members(raw.get("members")),
                "allow_agents": raw.get("allow_agents") is True, "agent_access": _access(raw.get("agent_access"),MEMBERS*AGENTS if raw.get("live") is True else AGENTS),
                "agent_zip": raw.get("agent_zip") is True,
                "agent_images": raw.get("agent_images") is True, "own_delete": raw.get("own_delete") is True,
                "agent_tags": raw.get("agent_tags") is True, "removed": removed, "revision": revision, "reactions": reactions,
                "messages": [found[i] for i in sorted(found)], "more": raw["more"],
                "end": max(numbers, default=since)}

    async def newest(self):
        """The newest page of a channel just opened, without reading all of a long history."""
        reply = await self.fetch(0)
        if not reply["more"]:
            self.complete = True
            return reply
        low, high, step = reply["end"], None, 200
        for _ in range(80):
            at = low + step if high is None else (low + high) // 2
            step *= 2
            page = await self.fetch(at)
            if page["end"] == at:  # Nothing after this number.
                high = at
            elif page["more"]:
                low = page["end"]
            else:
                return page
            if high is not None and low >= high:
                high, step = None, 200  # Changed meanwhile.
        raise Offline

    async def before(self, first, count):
        """Up to `count` messages just before number `first`, and whether the history starts there."""
        found, span, budget = [], max(2 * count, 100), 40
        while first > 0 and budget:
            since, part = max(0, first - 1 - span), []
            at = since
            while budget:
                budget -= 1
                page = await self.fetch(at)
                part += [m for m in page["messages"] if m["id"] < first]
                part = part[-count - 1:]
                if not page["more"] or page["end"] >= first - 1:
                    break
                at = page["end"]
            else:
                break  # This part is not complete, so it would leave a hole.
            found = part + found
            if since == 0:
                return found[-count:], len(found) <= count
            if len(found) >= count:
                return found[-count:], False
            first = since + 1
            span *= 4  # Numbers can be far apart when the host shares many channels.
        return found[-count:], first <= 0

    async def history(self, before, limit):
        if self.last is None and self.status != "removed":  # Just joined or opened.
            try:
                await asyncio.wait_for(self.ready.wait(), 5)
            except asyncio.TimeoutError:
                raise SharedError(502, Guest.UNREACHABLE) from None
        if self.status == "removed":
            return {"messages": [], "more": False}
        if self.doubt is not None:
            raise SharedError(502, Guest.UNREACHABLE)
        rows = [m for m in self.messages.values() if before is None or m["id"] < before]
        more = len(rows) > limit or not self.complete
        rows = rows[-limit:]
        if len(rows) < limit and not self.complete:
            first = rows[0]["id"] if rows else before if before is not None else self.last + 1
            try:
                async with self.older:
                    earlier, start = await self.before(first, limit - len(rows))
                rows, more = [m for m in earlier if m["id"] not in self.gone] + rows, not start
            except Offline:
                if not rows:
                    raise SharedError(502, Guest.UNREACHABLE) from None
            except Refused as refused:
                self.refused(refused)
                if self.status == "removed":
                    return {"messages": [], "more": False}
                if not rows:
                    raise SharedError(502, Guest.UNREACHABLE) from None
        return {"messages": rows, "more": more}

    async def following(self, after, limit):
        """Up to `limit` messages after number `after`; `more`: newer ones follow. For a page that let them go."""
        if self.status == "removed":
            return {"messages": [], "more": False}
        if self.last is None or self.doubt is not None:
            raise SharedError(502, Guest.UNREACHABLE)
        if self.complete or (self.messages and next(iter(self.messages)) <= after):
            rows, more = [m for m in self.messages.values() if m["id"] > after], False
        else:
            try:
                async with self.older:
                    page = await self.fetch(after)
                    while page["more"] and not page["messages"]:  # only messages that can't be read, or deleted ones
                        page = await self.fetch(page["end"])
            except Offline:
                raise SharedError(502, Guest.UNREACHABLE) from None
            except Refused as refused:
                self.refused(refused)
                if self.status == "removed":
                    return {"messages": [], "more": False}
                raise SharedError(502, Guest.UNREACHABLE) from None
            rows, more = [m for m in page["messages"] if m["id"] not in self.gone], page["more"]
        return {"messages": rows[:limit], "more": more or len(rows) > limit}

    async def around(self, number, limit):
        """The messages on both sides of one message; none when it is not there any more. `older`: earlier ones follow."""
        before = await self.history(number + 1, limit // 2 + 1)
        if not before["messages"] or before["messages"][-1]["id"] != number:
            return {"messages": [], "more": False, "older": False}
        then = await self.following(number, limit - len(before["messages"]))
        return {"messages": before["messages"] + then["messages"], "more": then["more"], "older": before["more"]}

    # --- keeping up ---
    def keep(self, rows):
        for m in rows:
            self.messages[m["id"]] = m
            self.chars += len(m["text"])
        while len(self.messages) > KEEP or self.chars > KEEP_CHARS:
            self.chars -= len(self.messages.pop(next(iter(self.messages)))["text"])
            self.complete = False

    async def take(self, reply):
        """Applies one checked reply and tells the open pages what is new."""
        was = self.public()
        continuous = self.status == "live" and not getattr(self,"catching_up",False)
        self.catching_up = reply.get("more",False) and not continuous
        self.channel, self.owner, self.members = reply["channel"], reply["owner"], reply["members"]
        self.name = next((m["name"] for m in self.members if m["member_id"] == self.member_id), self.name)
        back = self.status != "live"
        self.allow_agents, self.agent_access, self.status = reply["allow_agents"], reply["agent_access"], "live"
        self.cards = reply.get("cards") or {}
        self.own = reply.get("own") or ""
        self.agent_zip = reply.get("agent_zip", False)
        self.agent_images = reply.get("agent_images", False)
        self.own_delete = reply.get("own_delete", False)
        self.once = reply.get("once", False)
        self.agent_tags = reply["agent_tags"]
        self.presence_version = reply.get("presence_version")
        self.presence_supported = isinstance(reply.get("presence"), dict)
        self.presence = reply["presence"] if self.presence_supported else {}
        self.states_supported = isinstance(reply.get("agent_states"), dict)
        self.agent_states = reply["agent_states"] if self.states_supported else {}
        self.clock = reply.get("now"), time.time()
        self.live_supported = reply.get("live",False)
        self.live_names = reply.get("live_names")
        signals = reply.get("signals")
        self.signals = {mid:(time.monotonic(),dict(typing=data.get("typing") is True,agents=data.get("agents")))
                        for mid,data in signals.items() if isinstance(data,dict)} if isinstance(signals,dict) else {}
        removed = [i for i in reply["removed"] if i not in self.gone]
        for number in removed:
            self.gone[number] = True
            old = self.messages.pop(number, None)
            if old:
                self.chars -= len(old["text"])
        while len(self.gone) > 20000:
            del self.gone[next(iter(self.gone))]
        reacted = {n: r for n, r in reply.get("reactions", {}).items() if n not in self.gone}
        for number, reactions in reacted.items():
            if number in self.messages:
                if reactions:
                    self.messages[number]["reactions"] = reactions
                else:
                    self.messages[number].pop("reactions", None)
        rows = [m for m in reply["messages"] if self.last is None or m["id"] > self.last]
        self.last = max(self.last or 0, reply["end"])
        self.revision = reply["revision"]
        self.keep(rows)
        previous=self.work_version
        self.work_version=reply.get("work_version")
        if self.work_version is not None and (back or previous!=self.work_version):
            await self.guest.send(dict(type="channel_work",channel=self.key,version=self.work_version))
        waiting, self.letters = self.letters, reply.get("letters") or 0
        if self.letters and waiting != self.letters:
            await self.guest.send(dict(type="letters",channel=self.key))
        shown, self.team = self.team, reply.get("team") or 0
        if shown != self.team:
            await self.guest.send(dict(type="team_work",channel=self.key))
        if back:  # the host is there (again): what waited for it goes now (workspace_teams.resend), and quick messages
            self.quick_wake.set()  # are asked for at once: a restarted host can't send one to a member that never asked
            await self.guest.send(dict(type="connected",channel=self.key))
        if reply.get("quick") and (self.quick is None or self.quick.done()):
            self.quick = asyncio.create_task(self.take_quick())
        if self.guest.local:
            if previous is None:
                reply["work_mentions"]=[]
            try:
                await self.guest.local.receive(self,reply,rows,continuous)
            except Exception as error:  # A full disk, for example. The messages below must reach the page all the same.
                log.warning("Agents of a team channel were left out: %s", type(error).__name__)
        self.ready.set()
        if was != self.public():
            if (was["channel"], was["owner"]) != (self.channel, self.owner):
                await self.guest.save_index()
            await self.guest.announce()
        if removed:
            await self.guest.send({"type": "shared_removed", "key": self.key, "ids": removed})
        if rows:
            await self.guest.send({"type": "shared_messages", "key": self.key, "messages": rows})
        if reacted:
            await self.guest.send({"type": "shared_reactions", "key": self.key,
                                   "reactions": {str(n): r for n, r in reacted.items()}})

    async def send_picture(self):
        """Gives the host this person's picture when it changed. A host without pictures shows letters."""
        picture = self.guest.picture()
        if self.picture is None and picture is None:
            me = next((m for m in self.members if m["member_id"] == self.member_id), {})
            if "avatar_rev" not in me:
                self.picture = (None,)
        if self.picture == (picture,):
            return
        try:
            if picture is None:
                await self.link.read("DELETE", "/avatar")
            else:
                await self.link.read("PUT", "/avatar", content=picture, headers={"Content-Type": "image/png"})
        except Refused as refused:
            if refused.status == 429:
                return  # The next round tries again.
        except Offline:
            return
        self.picture = (picture,)

    def refused(self, refused):
        """One refusal is not enough: a host that is just starting, or another program on its port, may give one.
        Only a refusal that is still there SURE seconds later ends the reading. Until then: offline."""
        if refused.status in (401, 403, 410):
            if self.doubt is None:
                self.doubt = time.monotonic()
            if time.monotonic() - self.doubt < SURE:
                self.status = "offline"
                if self.guest.local:
                    self.guest.local.reset(self.key)
                return
            # The credential stays until the person removes the channel: another program that answers on
            # this port for a while must not be able to end a membership.
            self.status = "removed"
            self.ended = "deleted" if refused.status == 410 else "removed"
            if self.ended == "deleted":  # this app's links for it go (workspace_teams.channel_gone)
                asyncio.get_running_loop().create_task(self.guest.send(dict(type="channel_deleted", channel=self.key)))
            if self.guest.local:
                self.guest.local.reset(self.key,True)
            self.messages.clear()
            self.members, self.chars, self.allow_agents, self.agent_access = [], 0, False, None
            self.ready.set()

    def went_back(self, reply):
        """The host's numbers only grow. Lower ones: its data was replaced by an older copy, so new messages get numbers
        that this computer has seen already and would leave out."""
        now, before = reply["revision"], self.revision
        return type(now) is int and type(before) is int and now < before

    async def start_again(self):
        ids = list(self.messages)
        self.messages, self.chars, self.gone, self.complete = {}, 0, {}, False
        self.last = self.revision = self.work_version = None
        await self.guest.send({"type": "shared_removed", "key": self.key, "ids": ids})

    async def follow(self):
        if self.work_version is None and self.guest.local:  # mentions in jobs while this app was closed are asked for too
            self.work_version = self.guest.local.work_seen(self.key)
        while True:
            try:
                if not self.ended:
                    await self.keep_up()
                return await self.say_heard()
            except Exception as error:  # A full disk, for example. Without this nobody would ask the host again.
                log.warning("Team channel starts again: %s", type(error).__name__)
                await asyncio.sleep(SURE)

    async def keep_up(self):
        """One request at a time, until the person leaves, is removed, or WingsDesk closes."""
        delay = 1
        lost_at = None
        while True:
            started = time.monotonic()
            self.wake.clear()
            try:
                if self.last is None:
                    reply = await self.newest()
                else:
                    reply = await self.fetch(self.last, WAIT if self.status == "live" else 0)
                    if self.went_back(reply):
                        await self.start_again()
                        continue
                quiet = reply["end"] == self.last and reply["revision"] == self.revision
                self.doubt, self.silent = None, False
                await self.take(reply)
                await self.send_picture()
                delay = 1
                lost_at = None
                # A host that answers at once without news must not keep this computer busy.
                await asyncio.sleep(1 if quiet and time.monotonic() - started < 1 else .02)
                continue
            except Refused as refused:
                self.silent = False
                self.refused(refused)
                await self.guest.announce()
                if self.status == "removed":
                    await self.guest.save_index()
                    return
                if self.doubt is not None:
                    await asyncio.sleep(SURE)
                    continue
            except Offline:
                if self.status == "live" and lost_at is None:
                    lost_at = time.monotonic()
                if self.doubt is not None and not self.silent:  # nobody is there to ask: the person must know
                    self.silent = True
                    await self.guest.announce()
            except Exception as error:  # Never print the reply: only the kind of error.
                log.warning("Team channel stopped for a moment: %s", type(error).__name__)
            if self.status in ("live", "connecting") or self.link.network and self.link.network.mismatch:
                self.status = "offline"
                if self.guest.local:
                    self.guest.local.reset(self.key)
                await self.guest.announce()
            try:
                # A random part, so many guests do not return in the same instant.
                elapsed = time.monotonic() - lost_at if lost_at is not None else None
                if elapsed is not None and elapsed < 60:
                    delay = min(delay, 4)
                await asyncio.wait_for(self.wake.wait(), retry_wait(delay, elapsed))
            except asyncio.TimeoutError:
                pass
            delay = min(delay * 2, RETRY_MAX)

    async def say_heard(self):
        """The receipt: goes out only once the end is saved here, and again until it arrives, also after a restart.
        Until then the host's computer keeps answering this one."""
        delay = 1
        while not self.heard and self.saved and self.link.network:
            if await self.guest.save_index():
                try:
                    await self.link.call("POST", "/heard", {})
                    self.heard = True
                except Refused as refused:  # an older version does not know it
                    self.heard = refused.status in (401, 403, 404, 405, 410)
                except Offline:
                    pass
                if self.heard:
                    await self.guest.save_index()
                    return
            # If only the answer to the receipt was lost, the host may never answer again. So ever more seldom.
            await asyncio.sleep(retry_wait(delay, None))
            delay = min(delay * 2, RECEIPT_MAX)

    async def take_quick(self):
        """Messages for editing a file together, on their own line so that nothing else holds them up."""
        after, delay = "", 1
        while True:
            began = time.monotonic()
            try:
                if self.status != "live":
                    raise Offline
                got = await self.link.call("GET", "/quick", params={"after": after, "wait": WAIT}, wait=WAIT)
                rows, after, delay = got.get("rows"), got.get("next"), 1
                if not isinstance(rows, list) or not isinstance(after, str) or len(after) > 40:
                    after = ""
                    raise Offline
                for row in rows:
                    if isinstance(row, dict) and isinstance(row.get("from"), str) and isinstance(row.get("body"), dict):
                        await self.guest.send(dict(type="quick", channel=self.key, sender=row["from"], body=row["body"]))
                if not rows and time.monotonic() - began < 1:
                    await asyncio.sleep(1)  # a host that answers at once without news
            except (Refused, Offline):
                if self.status != "live":  # a wake from before it went away again: it would only spin
                    self.quick_wake.clear()
                if not self.quick_wake.is_set():
                    try:
                        await asyncio.wait_for(self.quick_wake.wait(), retry_wait(delay, None))
                    except asyncio.TimeoutError:
                        pass
                delay = min(delay * 2, 10)
            except Exception as error:
                log.warning("A quick message was left out: %s", type(error).__name__)
                await asyncio.sleep(1)
            if self.quick_wake.is_set() and self.status == "live":
                # Back after an absence: ask at once. A host that started anew knows the position is not its own and
                # counts from its start again (quick.py), so the position stays: one it gave is never given twice.
                self.quick_wake.clear()
                delay = 1

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.follow())

    async def stop(self):
        tasks = [t for t in (self.task, self.quick) if t]
        self.task = self.quick = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def close(self):
        await self.stop()
        await self.link.client.aclose()


class Guest:
    """All memberships of this WingsDesk. `send` gives one event to every open page."""

    UNREACHABLE = "The person who shares this channel cannot be reached right now. Try again in a moment."

    REMOVED = "You are no longer in this channel."

    DELETED = "This channel was deleted."
    USERNAME = usernames.RULE

    def __init__(self, data_dir, send, *, transport=None, vault=CredentialStore, picture=lambda: None):
        self.data = Path(data_dir).resolve()
        self.index = self.data / "shared_channels.json"
        self.send, self.transport, self.vault = send, transport, vault
        self.picture = picture        # Returns this person's own picture, or None
        self.local = None
        self.all = {}
        self.pending_joins = {}
        self.unread = []              # Saved memberships whose credential could not be read this time
        self.change = asyncio.Lock()  # Join, leave, opening and closing happen one at a time.
        self.writing, self.saves = asyncio.Lock(), set()
        self.opened = self.closed = False

    def credentials(self, key):
        return self.vault(str(self.data / key))

    # --- saved memberships: the list holds no secret; each credential has its own private file ---
    def read_index(self):
        try:
            with self.index.open("rb") as stream:
                raw = stream.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise SharedError(503, "The team channel list is too large. Restore shared_channels.json "
                                       "from a backup and restart WingsDesk.")
        except FileNotFoundError:
            return []
        try:
            rows = json.loads(raw)["channels"]
        except (ValueError, KeyError, TypeError, RecursionError):
            rows = None
        good, seen = [], set()
        for row in rows if isinstance(rows, list) else []:
            if (isinstance(row, dict) and isinstance(row.get("key"), str) and KEY.fullmatch(row["key"])
                    and row["key"] not in seen and _id(row.get("member_id"))
                    and all(_line(row.get(k)) for k in ("name", "owner")) and _line(row.get("channel"), channel_name.MOST)):
                seen.add(row["key"])
                good.append(dict({k: row[k] for k in ("key", "member_id", "name", "channel", "owner")},
                                 channel_id=_id(row.get("channel_id")),
                                 **({"ended": row["ended"], "heard": row.get("heard") is True}
                                    if row.get("ended") in ("deleted", "removed") else {})))
        if not isinstance(rows, list) or len(good) != len(rows) or len(good) > CHANNELS:
            self.keep_damaged(raw)
        return good[:CHANNELS]

    def keep_damaged(self, raw):
        """An interrupted write can leave a partial backup with the right name."""
        base = f"{self.index.name}.damaged-{hashlib.sha256(raw).hexdigest()[:12]}"
        for i in range(100):
            copy = self.index.with_name(base if not i else f"{base}-{i}")
            try:
                with open(copy, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
            except FileExistsError:
                if copy.is_symlink() or not copy.is_file():
                    continue
                with copy.open("rb") as stream:
                    if stream.read(len(raw) + 1) != raw:
                        continue
            safe_db.tell("channels other people share with you")
            return
        raise OSError("Cannot preserve the damaged team channel list")

    def write_index(self, rows):
        self.data.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.data)  # Readable by this user only.
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump({"version": 1, "channels": rows}, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.index)
        finally:
            Path(name).unlink(missing_ok=True)

    async def save_index(self):
        """Whether it worked. A write that has begun ends, also if who asked for it stops: two at once could leave the older list."""
        task = asyncio.create_task(self._save_index())
        self.saves.add(task)
        task.add_done_callback(self.saves.discard)
        return await asyncio.shield(task)

    async def _save_index(self):
        async with self.writing:
            rows = [m.row() for m in self.all.values() if m.saved] + self.unread
            try:
                await asyncio.to_thread(self.write_index, rows)
                return True
            except OSError:
                log.warning("The list of team channels could not be saved")
                return False

    async def open(self):
        """Returns to saved memberships. Does nothing, and loads no network code, when there are none."""
        if self.opened:
            return
        async with self.change:
            if self.opened or self.closed:
                return
            try:
                rows = await asyncio.to_thread(self.read_index)
            except OSError:  # Not an empty list: the next save would lose every membership.
                raise SharedError(503, "The list of channels other people share with you can’t be read. Check that you "
                                       f"may open {self.index}, then start WingsDesk again.") from None
            for row in rows:
                try:
                    saved = await asyncio.to_thread(self.credentials(row["key"]).read)
                except OSError:
                    self.unread.append(row)
                    self.tell_lost(row)
                    continue
                if not saved or not _saved_url(saved["url"]) or not _TOKEN.fullmatch(saved["token"]):
                    self.tell_lost(row)
                    continue  # No usable credential: nobody is contacted.
                link = await asyncio.to_thread(Link, saved["url"], saved["token"], self.transport)
                member = self.all[row["key"]] = Membership(self, row["key"], link, row)
                if row.get("ended"):
                    member.ended, member.heard, member.status = row["ended"], row["heard"], "removed"
                    member.ready.set()
            self.opened = True
            for member in self.all.values():
                if not member.heard:
                    member.start()

    @staticmethod
    def tell_lost(row):
        safe_db.tell(f"your key for #{row['channel']} (ask {row['owner']} for a new invite code)")

    async def close(self):
        async with self.change:
            self.closed = True
            self.pending_joins.clear()
            if self.local:
                for key in self.all:
                    self.local.reset(key)
            await asyncio.gather(*(m.close() for m in self.all.values()), return_exceptions=True)
            # Only now, when nobody can save any more: the list on the disk would become empty.
            await asyncio.gather(*self.saves, return_exceptions=True)
            self.all = {}

    # --- what the page asks for ---
    def channels(self):
        return [m.public() for m in self.all.values()]

    async def announce(self):
        await self.send({"type": "shared_channels", "channels": self.channels()})

    def nudge(self):
        """A page was opened or reloaded: try the silent hosts again now."""
        for member in self.all.values():
            if member.status == "offline":
                member.wake.set()

    def get(self, key):
        member = self.all.get(key)
        if member is None:
            raise SharedError(404, "This team channel is no longer on this computer.")
        return member

    @staticmethod
    def explain_invite(refused):
        if refused.status == 409:
            return SharedError(409, "That username is already used or reserved in this channel. Try another one.",
                               reason="name")
        if refused.status == 422:
            return SharedError(422, Guest.USERNAME, reason="name")
        if refused.status == 429:
            return SharedError(429, "Too many tries. Wait a minute, then try again.")
        return SharedError(410, "This invite has expired, was cancelled or was already used. Ask for a new one.")

    async def ask_host(self, link, secret):
        raw = await link.call("POST", "/preview", {"invite": secret})
        if link.network and raw.get("channel_id") != link.network.destination.channel:
            raise SharedError(409, "The channel does not match this invite.")
        return {"channel": _need(_line(raw.get("channel"), channel_name.MOST)), "owner": _need(_line(raw.get("owner"))),
                "channel_id": _id(raw.get("channel_id")), "member_count": _number(raw.get("member_count")),
                "retry_join": raw.get("retry_join") is True}

    async def with_invite(self, invite, work):
        """Asks a host that this person has not joined."""
        url, secret = parse_invite(invite)
        link = await asyncio.to_thread(Link, url, "", self.transport)
        try:
            return await work(link, secret)
        except Refused as refused:
            raise self.explain_invite(refused) from None
        except Offline:
            raise SharedError(502, self.UNREACHABLE) from None
        finally:
            await link.client.aclose()

    async def preview(self, invite):
        found = await self.with_invite(invite, self.ask_host)
        return {k: found[k] for k in ("channel", "owner", "member_count") if found[k] is not None}

    async def name(self, invite, name):
        """Whether a username is free in the channel of this invite."""
        async def ask(link, secret):
            raw = await link.call("POST", "/name", {"invite": secret, "name": name})
            if raw.get("available") is True:
                return {"available": True}
            if raw.get("available") is not False:
                raise Offline
            reason, suggestion = raw.get("reason"), raw.get("suggestion")
            answer = {"available": False, "reason": reason if reason in ("reserved", "invalid") else "taken"}
            if isinstance(suggestion, str) and _USERNAME.fullmatch(suggestion):
                answer["suggestion"] = suggestion
            return answer
        parse_invite(invite)
        if not isinstance(name, str) or not _USERNAME.fullmatch(name):
            return {"available": False, "reason": "invalid"}
        return await self.with_invite(invite, ask)

    async def join(self, invite, name, agents=None):
        selected = self.local.check([] if agents is None else agents) if self.local else {}
        url, secret = parse_invite(invite)
        if not isinstance(name, str) or not _USERNAME.fullmatch(name):
            raise SharedError(422, self.USERNAME, reason="name")
        async with self.change:
            if self.closed:
                raise SharedError(503, "WingsDesk is closing.")
            if len(self.all) + len(self.unread) >= CHANNELS:
                raise SharedError(409, "You’ve reached the limit for team channels. Leave one first.")
            link, member = await asyncio.to_thread(Link, url, "", self.transport), None
            try:
                attempt = (url, secret, name)
                pending = self.pending_joins.get(attempt)
                found = pending[0] if pending else await self.ask_host(link, secret)
                # Before the invite is used up: a second membership would show everything twice.
                for known in [m for m in self.all.values() if found["channel_id"] and m.channel_id == found["channel_id"]]:
                    if known.status != "removed" and (known.status == "live" or not await self.ended(known, url)):
                        raise SharedError(409, "You are already in this channel.", reason="member")
                payload = {"invite": secret, "name": name}
                if found.get("retry_join"):
                    # Keep the key only in memory for an ambiguous network outcome.
                    if not pending:
                        if len(self.pending_joins) >= CHANNELS:
                            self.pending_joins.pop(next(iter(self.pending_joins)))
                        pending = self.pending_joins[attempt] = (found, secrets.token_hex(32))
                    payload["retry_key"] = pending[1]
                try:
                    raw = await link.call("POST", "/join", payload)
                except Refused:
                    self.pending_joins.pop(attempt, None)
                    raise
                token = raw.get("token")
                if not isinstance(token, str) or not _TOKEN.fullmatch(token):
                    raise Offline
                link._token = token
                try:
                    row = {"member_id": _need(_id(raw.get("member_id"))), "name": name,
                           "channel": _need(_line(raw.get("channel"), channel_name.MOST)), "owner": _need(_line(raw.get("owner"))),
                           "channel_id": _id(raw.get("channel_id")) or found["channel_id"]}
                except Offline:
                    try:  # Do not stay behind as a member nobody can use.
                        await link.call("POST", "/leave", {})
                    except (Refused, Offline):
                        pass
                    raise
                key = PREFIX + secrets.token_hex(8)
                try:
                    await asyncio.to_thread(self.credentials(key).save, url, token)
                    saved = True
                except OSError:
                    saved = False  # No private storage here: the membership lasts until WingsDesk closes.
                member = self.all[key] = Membership(self, key, link, row, saved)
                self.pending_joins.pop(attempt, None)
                self.unread = [r for r in self.unread if not r["channel_id"] or r["channel_id"] != row["channel_id"]]
            except Refused as refused:
                raise self.explain_invite(refused) from None
            except Offline:
                raise SharedError(502, self.UNREACHABLE) from None
            finally:
                if member is None:
                    await link.client.aclose()
            saved = await self.save_index() and saved
            if selected:
                self.local.add(member.key,selected)
            member.start()
        await self.announce()
        return {"channel": member.public(), "saved": saved}

    def current(self, key):
        member = self.get(key)
        if member.status == "removed":
            raise SharedError(410, self.DELETED) if member.ended == "deleted" else SharedError(403, self.REMOVED)
        if member.doubt is not None:  # nothing goes out or is shown until the host has confirmed the membership
            raise SharedError(502, self.UNREACHABLE)
        return member

    async def end(self, member, refused):
        """The host has said for certain that this person is no member any more."""
        await member.stop()
        member.doubt = time.monotonic() - SURE
        member.refused(refused)
        await self.announce()
        await self.save_index()
        member.start()  # tells the host that this is known now

    async def ended(self, member, url):
        """Removed while this computer was away: asks at the address of a new invite, with the old key. Only the same
        host, known by its certificate, ever gets that key."""
        if member.link.network and url.startswith("https://"):
            if network.Destination.decode(url, saved=True)[0].pin != member.link.network.destination.pin:
                return False
        elif url != member.link.url:
            return False
        link = await asyncio.to_thread(Link, url, member.link._token, self.transport)
        try:
            await link.call("GET", "/sync", params={"since": member.last or 0})
            return False
        except Offline:
            return False
        except Refused as refused:
            if refused.status not in (401, 403, 410):
                return False
            answer = refused
        finally:
            await link.client.aclose()
        await self.end(member, answer)
        return True

    async def reconnect(self, key, invite):
        url, _ = parse_invite(invite)
        async with self.change:
            member = self.get(key)
            if member.status == "removed":
                raise SharedError(403, self.REMOVED)
            old = member.link
            if not old.network or not url.startswith("https://"):
                raise SharedError(409, "This membership needs its original connection.")
            dest, _ = network.Destination.decode(url, saved=True)
            if old.network.destination.pin != dest.pin or dest.channel != member.channel_id:
                raise SharedError(409, "Different host or channel. Your membership was not changed.", reason="identity")
            link = Link(url, old._token)
            try:
                try:
                    result = await link.call("GET", "/sync", params={"since":member.last or 0})
                except Offline:
                    if link.network.mismatch:
                        raise SharedError(409, "Host identity does not match.", reason="identity") from None
                    raise
                except Refused as refused:
                    if refused.status not in (401, 403, 410):
                        raise
                    await self.end(member, refused)
                    if member.ended == "deleted":
                        raise SharedError(403, f"{member.owner} deleted this channel.") from None
                    raise SharedError(403, f"{member.owner} removed you from this channel. The code is still good: "
                                           "close this, then choose + and Join a team channel.") from None
                if result.get("channel_id") != member.channel_id:
                    raise SharedError(409, "Different channel.")
                await member.stop()
                if member.saved:
                    try:
                        await asyncio.to_thread(self.credentials(key).save, url, old._token)
                    except OSError:
                        member.start()
                        raise SharedError(503, "Could not save the new address.") from None
                member.link = link
                member.status = "connecting"
                member.start()
            finally:
                await (old if member.link is link else link).client.aclose()
            return {"ok":True}

    async def post(self, key, text, client_id, files=None, reply_to=None, agent_id=None, tags=None):
        member, text, files = self.current(key), "" if text is None else text, files or []
        if (not isinstance(text, str) or len(text) > TEXT or not _id(client_id) or not isinstance(files, list)
                or len(files) > FILES or not all(isinstance(f, str) and _FILE.fullmatch(f) for f in files)
                or not (text.strip() or files) or reply_to is not None and not _number(reply_to)):
            raise SharedError(422, TOO_LONG)
        body = {"text": text, "client_id": client_id}
        if agent_id:
            body["agent_id"] = agent_id
        if files:
            body["file_ids"] = files
        if reply_to:
            body["reply_to"] = reply_to
        if tags := tagging.shape(tags):
            body["refs"] = tags
        try:
            try:
                raw = await member.link.call("POST", "/messages", body)
            except Refused as refused:
                if refused.status != 422 or not body.pop("refs", None):
                    raise
                raw = await member.link.call("POST", "/messages", body)  # a host before tags: send the text alone
            # Only returned to the sender. The long poll delivers it in order with everyone else's.
            return {"message": _need(_message(raw.get("message"), member.channel))}
        except Refused as refused:
            if refused.status in (401, 403, 410):
                await member.stop()
                member.refused(refused)
                await self.announce()
                if member.status != "removed":
                    member.start()  # asks again and finds out
                    raise SharedError(502, self.UNREACHABLE) from None
                raise SharedError(403, self.REMOVED) from None
            if refused.status == 404 and (files or reply_to):
                raise SharedError(404, "The attached file or the message you reply to is no longer available.") from None
            if refused.status == 409:
                raise SharedError(409, "This message was already sent and then removed.") from None
            if refused.status == 429:
                raise SharedError(429, "Too many messages at once. Try again in a moment.") from None
            raise SharedError(422, "The channel did not accept this message.") from None
        except Offline:
            raise SharedError(502, self.UNREACHABLE) from None

    async def remove_message(self, key, number):
        member = self.current(key)
        if member.status != "live" or member.doubt is not None:
            raise SharedError(409, "Reconnect to the host before deleting this message.")
        if not member.own_delete:
            raise SharedError(409, "The host needs to update WingsDesk to let members delete messages.")
        if not _number(number):
            raise SharedError(422, "Invalid message number.")
        try:
            result = await member.link.call("POST", f"/messages/{number}/remove", {})
        except Refused as error:
            raise SharedError(409, "Only your own available messages can be deleted.") from error
        if result.get("removed") != number:
            raise Offline
        member.wake.set()
        return {"removed": number}

    async def own(self, key, action, data):
        """What a co-owner does on the host's computer besides orders and answers, see server/co_owner.py there."""
        member = self.current(key)
        if member.status != "live" or member.doubt is not None:
            raise SharedError(409, "Reconnect to the host first.")
        if not isinstance(action, str) or data is not None and not isinstance(data, dict):
            raise SharedError(422, "Invalid request")
        try:
            reply = await member.link.call("POST", "/own", {"action": action, "data": data or {}}, total=30)
        except Refused as error:
            member.wake.set()
            raise SharedError(*{403: (403, f"Only {member.owner} can do this: you have no full system access to that computer now."),
                                404: (404, f"{member.owner} has another version of WingsDesk, which can’t do this. Update both."),
                                429: (429, "Too many requests at once. Try again in a moment.")}.get(
                                    error.status, (422, "The host did not accept this."))) from error
        except Offline:
            raise SharedError(502, self.UNREACHABLE) from None
        if action != "look":
            member.wake.set()
        if "problem" in reply:
            raise SharedError(409, _line(reply["problem"], 400) or "The host did not accept this.")
        return {"result": reply.get("result")}

    async def decide(self, key, number, choice, other):
        """A co-owner's answer to a question of the host's agent. The host looks at the access again."""
        member = self.current(key)
        if member.status != "live" or member.doubt is not None:
            raise SharedError(409, "Reconnect to the host before answering.")
        if (answer := card_answer({k: v for k, v in (("choice", choice), ("other", other)) if v is not None})) is None:
            raise SharedError(422, "Choose an answer, or type one with at most 2,000 characters.")
        try:
            result = await member.link.call("POST", f"/messages/{number}/decide", {"other" if answer[1] else "choice": answer[0]})
        except Refused as error:
            member.wake.set()
            raise SharedError(*{403: (403, f"Only {member.owner} can answer this: you have no full system access to that computer now."),
                                404: (404, "This question is no longer available."),
                                429: (429, "Too many answers at once. Try again in a moment."),
                                507: (507, f"{member.owner}’s computer could not save your answer. Try again.")}.get(
                                    error.status, (422, "The channel did not accept this answer."))) from error
        except Offline:
            raise SharedError(502, self.UNREACHABLE) from None
        member.wake.set()
        if not isinstance(result.get("chosen"), str):
            raise SharedError(502, self.UNREACHABLE)
        return {"chosen": result["chosen"], "custom": result.get("custom") is True, "by": _line(result.get("by")) or "",
                "by_id": _id(result.get("by_id")), "already": result.get("already") is True}

    async def react(self, key, number, emoji):
        """One reaction of this person on a message of the channel; the same emoji again takes it back."""
        from wingsdesk.reactions import reaction_emoji
        member = self.current(key)
        if member.status != "live" or member.doubt is not None:
            raise SharedError(409, "Reconnect to the host before reacting.")
        if not _number(number) or reaction_emoji(emoji) is None:
            raise SharedError(422, "Choose one emoji.")
        try:
            result = await member.link.call("POST", "/react", {"id": number, "emoji": emoji})
        except Refused as error:
            if error.status == 404:
                raise SharedError(409, "The host does not have this message any more, or needs to update WingsDesk.") from error
            raise SharedError(422, "The channel did not accept this reaction.") from error
        except Offline:
            raise SharedError(502, self.UNREACHABLE) from None
        reactions = _reactions(result.get("reactions"))
        if number in member.messages:
            if reactions:
                member.messages[number]["reactions"] = reactions
            else:
                member.messages[number].pop("reactions", None)
        member.wake.set()
        return {"reactions": reactions}

    async def upload(self, key, content_type, length, chunks):
        """Passes the page's form on to the host unopened, so no part of the file is kept here."""
        member = self.current(key)
        if not _FORM.fullmatch(content_type or "") or not re.fullmatch(r"[0-9]{1,15}", length or ""):
            raise SharedError(400, "Invalid request")
        if int(length) > FILE_BYTES:
            raise SharedError(413, "This file is too big for this channel.")
        try:
            async with member.transfers:
                # The connection refuses to send more, or fewer, bytes than the length says.
                raw = await member.link.call("POST", "/upload", total=FILE_TIME, content=chunks,
                                             headers={"Content-Type": content_type, "Content-Length": length})
            return {"file": _need(_file(raw.get("file")))}
        except Refused as refused:
            status, text = {
                403: (403, self.REMOVED), 413: (413, "This file is too big for this channel."),
                429: (429, "Too many files at once. Try again in a moment."),
                507: (507, "There is no space left for files in this channel."),
            }.get(refused.status, (422, "The channel did not accept this file."))
            raise SharedError(status, text) from None
        except Offline:
            raise SharedError(502, self.UNREACHABLE) from None

    async def download(self, key, file_id):
        import httpx
        member = self.current(key)
        if not _FILE.fullmatch(file_id):
            raise SharedError(404, "This file is not available.")
        name = next((f["name"] for m in member.messages.values() for f in m.get("attachments", ())
                     if f["file_id"] == file_id), "file")
        link, found = member.link, None
        await member.transfers.acquire()
        try:
            request = link.client.build_request("GET", "/files/" + file_id, headers=link.headers())
            async with asyncio.timeout(TIMEOUT + 1):
                found = Download(await link.client.send(request, stream=True), name, member.transfers)
            link.check(found.response.status_code)
            if (found.size or 0) > FILE_BYTES:
                raise Offline
            return found
        except BaseException as error:
            if found:
                await found.close()
            else:
                member.transfers.release()
            if isinstance(error, Refused):
                raise SharedError(404, "This file is not available.") from None
            if isinstance(error, (httpx.HTTPError, TimeoutError, RuntimeError, Offline)):
                raise SharedError(502, self.UNREACHABLE) from None
            raise

    async def member_picture(self, key, member_id):
        member = self.current(key)
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", member_id):
            raise SharedError(404, "No picture")
        try:
            picture = await member.link.read("GET", "/avatars/" + member_id, most=PICTURE_BYTES)
        except (Refused, Offline):
            picture = b""
        if not is_picture(picture):
            raise SharedError(404, "No picture")
        return picture

    async def history(self, key, before, limit):
        return await self.get(key).history(before, limit)

    async def ask_for_agent(self, key, agent_id):
        """Asks the host for permission to use one agent. Only the host decides."""
        member = self.current(key)
        row = next((a for a in member.agent_access or [] if a["id"] == agent_id), None)
        if row is None:
            raise SharedError(404, "This agent is not running now.")
        try:
            state = (await member.link.call("POST", f"/agents/{agent_id}/request", {})).get("state")
        except Refused as refused:
            if refused.status == 404:
                raise SharedError(404, "This agent is not running now.") from None
            if refused.status == 429:
                raise SharedError(429, "You asked a moment ago. Wait a minute, then ask again.") from None
            member.wake.set()  # Reading finds out whether this person was removed.
            raise SharedError(502, "Not asked. Try again in a moment.") from None
        except Offline:
            raise SharedError(502, self.UNREACHABLE) from None
        if state not in ("waiting", "allowed", "declined"):
            raise SharedError(502, self.UNREACHABLE)
        for a in member.agent_access or []:
            if a["id"] == agent_id:
                a["state"] = state
        await self.announce()
        return {"state": state}

    async def leave(self, key, forget=False):
        """Tells the host first. `forget` is the person's second confirmation, for a host that does not answer."""
        async with self.change:
            member = self.get(key)
            await member.stop()
            reached = True
            try:
                await member.link.call("POST", "/leave", {})
            except Refused as refused:
                if refused.status not in (401, 403, 410):
                    member.start()
                    raise SharedError(502, "You are still in this channel. Try again in a moment.") from None
            except Offline:
                if not forget and member.status != "removed":
                    member.start()
                    raise SharedError(502, self.UNREACHABLE, unreachable=True) from None
                reached = False
            if self.local:
                self.local.reset(key,True)
            del self.all[key]
            kept = not await self.save_index()
            try:
                await asyncio.to_thread(self.credentials(key).clear)
                kept = False    # without its key the list can't bring it back
            except OSError:
                log.warning("A saved channel membership could not be removed")
            if kept:
                self.all[key] = member
                if not reached:
                    member.start()
                    raise SharedError(503, f"{member.owner}’s computer can’t be reached, and this computer could not take the "
                                           "channel off your list. So nothing has changed. Check the free disk space, then try again.")
                member.status, member.heard = "removed", True
                await self.announce()
                raise SharedError(503, "You are out of this channel, but this computer could not save that, so it stays in "
                                       "your list. Check the free disk space, then remove it again.")
            await member.link.client.aclose()
        await self.announce()
        return {"ok": True}
