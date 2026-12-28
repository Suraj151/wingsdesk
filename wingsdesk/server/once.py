"""The same request sent again is done once: a lost answer and another click, a page that asks again after a restart.

The page gives every action of a person its own id and sends it again with the same action (static/core.js, Once). It travels
as `client_id`. What was made keeps a mark of it, in the same write, so a repeat finds it after a restart too. Only
routes that make something use this: job, rule, scheduled message, file, invitation link, suggested change, job message.
"""
import hashlib
import json

from fastapi import HTTPException

LONGEST = 128


class Reused(HTTPException):
    """The page drops the id after a 409, so its next try is a new request."""
    def __init__(self):
        super().__init__(409, "This was sent before with other words. Try again.")


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=True, sort_keys=True).encode()).hexdigest()


def client_id(data):
    """The id in a request, or None from an older page, an agent or a script: then everything is as before."""
    key = data.get("client_id")
    if key is not None and (not isinstance(key, str) or not 0 < len(key) <= LONGEST):
        raise HTTPException(422, "Invalid client_id")
    return key


def mark(who, data):
    """What an item keeps of its request: who sent it with which id, and a check of the words. The id itself is not kept, as
    all members can read an item. `who` is a verified member id, never a name: the same id of somebody else is another one."""
    key = client_id(data)
    if key is not None:
        return digest(who, key)[:32] + "." + digest({k: v for k, v in data.items() if k != "client_id"})[:16]


def find(rows, request, gone=lambda row: False):
    """What this request made already, if it was not removed since."""
    if request:
        sent = request.partition(".")[0]
        for row in reversed(rows):
            made = row.get("request")
            if isinstance(made, str) and made.partition(".")[0] == sent and not gone(row):
                if made != request:
                    raise Reused
                return row


def plain(item):
    """An item without the notes of this module, for an answer."""
    return {k: v for k, v in item.items() if k not in ("repeated", "unfinished")}
