"""Text that can be saved and sent, for everything that comes in: requests, page events and agent tools.

A text cut in the middle of an emoji ends in half a character (a lone surrogate). JSON can carry it, UTF-8 can't: it can be
neither saved nor sent on. Each half becomes the replacement character, as browsers do it (String.toWellFormed).
"""
import json
import re

_HALF = re.compile("[\ud800-\udfff]")


def whole(value):
    """The same text, list or object without half characters. Whatever is fine already comes back as it is."""
    if isinstance(value, str):
        return _HALF.sub("\ufffd", value) if _HALF.search(value) else value
    if isinstance(value, dict):
        return {whole(k): whole(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [whole(v) for v in value]
    return value


def _refuse(name):
    raise ValueError(f"{name} is not JSON")


def loads(raw):
    """JSON from outside. ValueError also for NaN, Infinity and hundreds of levels: nobody could read them back."""
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw).decode(json.detect_encoding(raw), "replace")
    try:
        data = json.loads(raw, parse_constant=_refuse)
        return whole(data) if "\\ud" in raw or "\\uD" in raw else data
    except RecursionError:
        raise ValueError("Too many levels") from None
