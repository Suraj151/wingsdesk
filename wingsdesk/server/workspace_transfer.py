"""A copy is one version-checked change. Only the transport splits it into blocks."""
import asyncio
import base64
import hashlib
import secrets
import time

from fastapi import HTTPException

from .workspace_files import TRANSFER, check, parts, payload

BLOCK = 1024 * 1024
PIECE = 64 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else ""


def hashes(raw):
    return [digest(raw[i:i + PIECE]) for i in range(0, len(raw or b""), PIECE)]


def delta(raw, previous):
    check(isinstance(previous, list) and len(previous) <= TRANSFER // PIECE
          and all(isinstance(h, str) and len(h) == 64 for h in previous), "Invalid block list")
    positions = {h: i for i, h in enumerate(previous)}
    layout = [positions.get(h) for h in hashes(raw)]
    return layout, b"".join(raw[i * PIECE:(i + 1) * PIECE] for i, ref in enumerate(layout) if ref is None)


def rebuild(old, file, literals):
    size, layout = file.get("size"), file.get("layout")
    check(type(size) is int and 0 <= size <= TRANSFER and isinstance(layout, list)
          and len(layout) == (size + PIECE - 1) // PIECE, "Invalid file layout")
    cursor, result = 0, bytearray()
    for ref in layout:
        length = min(PIECE, size - len(result))
        if ref is None:
            block = literals[cursor:cursor + length]
            cursor += length
        else:
            check(type(ref) is int and 0 <= ref < TRANSFER // PIECE and old is not None, "Invalid reference")
            block = old[ref * PIECE:ref * PIECE + length]
        check(len(block) == length, "Incomplete block", 409)
        result.extend(block)
    check(cursor == len(literals) and digest(result) == file.get("digest"), "Incomplete transfer", 409)
    return bytes(result)


def snapshot(gate, link, member, path, limit=((), ())):
    parts(path)
    with gate.reading(link, member) as tx:
        rights = tx.rights(member, limit)
        check(rights["read"] and rights["review"] == "full", "Full access required for file transfer", 403)
        check(tx.tree.allowed([path]), "File unavailable", 403)
        value, _ = tx.tree.snapshot(path, transfer=True)
        return None if value is None else payload(value)


class Uploads:
    """Bounded, volatile staging. Partial files never enter the workspace."""
    def __init__(self):
        self.pending = {}
        self.cleanup = None

    def expire(self):
        self.cleanup = None
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if now - v[0] < 90}
        if self.pending:
            self.cleanup = asyncio.get_running_loop().call_later(15, self.expire)

    def accept(self, key, ticket, body):
        now = time.monotonic()
        self.pending = {k: v for k, v in self.pending.items() if now - v[0] < 90}
        token = body.get("upload")
        check(isinstance(token, str) and len(token) == 32)
        key = (*key, token)
        encoded = body.get("block")
        check(isinstance(encoded, str) and len(encoded) <= 1400000)
        raw = base64.b64decode(encoded, validate=True)
        check(len(raw) <= BLOCK)
        offset = body.get("offset")
        if offset == 0:
            check(len(self.pending) < 16, "Too many transfers", 429)
            self.pending[key] = now, ticket, bytearray()
        check(key in self.pending, "Transfer expired", 409)
        _, initial, buf = self.pending[key]
        check(ticket == initial and type(offset) is int and offset == len(buf), "Transfer changed", 409)
        check(len(buf) + len(raw) <= TRANSFER and
              sum(len(v[2]) for v in self.pending.values()) + len(raw) <= TRANSFER * 2,
              "Transfer limit reached", 413)
        buf.extend(raw)
        self.pending[key] = now, ticket, buf
        if self.cleanup is None:
            self.cleanup = asyncio.get_running_loop().call_later(90, self.expire)
        return {"offset": len(buf)}

    def take(self, key, token):
        check(isinstance(token, str))
        entry = self.pending.pop((*key, token), None)
        if not self.pending and self.cleanup:
            self.cleanup.cancel()
            self.cleanup = None
        check(entry and time.monotonic() - entry[0] < 90, "Transfer expired", 409)
        return entry[1], bytes(entry[2])


def versions(gate, link, member, paths, limit=((), ()), sizes=None):
    from .changes import ChangesError
    check(isinstance(paths, list) and 0 < len(paths) <= 64, "Invalid file list")
    for path in paths:
        parts(path)
    results = {}
    with gate.reading(link, member) as tx:
        rights = tx.rights(member, limit)
        check(rights["read"] and rights["review"] == "full", "Full access required", 403)
        allowed = tx.tree.allowed(paths)
        for path in paths:
            if path not in allowed:
                continue
            try:
                value, _ = tx.tree.snapshot(path, transfer=True)
                raw = None if value is None else payload(value)
                results[path] = digest(raw)
                if sizes is not None and raw is not None:
                    sizes[path] = len(raw)
            except (ChangesError, OSError, UnicodeError):
                continue
    return results


async def compare(access, channel, workspace, owner, asked):
    """Read-only, one way. Missing or inaccessible versions never authorize a write."""
    check(owner != access.who(channel)[1], "Choose another member")
    await access.copy(channel, workspace, owner)
    link = await access.linked(channel, workspace)

    def names():
        with access.gate.reading(link, None) as tx:
            until = time.monotonic() + 30
            found = list(tx.tree.walk_names(until, transfer=True))
            check(time.monotonic() < until, "Folder scan timed out. No files were copied.", 409)
            return found

    paths = await asyncio.to_thread(names)
    changed, skipped, same = [], [], 0
    for index in range(0, len(paths), 64):
        batch = paths[index:index+64]
        sizes = {}
        local = await asyncio.to_thread(versions, access.gate, link, None, batch, sizes=sizes)
        eligible = [p for p in batch if local.get(p)]
        remote = {}
        if eligible:
            _, reply = await access.call(channel, owner, "files", asked, workspace=workspace,
                                         what="transfer", paths=eligible)
            remote = reply.get("versions")
            check(isinstance(remote, dict), "Update the other app before comparing folders.", 409)
        for path in batch:
            version = remote.get(path)
            if not local.get(path) or not isinstance(version, str) or len(version) not in (0, 64):
                skipped.append(path)
            elif version == local[path]:
                same += 1
            else:
                changed.append(dict(path=path, source=local[path], destination=version, size=sizes[path]))
    check(await access.linked(channel, workspace) == link, "Folder moved. Compare again.", 409)
    return dict(changed=changed, skipped=skipped, same=same)


async def send(access, channel, workspace, owner, path, agent, asked, expected=None, expected_source=None):
    check(owner != access.who(channel)[1], "Choose another member")
    await access.copy(channel, workspace, owner)
    link = await access.linked(channel, workspace)
    raw = await asyncio.to_thread(snapshot, access.gate, link, None, path)
    check(raw is not None, "Source file missing", 404)
    source = await asyncio.to_thread(digest, raw)
    check(expected_source is None or source == expected_source, "Source changed. Compare again.", 409)

    async def request(**fields):
        _, reply = await access.call(channel, owner, "files", asked, workspace=workspace,
                                     what="transfer", path=path, **fields)
        return reply

    async def remote(compare=None):
        reply = await request(compare=compare)
        value = reply.get("version")
        if not isinstance(value, str) or len(value) not in (0, 64):
            raise HTTPException(502, "Destination version unavailable")
        return value, reply.get("hashes", [])

    version, previous = await remote(expected)
    if expected is None or version == source:
        return dict(source=source, destination=version, size=len(raw), transferred=0, matched=source == version)
    check(expected == version, "Destination changed. Check versions again.", 409)
    token = secrets.token_hex(16)
    layout, literals = await asyncio.to_thread(delta, raw, previous)
    for start in range(0, max(len(literals), 1), BLOCK):
        block = literals[start:start + BLOCK]
        response = await request(upload=token, offset=start, block=base64.b64encode(block).decode("ascii"))
        check(response.get("offset") == start + len(block), "Transfer incomplete", 409)
    check(await access.linked(channel, workspace) == link and
          digest(await asyncio.to_thread(snapshot, access.gate, link, None, path)) == source,
          "Source changed. Check versions again.", 409)
    files = [dict(path=path, op="transfer", upload=token, version=version, digest=source, layout=layout, size=len(raw))]
    await access.change(channel, workspace, owner, files, "Copy from linked workspace", agent, asked)
    check((await remote())[0] == source, "Destination could not be verified", 409)
    return dict(source=source, destination=source, size=len(raw), transferred=len(literals), matched=True)
