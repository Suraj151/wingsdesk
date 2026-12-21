"""Claude Code launch arguments for an owner-chosen model and permission mode.

``apply(args, model, mode)`` returns a new argv with Claude Code's ``--model``
and ``--permission-mode`` set (or removed for 'default', so the launcher's own
default applies). Every other argument, MCP flags included, is kept in order.

Only listed values are accepted; anything else raises ValueError, so a bad
request can never reach the command line. Modes that switch permission checks
off entirely (bypassPermissions, dontAsk) are deliberately not offered.
"""
from __future__ import annotations

# 'default' = pass no flag: the launcher/CLI default applies.
MODELS: tuple[str, ...] = (
    "default",
    "opus",
    "sonnet",
    "haiku",
    "claude-fable-5-2",
    "claude-opus-5-5",
    "claude-sonnet-5-5",
    "claude-haiku-5-5",
)

# 'default' = pass no flag. Claude Code's own mode names otherwise.
MODES: tuple[str, ...] = ("default", "plan", "acceptEdits", "auto")

# Flags this module owns; each takes one value (as "--flag value" or "--flag=value").
_OWNED = ("--model", "--permission-mode")


def _strip(args: list[str]) -> list[str]:
    out: list[str] = []
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in _OWNED:
            skip = True  # drop the flag and its value
            continue
        if any(arg.startswith(flag + "=") for flag in _OWNED):
            continue
        out.append(arg)
    if skip:
        raise ValueError("launch arguments end with a flag that has no value")
    return out


def apply(args: list[str], model: str, mode: str) -> list[str]:
    """Copy of ``args`` with the chosen model and permission mode."""
    if not isinstance(args, (list, tuple)) or not all(isinstance(a, str) for a in args):
        raise ValueError("args must be a list of strings")
    if model not in MODELS:
        raise ValueError(f"unknown model {model!r}")
    if mode not in MODES:
        raise ValueError(f"unknown permission mode {mode!r}")
    out = _strip(list(args))
    if model != "default":
        out += ["--model", model]
    if mode != "default":
        out += ["--permission-mode", mode]
    return out
