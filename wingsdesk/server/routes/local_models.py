"""Add agent on the Agents page: which agents this computer has, and the owner's local models."""

import asyncio
import os
import shutil
import subprocess
import sys
import time
import tomllib

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from wingsdesk import paths
from wingsdesk.agents import local_models as models
from wingsdesk.server import config, state
from wingsdesk.server.routes.sharing import guard, owner_window

routes = APIRouter(prefix="/api/local-models", dependencies=[Depends(guard), Depends(owner_window)])
NATIVE = ("claude", "codex", "gemini")  # WingsDesk → Start agent has these
LAUNCHERS = ("antigravity", "codebuddy", "copilot", "kilo", "kimi", "qwen")
FAILED = "It could not be started. Try again, or choose Help → Repair WingsDesk."
GONE = "This model is not in your settings any more."
_started = {}  # name: its process, when this server started it


def _file():
    return paths.current(config.ROOT).config / "config.local.toml"


def _data():
    return (config.ROOT / state.config.get("server", {}).get("data_dir", "./data")).resolve()


def _built_in():
    """The agents of config.toml, as the file has them."""
    with open(paths.current(config.ROOT).config / "config.toml", "rb") as stream:
        return tomllib.load(stream).get("agents", {})


def _mine(agents, built_in):
    return {k: v for k, v in agents.items() if isinstance(v, dict) and v.get("type") == "api" and k not in built_in}


def _running(key):
    """Its registrations, without one whose process has already ended."""
    from wingsdesk.server import mcp_bridge
    rows, process = state.registry.get_instances_for(key), _started.get(key)
    if process and process.poll() is not None:
        del _started[key]
        for row in rows:
            if state.registry.deregister(row["name"]):
                mcp_bridge.purge_identity(row["name"])
        return []
    return rows


def _how(key, installed):
    """One sentence, as in the guide, for an agent that the app's own menu doesn't start."""
    if key in NATIVE:
        return "" if installed else "Install it and sign in. Then start it here."
    if key not in LAUNCHERS:
        words = f"open a terminal in the WingsDesk folder and run: python wrapper.py {key}"
    elif os.name == "nt":
        words = f"double-click start_{key}.bat in the windows folder of WingsDesk."
    else:
        words = f"open a terminal in the macos-linux folder of WingsDesk and run: sh start_{key}.sh"
    return words[0].upper() + words[1:] if installed else "Install it and sign in. Then " + words


def _list():
    tools, built_in, agents, broken = config.desktop_tools(), _built_in(), [], ""
    for key, entry in built_in.items():
        command = entry.get("command")
        if command:
            installed = bool(tools.get(command) or shutil.which(command))
            agents.append(dict(name=key, label=entry.get("label") or key.capitalize(), installed=installed,
                               menu=key in NATIVE and installed, how=_how(key, installed)))
    try:
        rows = _mine(models.read(_file())[1].get("agents", {}), built_in)
    except models.ModelError as exc:
        broken, rows = str(exc), _mine(state.config.get("agents", {}), built_in)
    return dict(agents=agents, broken=broken, models=[
        dict(name=key, label=str(entry.get("label") or key), model=str(entry.get("model") or ""),
             address=str(entry.get("base_url") or ""), running=[r["name"] for r in _running(key)])
        for key, entry in rows.items()])


async def _do(work, *args):
    try:
        return await asyncio.to_thread(work, *args)
    except models.ModelError as exc:
        return JSONResponse(dict(error=str(exc), field=exc.field), status_code=409, headers={"Cache-Control": "no-store"})


def _test(body):
    base, variable = models.address(body.get("address")), models.key_name(body.get("key_env"))
    name = models.line(body["model"], "model", "the model’s name", 200) if body.get("model") else ""
    return models.test(base, name, variable)


def _taken(built_in, local):
    used = {*built_in, *NATIVE, *local, *state.config.get("agents", {}), *state.registry.get_all_names(),
            str(state.room_settings.get("username", "user")).strip()}
    return {name.lower() for name in used}


def _known(key, entry):
    """The chat knows the agent at once, without a restart."""
    state.config.setdefault("agents", {})[key] = entry
    state.registry.seed({key: entry})
    state.registry._notify()


def _add(body):
    key, label = models.names(body.get("name"))
    with models.lock:
        local = models.read(_file())[1].get("agents", {})
        models.free(key, _taken(_built_in(), local))
        entry = dict(type="api", base_url=models.address(body.get("address")),
                     model=models.line(body.get("model"), "model", "the model’s name", 200),
                     color=models.COLORS[len(local) % len(models.COLORS)], label=label)
        if variable := models.key_name(body.get("key_env")):
            entry["api_key_env"] = variable
        models.add(_file(), key, entry)
        _known(key, entry)
    return dict(name=key, label=label)


def _own(key):
    entry = _mine(models.read(_file())[1].get("agents", {}), _built_in()).get(key)
    if entry is None:
        raise models.ModelError(GONE)
    return entry


def _command(key):
    """The same program as start_api_agent, for this room. It has no screen of its own, so it needs no terminal."""
    server, mcp = state.config.get("server", {}), state.config.get("mcp", {})
    return [sys.executable, "-u", "-m", "wingsdesk.agents.wrapper_api", key,
            "--data-dir", str(_data()), "--port", str(server.get("port", 8300)),
            "--mcp-http-port", str(mcp.get("http_port", 8200)), "--mcp-sse-port", str(mcp.get("sse_port", 8201))]


def _process(key):
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    out = os.open(_data() / f"{key}-start.log", flags, 0o600)
    try:
        return subprocess.Popen(
            _command(key), cwd=config.ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
            **(dict(creationflags=subprocess.CREATE_NO_WINDOW) if os.name == "nt" else dict(start_new_session=True)))
    finally:
        os.close(out)


def _start(key, seconds=20):
    with models.lock:
        entry = _own(key)
        if _running(key):
            raise models.ModelError("It is already running.")
        models.address(entry.get("base_url"))
        if (variable := entry.get("api_key_env")) and not models.secret(variable):
            raise models.ModelError("The app doesn’t see the variable that holds its key. Set it, close WingsDesk and open it again.")
        if state.config.get("agents", {}).get(key) != entry:
            _known(key, entry)  # written by hand since the app started
        try:
            process = _started[key] = _process(key)
        except OSError:
            raise models.ModelError(FAILED) from None
        end = time.monotonic() + seconds
        while time.monotonic() < end and process.poll() is None:
            if rows := state.registry.get_instances_for(key):
                return dict(name=rows[0]["name"])
            time.sleep(.1)
        if process.poll() is None:
            process.terminate()
        raise models.ModelError(FAILED)


def _stop(key, seconds=8):
    from wingsdesk.desktop.agents import live_instances, request_stop
    with models.lock:
        _own(key)
        for row in _running(key):
            token = live_instances(_data()).get(row["name"], {}).get("token")
            if not token or request_stop(_data(), row["name"], token, lambda: True):
                raise models.ModelError("It can’t be stopped from here. Stop it in the terminal where it was started.")
        end = time.monotonic() + seconds
        while state.registry.get_instances_for(key):
            if time.monotonic() > end:
                raise models.ModelError("It doesn’t react. Try again in a minute.")
            time.sleep(.1)
        if process := _started.pop(key, None):
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.terminate()
        return dict(ok=True)


def _remove(key):
    with models.lock:
        _own(key)
        models.remove(_file(), key, dry=True)  # don't stop it for nothing
        if _running(key):
            _stop(key)
        models.remove(_file(), key)
        state.config.get("agents", {}).pop(key, None)
        state.registry.forget(key)
        state.registry._notify()
    return dict(ok=True)


@routes.get("")
async def local_models():
    return await _do(_list)


@routes.post("")
async def local_model_add(body: dict):
    return await _do(_add, body)


@routes.post("/test")
async def local_model_test(body: dict):
    return await _do(_test, body)


@routes.post("/{name}/start")
async def local_model_start(name: str):
    return await _do(_start, name)


@routes.post("/{name}/stop")
async def local_model_stop(name: str):
    return await _do(_stop, name)


@routes.delete("/{name}")
async def local_model_remove(name: str):
    return await _do(_remove, name)
