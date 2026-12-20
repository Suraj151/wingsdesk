"""Local dashboard. No CLI input, prompts, arguments or arbitrary commands."""
from pathlib import Path

from wingsdesk.agents import codex_overview
from wingsdesk.approvals import requests as approvals
from wingsdesk.agents.launch_settings import MODES as PRESETS, launch_args, launch_marker, read, save


def provider(cfg):
    return Path(cfg.get("command", "")).stem.lower()


def selected(directory, cli):
    return read(directory, cli)["preset"]


def collect(cfg, instances, status):
    entries = []
    configs = cfg.get("agents", {})
    directory = cfg.get("server", {}).get("data_dir", "./data")
    sources = {}
    for name, instance in instances.items():
        agent = configs.get(instance["base"], {})
        cli = provider(agent)
        cwd = (Path(__file__).resolve().parents[2] / agent.get("cwd", ".")).resolve()
        sources[name] = (cli, cwd)
    from collections import Counter
    counts = Counter(src for n, src in sources.items() if status.get(n, {}).get("available"))
    providers = Counter(cli for cli, _ in sources.values())
    presets = {}
    for name, (cli, cwd) in sources.items():
        info = status.get(name, {})
        online = info.get("available", False)
        registered = instances[name].get("registered_at")
        row = {}
        if cli in PRESETS:
            if cli not in presets:
                presets[cli] = read(directory, cli)
            row.update(provider=cli, **presets[cli])
            # Ambiguous concurrent sessions must not be assigned to the wrong pill.
            peers = counts[cli, cwd]
            if online and peers == 1 and cli in ("claude", "codex"):
                try:
                    if cli == "claude":
                        from wingsdesk.agents import claude_overview as adapter
                    else:
                        adapter = codex_overview
                    row.update(adapter.snapshot(cwd, since=registered))
                except (ImportError, OSError, ValueError, TypeError, KeyError, AttributeError):
                    row["state"] = "unknown"
            if online and cli in ("claude", "codex", "gemini"):
                if not row.get("permissions"):
                    marker = launch_marker(directory, instances[name])
                    if marker:
                        try:
                            mode = marker.read_text(encoding="ascii")
                            if mode in PRESETS[cli]:
                                row["launch_permission"] = mode
                        except (OSError, UnicodeError):
                            pass
                single = providers[cli] == 1
                reason = approvals.pending(directory, name, cli, single=single)
                error = "" if reason or info.get("busy") else approvals.terminal_error(
                    cli, approvals.screen(directory, name, cli, single=single))
                if error and row.get("state") not in ("limited", "signin", "billing", "context_full"):
                    row.update(state="failed", error=error)
                if reason == approvals.LIMIT_NOTICE:
                    row["state"] = "limited"
                    reason = None
                for left, reset in (("session_left", "session_reset"), ("weekly_left", "reset")):
                    if row.get(left) == 0 and row.get("state") not in ("working", "tool", "signin", "billing"):
                        row["state"] = "limited"
                        if row.get(reset):
                            row["limit_reset"] = max(row.get("limit_reset", 0), row[reset])
                if row.get("waiting") == "question":
                    row["state"] = "question"
                if row.get("waiting") == "permission":
                    reason = reason or "Claude Code is waiting for permission."
                if reason == approvals.QUESTION:
                    row["state"] = "question"
                    reason = None
                if cli == "claude" and reason:
                    from wingsdesk.agents.claude_account import NOTICE
                    if reason == NOTICE:
                        row["account_choice"] = True
                if reason:
                    row.update(approval=reason, state="approval")
                    if cli == "codex" and reason == approvals.MODEL_CHOICE:
                        row["model_choice"] = True
        if not online:
            row["state"] = "offline"
        elif row.get("state", "unknown") == "unknown":
            row["state"] = "active" if info.get("busy") else "unknown"
        if isinstance(registered, (float, int)):
            row["registered_at"] = registered
        row.update(name=name, label=info.get("label") or name)
        entries.append(row)
    return {"agents": entries}
