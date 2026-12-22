"""Names a person can have. The same rule for the name in Settings and for the name of someone who joins."""

import re
import unicodedata

NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,31}")
RULE = "Use 1 to 32 letters, numbers, _ or -. Start with a letter or a number."
AGENTS = {"claude", "codex", "gemini", "minimax", "copilot", "cursor", "opencode",
          "grok", "aider", "qwen", "deepseek", "ollama", "chatgpt"}
WORDS = {"user", "host", "owner", "system", "all", "both", "everyone"}


def normalized(value):
    return unicodedata.normalize("NFKC", value).casefold().strip()


def agent_names(running=()):
    return AGENTS | {normalized(name) for name in running}


def numbered_agent(name, agents):
    """claude-2 while claude is an agent: the next session of it can get this name."""
    key = normalized(name)
    return key not in agents and re.sub(r"-[0-9]+$", "", key) in agents


def refused(name, running=()):
    """Why a person can't take this name, or an empty text."""
    agents = agent_names(running)
    if normalized(name) in agents or numbered_agent(name, agents):
        return f"“{name}” is the name of an agent. Choose another name for yourself."
    if normalized(name) in WORDS:
        return f"“{name}” has a meaning of its own in WingsDesk. Choose another name for yourself."
    return "" if NAME.fullmatch(name) else RULE
