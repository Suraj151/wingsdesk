"""Local dashboard. No CLI input, arguments or arbitrary commands. Of a terminal only what it asks its owner."""
from pathlib import Path
import time

from collections import Counter

from wingsdesk.agents import workers
from wingsdesk.approvals import requests as approvals, terminal_asks
from wingsdesk.agents.launch_settings import MODES as PRESETS, launch_args, launch_marker, read, save, selected_session


_still = terminal_asks.Still()


def provider(cfg):
    return Path(cfg.get("command", "")).stem.lower()


def selected(directory, cli):
    return read(directory, cli)["preset"]


def _sources(cfg, instances):
    """Agent name -> (its program, the folder it works in)."""
    configs = cfg.get("agents", {})
    sources = {}
    for name, instance in instances.items():
        agent = configs.get(instance["base"], {})
        cli = provider(agent)
        cwd = (Path(__file__).resolve().parents[2] / agent.get("cwd", ".")).resolve()
        sources[name] = (cli, cwd)
    return sources


def worker(cfg, instances, status, name, worker_id):
    """Task and last report of one background worker, or None. The same rules as for the list in collect()."""
    sources = _sources(cfg, instances)
    if name not in sources or not status.get(name, {}).get("available"):
        return None
    cli, cwd = sources[name]
    adapter = workers.reader(cli)
    if adapter is None or sum(src == (cli, cwd) and bool(status.get(n, {}).get("available"))
                              for n, src in sources.items()) != 1:
        return None
    try:
        return adapter.worker(cwd, worker_id)
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def collect(cfg, instances, status):
    entries = []
    directory = cfg.get("server", {}).get("data_dir", "./data")
    from .account_change import latest
    login_at = latest(directory).get("at", 0)
    sources = _sources(cfg, instances)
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
            adapter = workers.reader(cli)
            if online and peers == 1 and adapter:
                try:
                    if cli == "codex":
                        picked = selected_session(directory, instances[name])
                        row.update(adapter.snapshot(cwd, since=registered, session=picked))
                    elif cli == "claude" and login_at:
                        row.update(adapter.snapshot(cwd, since=registered, login_at=login_at))
                    else:
                        row.update(adapter.snapshot(cwd, since=registered))
                    workers.finish(row)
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
                pane = approvals.screen(directory, name, cli, single=single)
                reason = approvals.visible_request(cli, pane)
                shown = {} if reason not in (None, approvals.QUESTION, approvals.LIMIT_NOTICE) else terminal_asks.look(cli, pane)
                if shown.get("error") and info.get("busy"):
                    shown = {}
                if shown.get("state") == "failed" and row.get("state") in ("limited", "signin", "billing", "context_full"):
                    shown = {}
                still = _still.waits(name, cli, pane, time.monotonic())
                if still and not reason and not shown and cli != "gemini":
                    shown = dict(state="question", asks=terminal_asks.WAITS, lines=terminal_asks.last_lines(pane))
                row.update(shown)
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
                    row["state"] = shown.get("state", "question")
                    reason = None
                if cli == "claude" and reason:
                    from wingsdesk.agents.claude_account import NOTICE
                    if reason == NOTICE:
                        row["account_choice"] = True
                if reason:
                    row.update(approval=reason, state="approval")
                    if cli == "codex" and reason == approvals.MODEL_CHOICE:
                        row["model_choice"] = True
        if workers.reader(cli) is None:
            row["workers_unread"] = True  # WingsDesk has no reader for this program's workers
        if cli == "claude" and info.get("busy") and row.get("limit_model"):
            row["busy"] = True
        if not online:
            row["state"] = "offline"
        elif row.get("state", "unknown") == "unknown":
            row["state"] = "active" if info.get("busy") else "unknown"
        if isinstance(registered, (float, int)):
            row["registered_at"] = registered
        row.update(name=name, label=info.get("label") or name)
        entries.append(row)
    return {"agents": entries}
