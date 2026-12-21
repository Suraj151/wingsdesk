"""What a channel may be called: small letters, numbers and hyphens, up to 100 characters.

The page has the same rule in static/channels.js. "shared-" is kept for channels that other people share (sharing/guest.py).
"""
import re

MOST = 100
PATTERN = rf"[a-z0-9][a-z0-9-]{{0,{MOST - 1}}}"
JOINABLE = re.compile(PATTERN)               # as written in an invitation
OWN = re.compile(rf"(?!shared-){PATTERN}")   # a channel of this computer


def valid(name):
    return isinstance(name, str) and OWN.fullmatch(name) is not None
