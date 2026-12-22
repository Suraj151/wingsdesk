"""What agents answered in the chat when they were called from the discussion of a file.

Read from the messages of the channel each time, never kept a second time: a deleted answer is gone here too.
"""
import asyncio

from wingsdesk.server.store import reserved_channel
from wingsdesk.sharing.relay import targeted

DAY, LONGEST = 24 * 3600, 600  # how long an answer without reply_to is waited for; characters shown beside the file


def find(rows, mark):
    """`rows`, oldest first: {id, at, member, who, agent ("" for a person), text, reply_to, refs}. For each call about this file:
    every reply to it, and the first message of an agent that was called and gave no reply_to, unless it was asked again before."""
    found = []
    for n, call in enumerate(rows):
        tag = next((r for r in call["refs"] if r.get("file") == mark), None)
        if not tag or call["agent"]:
            continue
        done = set()
        for at, row in enumerate(rows[n + 1:], n + 1):
            key = row["member"], row["agent"]
            if not row["agent"] or row["reply_to"] not in (None, call["id"]):
                continue
            called = lambda m: targeted(m["text"], row["who"], row["agent"], m["member"] == row["member"])
            if row["reply_to"] is None:
                if key in done or not called(call):
                    continue
                done.add(key)
                if row["at"] - call["at"] > DAY or any(called(m) for m in rows[n + 1:at] if (m["member"], m["agent"]) != key):
                    continue
            done.add(key)
            text = row["text"].strip()
            found.append(dict(id=row["id"], call=call["id"], thread=tag.get("thread", ""), asked=call["at"], at=row["at"], who=row["who"],
                              member=row["member"], agent=row["agent"], reply=row["reply_to"] is not None,
                              text=text if len(text) <= LONGEST else text[:LONGEST].rstrip() + "…"))
    return found


def _row(m, member, who, agent, refs):
    return dict(id=m["id"], at=m.get("timestamp") or 0, member=member, who=who, agent=agent, text=m.get("text") or "",
                reply_to=m.get("reply_to"), refs=refs or [])


def _own(channel, people):
    """The messages of a channel on this computer, private or hosted here."""
    from wingsdesk.server import mcp_bridge, refs, state
    for m in state.store.get_since(-1, channel):
        member = m.get("owner_member_id") or m.get("member_id") or "owner"
        who = m.get("owner") or people.get(member, "")
        if m.get("origin") == "guest" or mcp_bridge._by_person(m):
            yield _row(m, member, who, "", refs.of(m))
        elif m.get("type", "chat") in ("chat", "decision") and m.get("origin") != "system" and m["sender"] != "system":
            yield _row(m, member, who, m["sender"], [])


async def _joined(channel, people, since):
    """Those of a channel of another host. Older ones than this app keeps are asked for, back to `since`."""
    from wingsdesk.server.routes import shared
    from wingsdesk.sharing.guest import SharedError
    at = shared.guest.current(channel)
    rows, more = [m for _, m in sorted(at.messages.items())], not at.complete
    first = rows[0]["id"] if rows and more else 0
    for _ in range(10):
        if not since or not more or rows and rows[0].get("timestamp", 0) < since - 3600:  # clocks differ
            break
        try:
            page = await at.history(rows[0]["id"] if rows else None, 100)
        except SharedError:  # away: what is here
            break
        rows, more = page["messages"] + rows, page["more"] and bool(page["messages"])
    return first, [_row(m, m.get("owner_member_id") or m.get("member_id"), m.get("owner") or people.get(m.get("member_id"), ""),
                        m["sender"].rpartition("/")[2] if m["kind"] == "agent" else "", m.get("refs")) for m in rows if m["kind"] != "system"]


async def of(channel, people, mark, since=0):
    """`first`: the oldest message that was looked at every time. The page keeps what it knows from before."""
    if reserved_channel(channel):
        first, rows = await _joined(channel, people, since)
    else:
        first, rows = 0, await asyncio.to_thread(lambda: list(_own(channel, people)))
    return {"first": first, "answers": await asyncio.to_thread(find, rows, mark)}
