"""Private login generation for local usage readings. No credentials or names."""
import hmac
import json
import os
import tempfile
import time
from pathlib import Path


def latest(directory):
    try:
        value = json.loads((Path(directory) / "login-generation.json").read_text("utf-8"))
        if (isinstance(value, dict) and isinstance(value.get("at"), (float, int))
                and all(isinstance(value.get(k), str) for k in ("current", "previous"))):
            return value
    except (OSError, ValueError):
        pass
    return {}


def remember(directory, identity):
    """Only an identifiable Claude login can prove a change. A token refresh cannot."""
    if not identity or identity[0] != "in" or not identity[1]:
        return
    key_path = Path(directory) / "login-generation.key"
    if not key_path.exists():
        try:
            with os.fdopen(os.open(key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as out:
                out.write(os.urandom(32))
        except FileExistsError:
            pass
    key = key_path.read_bytes()
    if len(key) != 32:
        return
    digest = hmac.digest(key, identity[1].encode(), "sha256").hex()
    old = latest(directory)
    if old.get("current") == digest:
        return
    previous = old.get("current", "")
    value = dict(previous=previous, current=digest, at=time.time() if previous else 0)
    with tempfile.NamedTemporaryFile("w", dir=directory, delete=False, encoding="utf-8") as output:
        json.dump(value, output)
    try:
        os.replace(output.name, Path(directory) / "login-generation.json")
    finally:
        Path(output.name).unlink(missing_ok=True)
