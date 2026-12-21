"""Shared config loader — merges config.toml + config.local.toml.

Used by run.py, wrapper.py, and wrapper_api.py so the server and all
wrappers see the same agent definitions.

Per-invocation overrides: the following environment variables, if set,
override values from config.toml. This lets dotfiles/launcher layers run
isolated instances per project without editing the repo's config file.

  WINGSDESK_DATA_DIR        → server.data_dir
  WINGSDESK_PORT            → server.port           (int)
  WINGSDESK_MCP_HTTP_PORT   → mcp.http_port         (int)
  WINGSDESK_MCP_SSE_PORT    → mcp.sse_port          (int)
  WINGSDESK_UPLOAD_DIR      → images.upload_dir

Relative paths in env var overrides resolve against the current working
directory (where the user invoked the command from), not wingsdesk's
install directory.
"""

import json
import os
import sys
import tomllib
from pathlib import Path

from wingsdesk import paths

ROOT = Path(__file__).resolve().parents[2]


def desktop_tools():
    """Share installer-verified paths with the GUI, server and terminal wrapper."""
    try:
        entries = json.loads((ROOT / ".tools/desktop-paths.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(entries, dict):
        return {}
    paths = {name: path for name, path in entries.items()
             if name in ("tmux", "claude", "codex") and isinstance(path, str)
             and Path(path).is_absolute() and Path(path).is_file() and os.access(path, os.X_OK)}
    dirs = [str(Path(path).parent) for path in paths.values()]
    if dirs:
        os.environ["PATH"] = os.pathsep.join(dict.fromkeys(dirs + os.get_exec_path()))
    return paths


# Mapping: env var name → (config section, key, is_int)
_ENV_OVERRIDES = [
    ("WINGSDESK_DATA_DIR",      "server", "data_dir",   False),
    ("WINGSDESK_PORT",          "server", "port",       True),
    ("WINGSDESK_MCP_HTTP_PORT", "mcp",    "http_port",  True),
    ("WINGSDESK_MCP_SSE_PORT",  "mcp",    "sse_port",   True),
    ("WINGSDESK_UPLOAD_DIR",    "images", "upload_dir", False),
]

# Mapping: CLI flag → env var (for apply_cli_overrides)
CLI_OVERRIDE_FLAGS = [
    ("--data-dir",      "WINGSDESK_DATA_DIR"),
    ("--port",          "WINGSDESK_PORT"),
    ("--mcp-http-port", "WINGSDESK_MCP_HTTP_PORT"),
    ("--mcp-sse-port",  "WINGSDESK_MCP_SSE_PORT"),
    ("--upload-dir",    "WINGSDESK_UPLOAD_DIR"),
]


def apply_cli_overrides(argv: list[str] | None = None) -> None:
    """Scan argv for --data-dir/--port/etc and set matching env vars in-place.

    Called by run.py, wrapper.py, and wrapper_api.py BEFORE load_config() so
    all entry points respect the same overrides when launched with the same
    flags. No effect if a flag isn't present. Supports both `--flag value`
    and `--flag=value` forms.

    Arguments after a literal `--` are treated as pass-through (e.g. for the
    agent CLI in wrapper.py) and are NOT scanned — `python wrapper.py claude
    -- --port 9999` sets `--port 9999` on the agent, not on wingsdesk.
    """
    if argv is None:
        argv = sys.argv

    # Truncate at pass-through separator so agent CLI args don't leak in.
    try:
        end = argv.index("--")
        scan = argv[:end]
    except ValueError:
        scan = argv

    for flag, env in CLI_OVERRIDE_FLAGS:
        # Iterate in order; first match wins (ignore later duplicates).
        for i, arg in enumerate(scan):
            if arg == flag and i + 1 < len(scan):
                os.environ[env] = scan[i + 1]
                break
            if arg.startswith(flag + "="):
                os.environ[env] = arg.split("=", 1)[1]
                break


def _apply_env_overrides(config: dict) -> None:
    """Apply WINGSDESK_* env vars to the config dict in-place."""
    for env_var, section, key, is_int in _ENV_OVERRIDES:
        raw = os.environ.get(env_var)
        if raw is None or raw == "":
            continue
        if is_int:
            try:
                value = int(raw)
            except ValueError:
                print(f"  Warning: {env_var}={raw!r} is not a valid integer, ignoring")
                continue
        else:
            # Path values: resolve relative paths against current working dir,
            # not against wingsdesk's install directory.
            p = Path(raw)
            if not p.is_absolute():
                p = (Path.cwd() / p).resolve()
            value = str(p)
        config.setdefault(section, {})[key] = value


def _marker(path, damaged):
    """What the installer or the approval setup wrote. `damaged`: what to go on with if it can't be read. It must not
    give the agents a wider folder than before."""
    from wingsdesk.server.work_store import read_json
    data = read_json(path, "the setup of the agents' folder", lambda marker: isinstance(marker, dict))
    return damaged if data is None else data


def load_config(root: Path | None = None) -> dict:
    """Load config.toml and merge config.local.toml if it exists.

    config.local.toml is gitignored and intended for user-specific agents
    (e.g. local LLM endpoints) that shouldn't be committed.
    Only the [agents] section is merged — local entries are added alongside
    (not replacing) the agents defined in config.toml.

    WINGSDESK_* environment variables override values from config.toml
    (see module docstring for the list).
    """
    root = root or ROOT
    where = paths.current(root)
    config_path = where.config / "config.toml"

    with open(config_path, "rb") as f:
        config = tomllib.load(f)

    local_path = where.config / "config.local.toml"
    if local_path.exists():
        with open(local_path, "rb") as f:
            local = tomllib.load(f)

        # Merge [agents] section — local agents are added ONLY if they don't already exist.
        # This protects the "holy trinity" (claude, codex, gemini) from being overridden.
        local_agents = local.get("agents", {})
        config_agents = config.setdefault("agents", {})
        for name, agent_cfg in local_agents.items():
            if name not in config_agents:
                config_agents[name] = agent_cfg
            else:
                print(f"  Warning: Ignoring local agent '{name}' (already defined in config.toml)")

    if where.config != root:  # an installed app: the folders beside it, unless the owner chose others
        for section, key, folder in (("server", "data_dir", where.data), ("images", "upload_dir", where.uploads)):
            chosen = config.setdefault(section, {}).get(key)
            if chosen is None or not Path(chosen).is_absolute():
                config[section][key] = str(folder)
    room = where.data / "desktop-room"
    marker = where.data / "desktop-pairing.json"
    fresh = where.data / "desktop-install.json"
    dedicated = (not marker.is_file() and fresh.is_file() and not fresh.is_symlink()
                 and _marker(fresh, dict(dedicated_room=True)).get("dedicated_room") is True)
    if dedicated:
        # Fresh desktop install: agents left on the template default ".." use the dedicated room.
        for provider in ("claude", "codex", "gemini"):
            agent = config.get("agents", {}).get(provider)
            if agent and Path(agent.get("command", "")).stem == provider and agent.get("cwd", "..") == "..":
                agent["cwd"] = str(room.resolve())
    if marker.is_file() and not _marker(marker, dict(preserve_room=not room.is_dir())).get("preserve_room"):
        for provider in ("claude", "codex", "gemini"):
            agent = config.get("agents", {}).get(provider)
            if agent and Path(agent.get("command", "")).stem == provider:
                agent["cwd"] = str(room.resolve())

    # Optional CLI for existing desktop installs with a two-agent config.
    # Never infer a writable project from the other agents' working folders.
    import shutil
    agents = config.get("agents", {})
    if "gemini" not in agents and shutil.which("gemini"):
        if not room.is_dir():
            room = Path.home() / ".local/state/wingsdesk/room"
        if room.is_dir() and not room.is_symlink():
            agents["gemini"] = dict(command="gemini", cwd=str(room.resolve()),
                                    label="Gemini", color="#4285f4")
    from wingsdesk.former_name import agents_room
    for agent in config.get("agents", {}).values():
        if isinstance(agent, dict) and Path(str(agent.get("cwd", ""))).is_absolute():
            agent["cwd"] = str(agents_room(agent["cwd"]))
    _apply_env_overrides(config)
    workspace = os.environ.get("WINGSDESK_WORKSPACE")
    if workspace:
        folder = Path(workspace)
        if not folder.is_absolute() or not folder.is_dir():
            raise ValueError("The selected workspace is unavailable")
        for provider in ("codex", "claude", "gemini"):
            agent = config.get("agents", {}).get(provider)
            if agent and Path(agent.get("command", "")).stem.lower() == provider:
                agent["cwd"] = str(folder.resolve())

    return config
