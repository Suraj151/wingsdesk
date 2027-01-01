"""WingsDesk server: builds the app from its feature files and connects the stores.

To add a feature, add a file to routes/ and list it below. See docs/GUIDE.md, "Where things live".
"""

import logging
import os
from pathlib import Path
import sqlite3

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError

from wingsdesk import former_name
from wingsdesk.server import background, channel_agents, channels, checked_input, find, find_lists, job_copies, search, state, workspaces
from wingsdesk.server.agents import AgentTrigger
from wingsdesk.server.broadcast import _progress, _schedule_status
from wingsdesk.server.changes import ChangesError
from wingsdesk.server.events import (
    _on_expectation_change, _on_job_change, _on_registry_change, _on_rule_change, _on_schedule_change, _on_session_change, _on_skill_change, _on_store_message)
from wingsdesk.server.hats import _load_hats
from wingsdesk.server.expectations import ExpectationStore
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.registry import RuntimeRegistry
from wingsdesk.server.router import Router
from wingsdesk.server.routes import (
    agent_tools, channel_work,
    agents, ask, cards, desktop, expectations, history, job_copy, jobs, local_models, messages, nearby, overview, profile, room, rules, schedules, sessions, shared,
    sharing, skills, uploads, team_work, workspace_live, workspace_terminal, workspace_use, ws)
from wingsdesk.server.routes.channel_agents import routes as channel_agents_routes
from wingsdesk.server.routes.rule_book import routes as rule_book_routes
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.skills import SkillStore
from wingsdesk.server.security import _install_security_middleware, _overview_local
from wingsdesk.server.session_engine import SessionEngine
from wingsdesk.server.session_setup import mark_deleted
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.settings import _load_settings, replies_in_a_row
from wingsdesk.server.store import MessageStore
from wingsdesk.server.summaries import SummaryStore
from wingsdesk.server.uploaded_files import UploadedFiles
from wingsdesk.team import bridge as team_bridge

app = FastAPI(title="WingsDesk", exception_handlers={RequestValidationError: checked_input.refused})

# --- Features: one line each ---
app.include_router(ws.routes)
app.include_router(sharing.routes)
app.include_router(channel_work.routes)
app.router.on_startup.append(sharing.startup)
app.router.on_startup.append(team_work.startup)
app.router.on_shutdown.append(workspace_live.end)  # what was typed is saved before the channels close
app.router.on_shutdown.append(sharing.shutdown)
app.router.on_shutdown.append(workspaces.release)  # the held connection of workspaces.sqlite3, last
app.include_router(uploads.routes)
app.include_router(history.routes)
app.include_router(messages.routes)
app.include_router(ask.routes)
app.include_router(profile.routes)
app.include_router(cards.routes)
search.install(app, _overview_local, lambda: state.store, lambda: state.jobs)
find.install(app, _overview_local, lambda: state.store, lambda: state.jobs)
find_lists.install()  # rules, sessions and workspaces for the shared search bar
team_bridge.install(app, _overview_local, lambda: (state.registry.get_all(), state.agents.get_status()),
                    lambda: state.config.get("server", {}).get("data_dir", "./data"))
app.include_router(overview.routes)
app.include_router(agent_tools.routes)
app.include_router(workspace_live.routes)
app.include_router(workspace_terminal.routes)
app.include_router(workspace_use.routes)
app.include_router(team_work.routes)
app.include_router(nearby.routes)
app.include_router(channel_agents_routes)
app.include_router(rule_book_routes)
app.include_router(room.routes)
app.include_router(schedules.routes)
app.include_router(jobs.routes)
app.include_router(job_copy.routes)
app.include_router(rules.routes)
app.include_router(skills.routes)
app.include_router(expectations.routes)
app.include_router(agents.routes)
app.include_router(local_models.routes)
app.include_router(sessions.routes)
app.include_router(desktop.routes)
app.include_router(shared.routes)


def configure(cfg: dict, session_token: str = ""):
    state.config = cfg
    # --- Security: store the session token and install middleware ---
    _install_security_middleware(session_token, cfg)

    data_dir = cfg.get("server", {}).get("data_dir", "./data")
    Path(data_dir).mkdir(parents=True, exist_ok=True)

    log_path = former_name.chat_file(data_dir)
    legacy_log_path = Path(data_dir) / "room_log.jsonl"
    if not log_path.exists() and legacy_log_path.exists():
        # Backward compatibility for existing installs.
        log_path = legacy_log_path

    state.store = MessageStore(str(log_path))
    state.store.place = channels.place
    state.store.files = files = UploadedFiles(cfg.get("images", {}).get("upload_dir", "./uploads"), data_dir)

    # Rules store — migrates from legacy decisions.json automatically
    rules_path = Path(data_dir) / "rules.json"
    legacy_decisions = Path(data_dir) / "decisions.json"
    if not rules_path.exists() and legacy_decisions.exists():
        legacy_decisions.rename(rules_path)
    state.rules = RuleStore(str(rules_path))
    state.rules.on_change(_on_rule_change)

    state.skills = SkillStore(str(Path(data_dir) / "skills.json"))
    state.skills.on_change(_on_skill_change)

    state.expectations = ExpectationStore(str(Path(data_dir) / "expectations.json"))
    state.expectations.on_change(_on_expectation_change)
    state.store.on_delete(state.expectations.cleared)

    state.summaries = SummaryStore(str(Path(data_dir) / "summaries.json"))

    # Migrate legacy activities.json → jobs.json
    jobs_path = Path(data_dir) / "jobs.json"
    legacy_activities = Path(data_dir) / "activities.json"
    if not jobs_path.exists() and legacy_activities.exists():
        legacy_activities.rename(jobs_path)

    state.jobs = JobStore(str(jobs_path))
    state.jobs.on_change(_on_job_change)
    state.jobs.files = files

    try:
        job_copies.recover(cfg)
    except (OSError, ValueError, ChangesError, sqlite3.Error):
        logging.getLogger(__name__).exception("The separate copies of jobs could not be put in order")

    state.schedules = ScheduleStore(str(Path(data_dir) / "schedules.json"))
    state.schedules.on_change(_on_schedule_change)

    if project := os.environ.get("WINGSDESK_WORKSPACE"):  # an additional window, opened for this folder
        try:
            workspaces.first(cfg, project)
        except (OSError, ValueError, HTTPException, sqlite3.Error):
            logging.getLogger(__name__).exception("The window's folder could not be added to its workspaces")

    max_hops = cfg.get("routing", {}).get("max_agent_hops", 100)

    # Registry: single source of truth for all live agent state
    state.registry = RuntimeRegistry(data_dir=data_dir)
    state.registry.seed(cfg.get("agents", {}))
    state.registry.on_change(_on_registry_change)

    # Router starts with base agent names (backward compat for direct MCP users),
    # registry.on_change updates it dynamically when instances register/deregister
    agent_names = list(cfg.get("agents", {}).keys())
    state.router = Router(
        agent_names=agent_names,
        default_mention=cfg.get("routing", {}).get("default", "none"),
        max_hops=max_hops,
        online_checker=lambda: set(state.registry.get_active_names()) if state.registry else set(),
    )
    state.agents = AgentTrigger(state.registry, data_dir=data_dir)
    from wingsdesk.server.usage_pause import UsagePause
    state.agents.pause = UsagePause(data_dir)
    from wingsdesk.server import agent_profile
    agent_profile.attach(state, data_dir)  # what the app learns about each agent, for its context
    from wingsdesk.server import mcp_bridge
    mcp_bridge.on_read = _schedule_status
    def queued(name, channel):
        if state._event_loop and not state._event_loop.is_closed():
            # Asked again on the loop: it can have left the channel meanwhile.
            state._event_loop.call_soon_threadsafe(lambda: channel_agents.allowed(channel, name) and _progress.queued(name, channel))
    state.agents.on_queued = queued

    def selection_version(name, channel):
        host = state.sharing
        room = host.rooms.get(channel) if host else None
        if room:
            return host.selection.versions.get((room, name), False)
        return None if channel_agents.allowed(channel, name) else False

    state.agents.selection_version = selection_version
    def normal_work(name):
        if state.sharing:
            state.sharing.policy.normal_work(name)
    state.agents.on_normal_work = normal_work

    # Sessions
    ROOT = Path(__file__).resolve().parents[2]
    state.session_store = SessionStore(
        str(Path(data_dir) / "session_runs.json"),
        templates_dir=str(ROOT / "session_templates"),
    )
    state.session_engine = SessionEngine(state.session_store, state.store, state.agents, state.registry)
    state.session_store.on_change(_on_session_change)

    # Bridge: when ANY message is added to store (including via MCP),
    # broadcast to all WebSocket clients
    state.store.on_message(_on_store_message)

    _load_settings()
    _load_hats()
    try:
        channels.finish_renaming()
    except (OSError, sqlite3.Error) as error:
        # Cleanup would mistake the original name for a deleted channel.
        raise channels.RenameUnfinished("Channel rename is unfinished. Check free space and close other copies "
                           "of WingsDesk, then restart to finish the rename.") from error
    # What deleted channels left behind; results of versions that did not say that their channel is gone; files of a stop in
    # the middle of a deletion. Only clearing up: it is tried again at the next start, and the app starts without it.
    for clear in (channels.tidy, mark_deleted, files.later):
        try:
            clear()
        except Exception:
            logging.getLogger(__name__).exception("Not everything old could be cleared up")

    # The saved loop guard, or what the configuration says: Settings shows the number that counts.
    state.router.max_hops = replies_in_a_row(max_hops)

    background.start(data_dir)
