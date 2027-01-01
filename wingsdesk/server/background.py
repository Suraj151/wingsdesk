"""Background threads: agent presence, unread mentions and due schedules."""

import json
import logging
import threading
import time as _time
from pathlib import Path

from wingsdesk.server import state
from wingsdesk.server.broadcast import _broadcast, _progress, _schedule_status, broadcast_status, run

log = logging.getLogger(__name__)


def _tags(schedule, text, channel):
    """The # tags picked when the message was written, as far as they still stand in it and exist."""
    if not schedule.get("refs"):
        return []
    from wingsdesk.server import refs
    shared = state.sharing and state.sharing.rooms.get(channel)
    return refs.check(schedule["refs"], text, channel, lambda: refs.workspaces(channel), refs.SHARED if shared else refs.KINDS)


def _dispatch_due(schedules, store):
    for found in schedules.run_due():
        s = schedules.still_due(found["id"])
        if not s:
            continue
        prompt = s.get("prompt", "")
        targets = s.get("targets", [])
        channel = s.get("channel", "general")
        if not prompt or not targets:
            schedules.sent(s)
            continue
        sender = s.get("created_by", "user")
        mention_str = " ".join(f"@{t}" for t in targets)
        full_text = f"{mention_str} {prompt}" if mention_str else prompt
        tags = _tags(s, full_text, channel)
        if s.get("co_owner"):
            from wingsdesk.server import co_owner
            if co_owner.over(channel, s["co_owner"]["member"]):
                continue  # not sent, and not used up: the end of the access puts the owner's version back
            state._event_loop.call_soon_threadsafe(co_owner.send, s, tags)
            schedules.sent(s)
            continue
        # store.add triggers _handle_new_message via callback,
        # which routes @mentions to agents — no manual trigger needed.
        store.add(
            sender,
            full_text,
            channel=channel,
            **(state.sharing.mark(channel) if state.sharing else {}),
            **({"metadata": {"refs": tags}} if tags else {}),
        )
        schedules.sent(s)


_failed: dict = {}


def _step(name, work, *args):
    """One part of a round. An error in it must not keep the others from running; the same one is written down once."""
    try:
        work(*args)
        _failed.pop(name, None)
    except Exception as error:
        if _failed.get(name) != repr(error):
            _failed[name] = repr(error)
            log.exception("%s failed", name)


FLAGS = {"*_recovered": "{} lost the connection for a moment and is back. If it doesn't answer, send your message again.",
         "*_stopped": "{} closed twice right after it started, so it isn't started again. Choose WingsDesk → Terminals to read "
                      "what it said last and to start it again."}
_shown_flags: set = set()


def _show_flags(folder):
    """What the program around an agent's terminal wants people to know. The note goes only after it was said, and one
    that can't be removed is said once."""
    for pattern, text in FLAGS.items():
        for flag in folder.glob(pattern):
            note = flag.name, flag.stat().st_mtime_ns
            if note not in _shown_flags:
                state.store.add("system", text.format(flag.read_text("utf-8").strip()))
                _shown_flags.add(note)
            flag.unlink()
            _shown_flags.discard(note)


_shown_unread: dict = {}


def _check_unread_mentions():
    """Show mentions an agent has not read, and prompt it again while it is idle."""
    from wingsdesk.server import mcp_bridge
    from wingsdesk.server.mention_watch import reminder
    for name, channel in mcp_bridge.mentions.due(mcp_bridge.is_active, state.agents.is_available):
        state.agents.trigger_sync(name, channel=channel, prompt=reminder(channel), guest=True, named=False)
    current = {}
    for name in state.registry.get_all_names():
        rows = mcp_bridge.mentions.unread(name)
        if rows:
            current[name] = ({ch: (row["id"], row["seconds"] // 60) for ch, row in rows.items()}, mcp_bridge.is_active(name))
    if current != _shown_unread:
        _shown_unread.clear()
        _shown_unread.update(current)
        _schedule_status()


PAGE_FRESH = 10  # seconds: while a page polls /api/overview, its readings are used and nothing is read twice


def _watch_limits():
    """Usage limits without a page: read the same agent state as /api/overview, only while no page asks for it."""
    from wingsdesk.server.usage_pause import UsagePause
    pause = getattr(state.agents, "pause", None)
    if not isinstance(pause, UsagePause):  # test doubles of the trigger
        return
    if _time.monotonic() - pause.polled >= PAGE_FRESH:
        status = state.agents.get_status()
        if any(row.get("available") for row in status.values()):
            from wingsdesk.agents import overview
            rows = overview.collect(state.config, state.registry.get_all(), status)["agents"]
            pause.observe(rows)
            pause.mark(rows)
            _progress.look(rows)
    state.agents.release_due()  # usage limits whose reset time passed: one hand-over each


def start(data_dir):
    # Background thread: check for wrapper recovery flag files
    _data_dir = Path(data_dir)

    _known_online: set[str] = set()  # last presence snapshot, to broadcast status on change

    _known_active = set()

    def _background_checks():
        next_check = 0
        import time as _time
        from wingsdesk.server import mcp_bridge, unheard
        uncertain = unheard.Uncertain(_data_dir)

        while True:
            _time.sleep(3)
            _step("Usage limit hand-over", _watch_limits)
            _step("Telling of refused answers", unheard.tell_refused)
            _step("Showing a note of an agent's terminal", _show_flags, _data_dir)

            # Pending instances (slot 2+) wait for human naming or agent claim.
            # No auto-confirm — identity must be explicitly resolved.

            # Presence expiry updates the status pills only: it does NOT deregister,
            # and nothing is posted to a channel.
            # Deregistration only happens via /api/deregister (wrapper shutdown)
            # OR the 60s crash timeout below.
            # Short timeout (10s) prevents slot theft when MCP tool calls are intermittent.
            try:
                now = _time.time()
                with mcp_bridge._presence_lock:
                    currently_online = {
                        name for name, ts in mcp_bridge._presence.items()
                        if now - ts < mcp_bridge.PRESENCE_TIMEOUT
                    }
                    currently_active = set()
                    for name, active in mcp_bridge._activity.items():
                        if active:
                            if now - mcp_bridge._activity_ts.get(name, 0) < mcp_bridge.ACTIVITY_TIMEOUT:
                                currently_active.add(name)
                            else:
                                mcp_bridge._activity[name] = False  # auto-expire

                # Crash timeout: if a wrapper hasn't heartbeated for 60s,
                # it's dead — deregister it to free the slot.
                _CRASH_TIMEOUT = 15
                # Token reclaim can precede the first heartbeat. Give the wrapper
                # one full timeout from reactivation without marking it online.
                registered = state.registry.get_all()
                for name, instance in registered.items():
                    with mcp_bridge._presence_lock:
                        last_seen = max(mcp_bridge._presence.get(name, 0), instance["registered_at"])
                    if last_seen > 0 and now - last_seen > _CRASH_TIMEOUT:
                        log.info(f"Crash timeout: deregistering {name} (no heartbeat for {_CRASH_TIMEOUT}s)")
                        # Sleep / crash path: keep the token reclaimable so the
                        # wrapper transparently recovers its identity on wake.
                        # (A deliberate /api/deregister below stays non-reclaimable.)
                        result = state.registry.deregister(name, reclaimable=True)
                        if result:
                            mcp_bridge.purge_identity(name, back=True)
                            state.registry.clean_renames_for(name)
                            renamed = result.get("_renamed_back")
                            if renamed:
                                mcp_bridge.migrate_identity(renamed["old"], renamed["new"])
                                state.store.rename_sender(renamed["old"], renamed["new"])
                                if state._event_loop:
                                    rename_event = json.dumps({
                                        "type": "agent_renamed",
                                        "old_name": renamed["old"],
                                        "new_name": renamed["new"],
                                    })
                                    run(_broadcast(rename_event))

                if _known_online != currently_online and state._event_loop:
                    run(broadcast_status())

                # Clear stale activity for agents that went offline
                with mcp_bridge._presence_lock:
                    stale_active = [n for n in mcp_bridge._activity
                                    if mcp_bridge._activity.get(n) and n not in currently_online]
                    for n in stale_active:
                        mcp_bridge._activity[n] = False
                    if stale_active:
                        currently_active -= set(stale_active)

                # Broadcast status on any change (online set or activity set)
                if currently_active != _known_active or _known_online != currently_online:
                    _known_active.clear()
                    _known_active.update(currently_active)
                    if state._event_loop:
                        run(broadcast_status())
                _known_online.clear()
                _known_online.update(currently_online)
                if state._event_loop:
                    state._event_loop.call_soon_threadsafe(_progress.expire, set(currently_online))
                _failed.pop("presence", None)
            except Exception as error:
                if _failed.get("presence") != repr(error):
                    _failed["presence"] = repr(error)
                    log.exception("The state of the agents could not be updated")
            _step("Looking for unread mentions", _check_unread_mentions)
            if _time.monotonic() >= next_check:
                next_check = _time.monotonic() + 30
                from wingsdesk.server import task_watch
                _step("Looking after tasks", task_watch.schedule, state, mcp_bridge)
                _step("Telling of uncertain requests", uncertain.check)

    threading.Thread(target=_background_checks, daemon=True).start()

    # --- Schedule runner: fires due scheduled prompts every 30s ---
    def _schedule_runner():
        import time as _time
        while True:
            _time.sleep(30)
            try:
                if not state.schedules:
                    continue
                _dispatch_due(state.schedules, state.store)
            except Exception:
                log.exception("schedule runner error")

    threading.Thread(target=_schedule_runner, daemon=True).start()
