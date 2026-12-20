"""Local models that the owner adds on the Agents page: their entries in config.local.toml, and a short test of one.

The file may hold the owner's own notes and settings. So only one entry is added or taken out, and the result is read
again before it is saved: if anything else would change, nothing is written.
"""
from __future__ import annotations

import http.client
import json
import os
from pathlib import Path
import re
import socket
import ssl
import threading
import time
import tomllib
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from wingsdesk.server.work_store import replacing

COLORS = ("#8b5cf6", "#f97316", "#06b6d4", "#ec4899", "#84cc16", "#eab308")
RESERVED = {"all", "agents", "both", "everyone", "here", "human", "me", "none", "system", "user", "you"}
BROKEN = ("The settings file config.local.toml has a mistake in it, so nothing was changed. "
          "Correct the file, or move it away, and try again.")
LIMIT = 2_000_000  # bytes of one answer
lock = threading.RLock()  # one change of the file, or one start or stop, at a time


class ModelError(ValueError):
    """Said to the owner as it is. `field`: the box it belongs to."""

    def __init__(self, text, field=None):
        super().__init__(text)
        self.field = field


# --- What the owner types ---

def line(value, field, what, limit):
    value = value.strip() if isinstance(value, str) else ""
    if not value:
        raise ModelError(f"Write {what}.", field)
    if len(value) > limit or not value.isprintable():
        raise ModelError(f"Write {what} in one line, with at most {limit} characters.", field)
    return value


def names(value):
    """(name for @, name to show) for what was typed: "My model" is called with @my-model."""
    label = line(value, "name", "a name", 40)
    if not re.fullmatch(r"[A-Za-z0-9 ._-]+", label) or not re.match(r"[A-Za-z0-9]", label):
        raise ModelError("Use only the letters a to z, numbers, spaces and - in the name. Begin with a letter or number.", "name")
    key = re.sub(r"[ ._-]+", "-", label.lower()).strip("-")
    return key, label


def free(key, taken):
    if key in RESERVED:
        raise ModelError("That name has a meaning of its own in the chat. Choose another one.", "name")
    # "qwen-2" is how the app calls a second Qwen.
    number = re.fullmatch(r"(.+)-\d+", key)
    if key in taken or number and number[1] in taken or any(re.fullmatch(re.escape(key) + r"-\d+", t) for t in taken):
        raise ModelError("This name is already used. Choose another one.", "name")


def address(value):
    value = line(value, "address", "the address", 300)
    wrong = ModelError("That isn’t an address the app can use. It looks like http://localhost:11434/v1.", "address")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise wrong from None
    if (url.scheme not in ("http", "https") or not url.hostname or port == 0 or url.query or url.fragment
            or not value.isascii() or re.search(r"[\s\\<>\"'`{}|^]", value)):
        raise wrong
    if url.username is not None or url.password is not None:
        raise ModelError("Leave the user name and password out of the address.", "address")
    return re.sub(r"/(chat/completions|models)$", "", value.rstrip("/"))


def key_name(value):
    """The name of an environment variable. Somebody may paste the key itself: that is never stored or repeated."""
    if value in (None, ""):
        return ""
    value = value.strip() if isinstance(value, str) else "?"
    if value and not (re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", value) and os.environ.get(value, "").strip()):
        raise ModelError("The app doesn’t see a variable with that name. Write only its name here, never the key itself. "
                         "If you have just set it, close WingsDesk and open it again.", "key_env")
    return value


def secret(variable):
    return "".join(os.environ.get(variable, "").split()) if variable else ""


# --- config.local.toml ---

def quoted(value):
    """A TOML string. Its escapes are those of JSON, but for one character."""
    return json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")


def read(path):
    """(text, data) of the file. A missing file is an empty one."""
    try:
        text = Path(path).read_bytes().decode("utf-8")
        data = tomllib.loads(text)
    except FileNotFoundError:
        return "", {}
    except (OSError, ValueError, RecursionError):
        raise ModelError(BROKEN) from None
    if not isinstance(data.get("agents", {}), dict):
        raise ModelError(BROKEN)
    return text, data


def _save(path, old, new):
    path = Path(path)
    try:
        if path.exists():
            with replacing(path.with_name(path.name + ".previous"), "wb") as stream:
                stream.write(old.encode("utf-8"))
        with replacing(path, "wb") as stream:
            stream.write(new.encode("utf-8"))
    except (OSError, ValueError):
        raise ModelError("The settings file could not be saved. Nothing was changed. Is the disk full or the folder protected?") from None


def add(path, key, entry):
    with lock:
        text, data = read(path)
        if key in data.get("agents", {}):
            raise ModelError("This name is already used. Choose another one.", "name")
        end = "\r\n" if "\r\n" in text else "\n"
        block = [f"[agents.{key}]", *(f"{k} = {quoted(v)}" for k, v in entry.items())]
        new = text + (end if text and not text.endswith("\n") else "") + (end if text.strip() else "") + end.join(block) + end
        wanted = dict(data, agents=dict(data.get("agents", {}), **{key: entry}))
        _checked(new, wanted)
        _save(path, text, new)


def _checked(text, wanted):
    try:
        same = tomllib.loads(text) == wanted
    except ValueError:
        same = False
    if not same:
        raise ModelError("config.local.toml is written in a way the app can’t change safely, so nothing was changed. "
                         "Open the file in an editor and change it there.")


def _without(text, key):
    """The text without the entry. Notes and blank lines after its last setting stay: they may belong to the next one."""
    part = rf"(?:{re.escape(key)}|\"{re.escape(key)}\"|'{re.escape(key)}')"
    own = re.compile(rf"\s*\[\s*agents\s*\.\s*{part}\s*(?:\.[^\]]*)?\]\s*(?:#.*)?$")
    keep, inside, held = [], False, []
    for line in text.splitlines(keepends=True):
        if re.match(r"\s*\[", line):
            keep += held
            held, inside = [], bool(own.match(line.rstrip("\r\n")))
            if inside:
                continue
        if not inside:
            keep.append(line)
        elif not line.strip() or line.lstrip().startswith("#"):
            held.append(line)
        else:
            held = []
    return "".join(keep + held)


def remove(path, key, dry=False):
    with lock:
        text, data = read(path)
        if key not in data.get("agents", {}):
            raise ModelError("This model is not in your settings any more.")
        agents = {k: v for k, v in data["agents"].items() if k != key}
        wanted = dict(data, agents=agents)
        new = _without(text, key)
        if not agents and not re.search(r"(?m)^\s*\[\s*agents\s*\]", new):
            del wanted["agents"]
        _checked(new, wanted)
        if not dry:
            _save(path, text, new)


# --- Test ---

class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # the answer 30x is then an error like any other


_open = urllib.request.build_opener(_Stay).open


def _ask(url, key, seconds, body=None):
    """The JSON answer. Raises what went wrong; `seconds` is for all of it, however slowly it comes."""
    end = time.monotonic() + seconds
    headers = {"Content-Type": "application/json", "User-Agent": "local-model-test"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(url, None if body is None else json.dumps(body).encode(), headers)
    got = bytearray()
    with _open(request, timeout=seconds) as answer:
        while part := answer.read1(65536):
            got += part
            if len(got) > LIMIT:
                raise ValueError("too long")
            if time.monotonic() > end:
                raise TimeoutError
    return json.loads(got)


SAID = dict(
    works="It works. The model answered.",
    off="Nothing answers at this address. Start the program that runs your model, then test again.",
    address="Something answers there, but it isn’t a model. Check the address. It often ends with /v1.",
    unknown="There is no computer with that name. Check the address.",
    model="The program runs, but it doesn’t have this model. Check the model’s name.",
    key="The model refused the access key.",
    nokey="The model asks for an access key. Write the name of the variable that holds it.",
    slow="The program runs, but the model took too long to answer. It may still be loading. Test again in a minute.",
    failed="The program runs, but the model reported an error. Look at the program that runs it.",
    choose="The program runs. Now write or choose a model.",
)


def _reason(exc):
    """The result for an error, and whether it came from a model server at all."""
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code in (401, 403):
            return "key"
        return "address" if exc.code < 400 or exc.code in (404, 405) else "failed"
    why = getattr(exc, "reason", exc)
    if isinstance(why, socket.gaierror):
        return "unknown"
    if isinstance(why, (TimeoutError, OSError)) and not isinstance(why, (http.client.HTTPException, ssl.SSLError)):
        return "off"
    return "address"


def test(base, model, variable, quick=5, patient=25):
    """{result, text, models}: plain words only. Neither the key nor an error text of the other side is passed on."""
    key, found = secret(variable), []

    def say(result):
        if result == "key" and not key:
            result = "nokey"
        return dict(result=result, text=SAID[result], models=found[:50])

    if not (key.isascii() and key.isprintable()):
        return say("key")
    listed = False
    try:
        rows = _ask(base + "/models", key, quick)["data"]
        found = [r["id"] for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str) and 0 < len(r["id"]) <= 200 and r["id"].isprintable()]
        listed = True
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as exc:
        reason = _reason(exc)
        # Some servers have no list. The question itself decides then.
        if not isinstance(exc, urllib.error.HTTPError) or reason in ("key", "failed") or exc.code < 400:
            return say(reason)
    if not model:
        return say("choose" if listed else "address")
    has = not listed or any(m == model or m.split(":")[0] == model for m in found)
    try:
        reply = _ask(base + "/chat/completions", key, patient,
                     dict(model=model, max_tokens=16, messages=[dict(role="user", content="Say OK.")]))
        if not isinstance(reply["choices"][0]["message"], dict):
            raise ValueError
    except urllib.error.HTTPError as exc:
        reason = _reason(exc)
        if reason == "key":
            return say(reason)
        if not has or exc.code == 404 and not listed and _names_model(exc):
            return say("model")
        return say(reason)
    except (OSError, http.client.HTTPException, ValueError, KeyError, IndexError, TypeError) as exc:
        why = getattr(exc, "reason", exc)
        return say("slow" if isinstance(why, TimeoutError) else "off" if isinstance(why, OSError) else "failed")
    return say("works")


def _names_model(exc):
    try:
        return "model" in json.dumps(json.loads(exc.read(20_000))).lower()
    except (OSError, ValueError, http.client.HTTPException):
        return False
