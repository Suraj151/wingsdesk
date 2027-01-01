"""Session engine — orchestrates structured multi-agent sessions."""

import logging
import re
import threading
import time

from wingsdesk.server.session_setup import brief
from wingsdesk.server.session_store import RUNNING
from wingsdesk.server.store import member_agent

log = logging.getLogger(__name__)

# Dissent mandate injected for review/critique roles
_DISSENT_LINE = "Provide your own independent analysis. Do not repeat or defer to other participants."

# Roles that get the dissent mandate
_DISSENT_ROLES = {"reviewer", "red_team", "critic", "challenger", "against"}


# How a discussion works. The template says what it is about; this says how to argue.
_TALK = """HOW TO DISCUSS:
- Read every message of this session first. Answer the others' points one by one and name each, for example "codex 3".
- For each point: its strongest benefit, a concrete case where it fails, then keep, change or drop it, with the reason.
- Answer every objection to your own points: defend it with a reason or an example, or change your point. Say what you checked and what changed your mind.
- Don't agree out of politeness and don't disagree for show. "I agree" needs a reason of your own. Bring something new each time.
- If you raised an objection, say whether the answer settles it. Nobody else can settle it for you.
- Don't write the result yet. Use short points, at most 250 words.
- Last line: "Still open: none" if every objection is settled for you, otherwise "Still open:" and the points."""

_OPEN = re.compile(r"^(?:[^\w\n]|_)*still open[\W_]*?:(.*)$", re.I | re.M)


def settled(text: str) -> bool:
    """The last line of an answer in a discussion says that nothing is open for this agent."""
    found = _OPEN.findall(text or "")
    return bool(found) and re.fullmatch(r"[\W_]*(none|nothing)[\W_]*", found[-1], re.I) is not None


LATE = 900  # Seconds in which an agent may still answer a request that was taken back


class SessionEngine:
    """Orchestrates session turn flow on top of existing chat infrastructure.

    Listens to message store callbacks, advances session state, and triggers
    agents via the AgentTrigger system.
    """

    def __init__(self, session_store, message_store, agent_trigger, registry=None):
        self._store = session_store
        self._messages = message_store
        self._trigger = agent_trigger
        self._registry = registry
        self._lock = threading.RLock()
        self._owed = {}  # (channel, agent) -> when its answer stopped to matter

        # Hook into message stream
        self._messages.on_message(self._on_message)

    # --- Public API ---

    def start_session(self, template_id: str, channel: str, cast: dict,
                      started_by: str, goal: str = "", setup: dict | None = None, plan: dict | None = None,
                      announce=None) -> dict | None:
        """Start a new session. Returns the session dict or None on failure."""
        session = self._store.create(
            template_id=template_id,
            channel=channel,
            cast=cast,
            started_by=started_by,
            goal=goal,
            setup=setup,
            plan=plan,
        )
        if not session:
            return None

        log.info("Session %d started: %s in #%s", session["id"],
                 session["template_name"], channel)

        self._store.change(session["id"], after_message=self._newest(channel))
        if announce:
            announce(session)  # the chat says it before the first agent is asked
        self._trigger_current(self._store.get(session["id"]))
        return self._store.get(session["id"])

    def _newest(self, channel: str) -> int:
        found = self._messages.get_recent(1, channel=channel)
        return found[-1]["id"] if found else -1

    def _owes(self, session: dict):
        """Its agent was asked and may still answer, although nobody waits for that any more."""
        agent = self._get_expected_agent(session)
        if agent and self._is_agent(agent) and session["state"] == "waiting":
            self._owed[session.get("channel", "general"), agent] = time.monotonic()

    def _late(self, session: dict, msg: dict) -> bool:
        """An answer to an ended session or a skipped turn must not count for the turn of now."""
        owed = self._owed.get(key := (session.get("channel", "general"), msg["sender"]))
        reply = msg.get("reply_to")
        if reply is not None and reply > session.get("after_message", -1):
            self._owed.pop(key, None)
            return False
        if reply is not None and "after_message" in session:
            answered = self._messages.get_by_id(reply)
            if answered and answered.get("channel", "general") == key[0]:
                return True
        if owed and time.monotonic() - owed < LATE:
            del self._owed[key]
            return True
        return False

    def emit_current_phase_banner(self, session: dict):
        """Post the banner for the session's current phase."""
        tmpl = self._plan(session)
        if not tmpl:
            return

        phases = tmpl.get("phases", [])
        phase_idx = session.get("current_phase", 0)
        if phase_idx >= len(phases):
            return

        phase = phases[phase_idx]
        self._messages.add(
            sender="system",
            text=f"Step: {phase['name']}" + (f" · round {session.get('round', 1)}" if phase.get("talk") else ""),
            msg_type="session_phase",
            channel=session.get("channel", "general"),
            metadata={
                "session_id": session["id"],
                "phase": phase_idx,
                "phase_name": phase["name"],
            },
        )

    def end_session(self, session_id: int, reason: str = "ended by user") -> dict | None:
        """End a session early."""
        before = self._store.get(session_id)
        session = self._store.interrupt(session_id, reason)
        if session:
            self._owes(before)
            log.info("Session %d interrupted: %s", session_id, reason)
        return session

    def _plan(self, session: dict) -> dict | None:
        """The steps of this session. Sessions of older versions have only the name of their type."""
        return session.get("plan") or self._store.get_template(session.get("template_id", ""))

    def control(self, session_id: int, action: str) -> dict | None:
        """What a person does to a running session: pause, continue, skip (this turn) or ask (again), done (with the own
        turn), and with a written result: accept it, or discuss more."""
        with self._lock:
            session = self._store.get(session_id)
            if not session or session["state"] not in RUNNING:
                return None
            if session["state"] == "review" or action in ("accept", "discuss", "done"):
                if session["state"] == "review" and action == "accept":
                    return self._finish(session_id, session["draft_message_id"])
                if session["state"] == "review" and action == "discuss":
                    self._reopen(session)
                elif action == "done" and session["state"] == "waiting" and session.get("own_words") is not None:
                    self._advance_current(session, session["own_words"])
                return self._store.get(session_id)
            if action == "pause":
                return self._store.pause(session_id) or session
            early = session.get("early_answer")
            if action == "skip" and early is None:
                self._owes(dict(session, state="waiting"))
            if session["state"] == "paused":
                session = self._store.resume(session_id)
            if early is not None:
                session = self._store.change(session_id, early_answer=None)
            if action == "skip" or early is not None and action == "continue":
                self._store.set_choice(session_id, None)
                self._advance_current(self._store.get(session_id), early)
            elif action == "ask":
                self._store.set_choice(session_id, None)
                self._trigger_current(self._store.get(session_id))
            elif agent := self._get_expected_agent(session):
                self._store.set_waiting(session_id, agent)  # its request went out before the pause
            return self._store.get(session_id)

    def _pause_without(self, session: dict, agent: str) -> bool:
        """Nobody waits for an agent that was taken out of the channel: the session pauses and the chat says why."""
        from wingsdesk.server import channel_agents
        channel = session.get("channel", "general")
        if not self._is_agent(agent) or channel_agents.allowed(channel, agent):
            return False
        if self._store.pause(session["id"]):
            self._messages.add("system", f"The session is paused: it is {agent}'s turn, but {agent} is not in #{channel} any more. "
                               f"Skip this turn, or add {agent} in Members, click Continue and ask again.",
                               msg_type="system", channel=channel)
        return True

    def settle(self):
        """Somebody left a channel."""
        with self._lock:
            for session in self._store.list_all():
                if session.get("state") in ("active", "waiting") and (agent := self._get_expected_agent(session)):
                    self._pause_without(session, agent)

    def rename_channel(self, old_name: str, new_name: str):
        for channel, agent in [key for key in self._owed if key[0] == old_name]:
            self._owed[new_name, agent] = self._owed.pop((channel, agent))

    def get_active(self, channel: str) -> dict | None:
        """Get the active session for a channel, enriched with phase info."""
        session = self._store.get_active(channel)
        if not session:
            return None
        return self._enrich(session)

    def get_allowed_agent(self, channel: str) -> str | None:
        """If a session is active on this channel, return the agent whose turn it is.
        Returns None if no session is active (meaning all agents are allowed)."""
        session = self._store.get_active(channel)
        if not session or session.get("state") not in ("active", "waiting"):
            return None
        return self._get_expected_agent(session)

    def list_active(self) -> list[dict]:
        """List all active/waiting/paused sessions, enriched for the frontend."""
        active = []
        for session in self._store.list_all():
            if session.get("state") in RUNNING:
                active.append(self._enrich(session))
        return active

    def resume_active_sessions(self):
        """On server restart, resume any sessions that were in progress.

        Only re-trigger 'active' sessions. 'waiting' sessions already had
        their trigger sent before the restart — re-triggering would
        double-queue the same participant.
        """
        for session in self._store.list_all():
            if session.get("state") == "active":
                log.info("Resuming session %d (%s) from phase %d, turn %d",
                         session["id"], session.get("template_name", "?"),
                         session["current_phase"], session["current_turn"])
                self._trigger_current(session)

    def _is_agent(self, name: str) -> bool:
        """Check if name belongs to a registered agent (not a human)."""
        if self._registry:
            return self._registry.is_registered(name)
        return False

    # --- Message callback ---

    def _on_message(self, msg: dict):
        """Called on every new chat message. Checks if it advances a session."""
        channel = msg.get("channel", "general")
        sender = msg.get("sender", "")

        # A guest must not pause the owner's session or take a participant's turn.
        if msg.get("origin") == "guest" or member_agent(msg):
            return

        # Ignore system-generated messages (banners, phase markers, etc.)
        if sender == "system" or msg.get("type", "chat") not in ("chat", "decision"):
            return

        with self._lock:
            self._handle_participant_message(msg, channel, sender)

    def _handle_participant_message(self, msg: dict, channel: str, sender: str):
        session = self._store.get_active(channel)
        if not session:
            return

        if session["state"] == "review":  # words about the result are never the result: the agents answer them
            if not self._is_agent(sender) and msg.get("type", "chat") == "chat":
                self._reopen(session, msg["id"])
            return

        expected_agent = self._get_expected_agent(session)
        if not expected_agent:
            return

        cast_agents = set(session.get("cast", {}).values())
        sender_is_agent = self._is_agent(sender)

        # Agent not in this session's cast — ignore
        if sender_is_agent and sender not in cast_agents:
            return

        # A choice card asks for input; it is not the participant's completed turn.
        if msg.get("type") == "decision":
            if sender == expected_agent:
                self._store.set_choice(session["id"], msg["id"])
            return

        choice_id = session.get("choice_message_id")
        if choice_id is not None and not sender_is_agent and msg.get("reply_to") is not None:
            choice = self._messages.get_by_id(msg["reply_to"])
            if (choice and choice.get("type") == "decision"
                    and (choice.get("metadata") or {}).get("resolved")):
                if msg["reply_to"] == choice_id:
                    self._store.set_choice(session["id"], None)
                # Normal @mention routing wakes the participant with the answer.
                # An older card must not release the current question.
                return

        # A person's own turn ends with a click, so a remark or a question is never taken as the answer.
        if not sender_is_agent and sender == expected_agent:
            self._store.change(session["id"], own_words=msg["id"])
            return

        # A person may speak at any time. Every agent of the session is told to read it before its next answer.
        if not sender_is_agent and sender != expected_agent and self._is_agent(expected_agent):
            self._store.change(session["id"], said=[*session.get("said", []), msg["id"]][-20:])
            if choice_id is not None:  # answered in their own words
                self._store.set_choice(session["id"], None)
                if not re.search(rf"@{re.escape(expected_agent)}(?![\w-])", msg.get("text", ""), re.I) and session["state"] != "paused":
                    self._trigger_current(self._store.get(session["id"]))
            return

        if sender == expected_agent:
            if choice_id is not None or self._late(session, msg):
                return
            if session["state"] == "paused":  # kept until the person lets it go on
                self._store.change(session["id"], early_answer=msg["id"])
                return
            # Defer advance slightly so the triggering message broadcasts
            # before phase/completion banners are added
            threading.Timer(0.3, self._advance, args=(session, msg["id"])).start()
            return

        # Wrong agent spoke - ignore
        return

    # --- Engine core ---

    def takes(self, channel: str, message_id) -> bool:
        """This message sends a written result back to the discussion: the session asks its agents, nobody else does."""
        session = self._store.get_active(channel)
        return bool(session) and (session["state"] == "review" or session.get("reopened_by") == message_id)

    def _finish(self, session_id: int, message_id: int | None) -> dict | None:
        """The result is kept with the session: it outlives its message and its channel."""
        msg = self._messages.get_by_id(message_id) if message_id is not None else None
        return self._store.complete(session_id, message_id, **(dict(result=msg["text"], result_by=msg["sender"]) if msg else {}))

    def _agents(self, session: dict, roles=None) -> set:
        cast = session.get("cast", {})
        return {a for r, a in cast.items() if (roles is None or r in roles) and self._is_agent(a)}

    def _untold(self, session: dict, agent: str) -> list[int]:
        told = session.get("told") or {}
        return [i for i in session.get("said", []) if agent not in told.get(str(i), [])]

    def _reopen(self, session: dict, message_id: int | None = None):
        """Back to the discussion. A type without one lets the writer correct the result."""
        phases = self._plan(session)["phases"]
        back = max((i for i, p in enumerate(phases[:session["current_phase"]]) if p.get("talk")), default=session["current_phase"])
        said = [*session.get("said", []), message_id][-20:] if message_id is not None else session.get("said", [])
        session = self._store.go_to(session["id"], back, said=said, reopened_by=message_id, reopened=True, round=1, open={})
        if session:
            self.emit_current_phase_banner(session)
            self._trigger_current(session)

    def _next_round(self, session: dict, phase: dict, message_id) -> int | None:
        """The number of the next round of a discussion, or None when it is over."""
        number, limit = session.get("round", 1), (self._plan(session) or {}).get("limit", 3)
        agents = self._agents(session, phase["participants"])
        if any(self._untold(session, a) for a in agents):
            return number + 1  # a person said something that not everybody has answered
        still = session.get("open") or {}
        if number >= limit or not agents or all(still.get(a) is False for a in agents) and (number > 1 or session.get("reopened")):
            return None
        return number + 1

    def _advance(self, session: dict, message_id: int):
        """Advance once, only if this response still belongs to the current turn."""
        with self._lock:
            current = self._store.get(session["id"])
            if (current and current["state"] == "paused" and (current["current_phase"], current["current_turn"])
                    == (session["current_phase"], session["current_turn"])):
                self._store.change(current["id"], early_answer=message_id)  # paused in the moment between
                return
            if (not current or current["state"] not in ("active", "waiting")
                    or current.get("choice_message_id") is not None
                    or message_id <= current.get("last_choice_message_id", -1)
                    or (current["current_phase"], current["current_turn"])
                    != (session["current_phase"], session["current_turn"])):
                return
            self._advance_current(current, message_id)

    def _advance_current(self, session: dict, message_id: int):
        tmpl = self._plan(session)
        if not tmpl:
            self._store.interrupt(session["id"], "template not found")
            return

        phases = tmpl.get("phases", [])
        phase_idx = session["current_phase"]
        turn_idx = session["current_turn"]

        if phase_idx >= len(phases):
            self._store.complete(session["id"], message_id)
            return

        phase = phases[phase_idx]
        participants = phase.get("participants", [])
        agent = self._get_expected_agent(session)
        done = {"own_words": None}
        if message_id is not None:
            done["turns"] = [*session.get("turns", []), [message_id, agent]][-60:]
        if phase.get("talk"):
            words = (self._messages.get_by_id(message_id) or {}).get("text", "") if message_id is not None else ""
            done["open"] = {**(session.get("open") or {}), agent: not settled(words)}
        session = self._store.change(session["id"], **done) or session

        next_turn = turn_idx + 1
        if next_turn < len(participants):
            # More turns in this phase
            session = self._store.advance_turn(session["id"], message_id)
            if session:
                self._trigger_current(session)
        elif phase.get("talk") and (number := self._next_round(session, phase, message_id)):
            session = self._store.go_to(session["id"], phase_idx, message_id, round=number)
            if session:
                self.emit_current_phase_banner(session)
                self._trigger_current(session)
        else:
            # Phase complete
            next_phase = phase_idx + 1
            if next_phase < len(phases):
                # More phases
                session = self._store.go_to(session["id"], next_phase, message_id, round=1, open={})
                if session:
                    self.emit_current_phase_banner(session)
                    self._trigger_current(session)
            else:
                # Session complete - check if this was the output phase
                is_output = phase.get("is_output", False)
                if is_output and message_id is not None and self._is_agent(agent):
                    self._store.change(session["id"], state="review", draft_message_id=message_id)  # a person decides
                    return
                self._finish(session["id"], message_id if is_output else None)
                log.info("Session %d complete", session["id"])

    def _trigger_current(self, session: dict):
        """Trigger the agent whose turn it is."""
        tmpl = self._plan(session)
        if not tmpl:
            return

        phases = tmpl.get("phases", [])
        phase_idx = session["current_phase"]
        turn_idx = session["current_turn"]

        if phase_idx >= len(phases):
            return

        phase = phases[phase_idx]
        participants = phase.get("participants", [])

        if turn_idx >= len(participants):
            return

        role = participants[turn_idx]
        cast = session.get("cast", {})
        agent = cast.get(role)

        if not agent:
            log.warning("Session %d: no agent cast for role '%s'", session["id"], role)
            self._store.interrupt(session["id"], f"no agent for role '{role}'")
            return

        if not self._is_agent(agent):
            # Human's turn - just mark as waiting, don't trigger
            self._store.set_waiting(session["id"], agent)
            return

        # Mark waiting
        if not self._store.set_waiting(session["id"], agent):
            return  # ended just now: nobody is asked any more
        if self._pause_without(session, agent):
            return

        from wingsdesk.server import co_owner
        if (more := co_owner.order(session, agent)) is None:
            self.end_session(session["id"], f"the access of {session['co_owner']['name']} ended")
            return

        # Assemble the prompt
        prompt = self._assemble_prompt(session, tmpl, phase, role)
        if unread := self._untold(session, agent):
            told = {k: list(v) for k, v in (session.get("told") or {}).items()}
            for i in unread:
                told.setdefault(str(i), []).append(agent)
            everyone = self._agents(session)
            kept = [i for i in session["said"] if not everyone <= set(told.get(str(i), []))]
            self._store.change(session["id"], said=kept, told={str(i): told.get(str(i), []) for i in kept})

        # Trigger the agent
        channel = session.get("channel", "general")
        log.info("Session %d: triggering %s (%s) for phase '%s'",
                 session["id"], agent, role, phase["name"])

        try:
            self._trigger.trigger_sync(agent, channel=channel, prompt=prompt, **more)
        except Exception as exc:
            log.error("Session %d: failed to trigger %s: %s",
                      session["id"], agent, exc)

    def _assemble_prompt(self, session: dict, tmpl: dict, phase: dict,
                         role: str) -> str:
        """Build the session-aware prompt for an agent."""
        phases = tmpl.get("phases", [])
        phase_idx = session["current_phase"]
        total_phases = len(phases)

        channel = session.get("channel", "general")
        lines = [
            f"SESSION: {tmpl.get('name', '?')}",
        ]
        if session.get("goal"):
            lines.append(f"GOAL: {session['goal']}")
        lines += brief(session.get("setup") or {})
        if turns := session.get("turns"):
            lines.append("SAID IN THIS SESSION: " + ", ".join(f"#{i} {who}" for i, who in turns)
                         + f". Read all you don't know yet: chat_read(channel='{channel}', since_id={turns[0][0] - 1}).")
        if unread := self._untold(session, session.get("cast", {}).get(role)):
            lines.append("A PERSON WROTE DURING THIS SESSION: read message " + ", ".join(f"#{i}" for i in unread)
                         + " in this channel first. Answer every point of it and follow it.")
        elif session.get("reopened") and phase.get("talk"):
            lines.append("A PERSON READ THE RESULT AND WANTS MORE DISCUSSION: go deeper into what is disputed or was not argued.")
        lines.append(f"PHASE: {phase['name']} ({phase_idx + 1}/{total_phases})")
        lines.append(f"YOUR ROLE: {role}")
        lines.append(f"INSTRUCTION: {phase.get('prompt', '')}")
        if phase.get("talk"):
            still = [a for a, is_open in (session.get("open") or {}).items() if is_open]
            lines.append(f"ROUND: {session.get('round', 1)} of at most {tmpl.get('limit', 3)}."
                         + (f" Points are still open for {', '.join(still)}." if still else ""))
            lines.append(_TALK)

        # Dissent mandate for review/critique roles
        if role.lower() in _DISSENT_ROLES:
            lines.append(f"\n{_DISSENT_LINE}")

        if (channel, session.get("cast", {}).get(role)) in self._owed and self._newest(channel) > session.get("after_message", -1):
            lines.append("An earlier session request to you was taken back: do not answer it. "
                         f"Send the answer to this one with reply_to={self._newest(channel)}.")

        lines.append("")
        lines.append(f"IMPORTANT: You MUST respond using the 'chat_send' tool in the #{channel} channel. "
                      "The session flow is blocked until your message appears in the chat. "
                      "Do NOT respond only in your terminal.")
        lines.append("Read recent messages in the channel for context (use 'chat_read' or 'mcp read'), "
                      "then post your response. Stay focused on the session goal.")

        # Use double newlines to ensure separation in TUIs that might collapse single newlines
        return "\n\n".join(lines)

    def _get_expected_agent(self, session: dict) -> str | None:
        """Get the agent name expected to respond next."""
        tmpl = self._plan(session)
        if not tmpl:
            return None

        phases = tmpl.get("phases", [])
        phase_idx = session["current_phase"]
        turn_idx = session["current_turn"]

        if phase_idx >= len(phases):
            return None

        phase = phases[phase_idx]
        participants = phase.get("participants", [])

        if turn_idx >= len(participants):
            return None

        role = participants[turn_idx]
        cast = session.get("cast", {})
        return cast.get(role)

    def _enrich(self, session: dict) -> dict:
        """Add computed fields to a session dict for the frontend."""
        tmpl = self._plan(session)
        if tmpl:
            phases = tmpl.get("phases", [])
            session["total_phases"] = len(phases)
            phase_idx = session["current_phase"]
            if phase_idx < len(phases):
                phase = phases[phase_idx]
                session["phase_name"] = phase["name"]
                if phase.get("talk"):
                    session.update(talk=True, limit=tmpl.get("limit", 3))
                participants = phase.get("participants", [])
                turn_idx = session["current_turn"]
                if turn_idx < len(participants) and session["state"] != "review":
                    role = participants[turn_idx]
                    session["current_role"] = role
                    session["current_agent"] = session.get("cast", {}).get(role)
        return session
