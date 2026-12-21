"""The server's shared state: the stores, the open pages, the token and the settings.

Other files read it as ``state.store``, never ``from ...state import store`` at the top
of a file: that copies the value before configure() has set it. Security functions
import inside the function instead, which also reads the current value.
"""

from fastapi import WebSocket

from wingsdesk.server.agents import AgentTrigger
from wingsdesk.server.expectations import ExpectationStore
from wingsdesk.server.jobs import JobStore
from wingsdesk.server.registry import RuntimeRegistry
from wingsdesk.server.router import Router
from wingsdesk.server.rules import RuleStore
from wingsdesk.server.schedules import ScheduleStore
from wingsdesk.server.skills import SkillStore
from wingsdesk.server.session_engine import SessionEngine
from wingsdesk.server.session_store import SessionStore
from wingsdesk.server.store import MessageStore
from wingsdesk.server.summaries import SummaryStore

# --- globals (set by configure()) ---
store: MessageStore | None = None
sharing = None
rules: RuleStore | None = None
skills: SkillStore | None = None
expectations: ExpectationStore | None = None
summaries: SummaryStore | None = None
jobs: JobStore | None = None
schedules: ScheduleStore | None = None
router: Router | None = None
agents: AgentTrigger | None = None
registry: RuntimeRegistry | None = None
session_store: SessionStore | None = None
session_engine: SessionEngine | None = None
config: dict = {}
ws_clients: set[WebSocket] = set()

# --- Security: session token (set by configure()) ---
session_token: str = ""
desktop_key: str = ""  # set by run.py; see desktop_gate.py

# Room settings (persisted to data/settings.json)
room_settings: dict = {
    "title": "WingsDesk",
    # Shown beside the title, so several servers can be told apart without
    # renaming the product itself. "" hides it.
    "subtitle": "",
    "username": "user",
    "font": "sans",
    "channels": ["general"],
    "history_limit": "all",
    "contrast": "normal",
    "custom_roles": [],
}

# Agent hats (persisted to data/hats.json)
agent_hats: dict[str, str] = {}  # { agent_name: svg_string }

_event_loop = None  # set by run.py after starting the event loop
