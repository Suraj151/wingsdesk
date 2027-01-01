"""The page's WebSocket: first load, then the events the page sends."""

import asyncio
import contextlib
import json
import logging
import re
import sys

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from wingsdesk import channel_name, usernames
from wingsdesk.message_limits import MESSAGE_CHARS, TOO_LONG
from wingsdesk.sharing import safe_db
from wingsdesk.whole_text import loads
from wingsdesk.server import channel_agents, channels, checked_input, refs, respond_async, state
from wingsdesk.server.store import reserved_channel
from wingsdesk.server.broadcast import _broadcast, _progress, broadcast_clear, broadcast_settings, broadcast_status, broadcast_todo_update
from wingsdesk.server.commands import command
from wingsdesk.server.dispatch import _handle_new_message
from wingsdesk.server.routes import ask
from wingsdesk.server.settings import _page_settings, _save_settings, apply_room_subtitle

log = logging.getLogger(__name__)
UID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")

routes = APIRouter()


# --- WebSocket ---

# Each page gets one writer. Everything sent to the page (its history, live messages,
# status) goes into its queue in order and one task writes it out. A broadcast never
# waits on a slow page, and two parts of the server never write to the same socket
# at once. A page that stops reading is closed; it reconnects and reloads.
_PAGE_QUEUE_LIMIT = 20000


# A frame count alone permits gigabytes of large code blocks per stalled page.
_PAGE_QUEUE_BYTES = 16 * 1024 * 1024


def _attach_page_writer(websocket: WebSocket) -> asyncio.Task:
    queue: asyncio.Queue = asyncio.Queue()
    raw_send = websocket.send_text
    pending_bytes = 0
    drained = asyncio.Event()

    async def writer():
        nonlocal pending_bytes
        try:
            while True:
                data = await queue.get()
                if data is None:
                    return
                try:
                    await raw_send(data)
                except Exception:
                    state.ws_clients.discard(websocket)
                    return
                pending_bytes -= sys.getsizeof(data)
                if pending_bytes <= _PAGE_QUEUE_BYTES // 2:
                    drained.set()
                del data
        finally:
            drained.set()

    async def send_history(data):
        # Wait only inside this page's replay. A single oversized batch must
        # be able to drain on its own without building a second backlog.
        size = sys.getsizeof(data)
        async with asyncio.timeout(10):
            while pending_bytes and pending_bytes + size > _PAGE_QUEUE_BYTES and not task.done():
                drained.clear()
                await drained.wait()
            await send_text(data)
            while pending_bytes > _PAGE_QUEUE_BYTES // 2 and not task.done():
                drained.clear()
                await drained.wait()

    task = asyncio.create_task(writer())

    async def send_text(data: str):
        nonlocal pending_bytes
        if task.done() or task.cancelling():
            raise RuntimeError("this page's connection has closed")
        size = sys.getsizeof(data)
        if queue.qsize() >= _PAGE_QUEUE_LIMIT or (pending_bytes and pending_bytes + size > _PAGE_QUEUE_BYTES):
            state.ws_clients.discard(websocket)
            task.cancel()
            try:
                await websocket.close(code=1013, reason="not reading")
            except Exception:
                pass
            raise RuntimeError("this page stopped reading")
        pending_bytes += size
        queue.put_nowait(data)

    websocket._send_history = send_history
    websocket.send_text = send_text
    websocket._page_writer_stop = lambda: queue.put_nowait(None)
    return task


@routes.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    from wingsdesk.server.state import session_token, ws_clients
    # --- Security: validate session token on WebSocket connect ---
    import hmac
    from wingsdesk.server.gate import local_socket, socket_token
    token = socket_token(websocket)
    # Native clients can omit Origin. Every client still needs a valid session token.
    if not local_socket(websocket, state.config.get("server", {}).get("port", 8300), native=True):
        await websocket.close(code=4003, reason="forbidden origin")
        return
    # A browser offering protocols rejects an empty selection before it can read 4003.
    handshake = {"subprotocol": "wingsdesk"} if "wingsdesk" in websocket.scope.get("subprotocols", []) else {}
    if not session_token or not hmac.compare_digest(token.encode(), session_token.encode()):
        # Must accept before closing so the browser receives the close frame.
        # Code 4003 triggers an auto-reload in the client to pick up the new token.
        await websocket.accept(**handshake)
        await websocket.close(code=4003, reason="forbidden: invalid session token")
        return

    await websocket.accept(**handshake)
    writer = _attach_page_writer(websocket)
    ws_clients.add(websocket)
    page = respond_async.attach(websocket.query_params.get("page"), websocket)  # told when its slow answers are ready
    try:
        await _serve_page(websocket)
    finally:
        respond_async.detach(page, websocket)
        ws_clients.discard(websocket)
        websocket._page_writer_stop()
        try:
            await asyncio.wait([writer], timeout=0.1)
        finally:
            writer.cancel()
            await asyncio.gather(writer, return_exceptions=True)
            del websocket.send_text, websocket._page_writer_stop, websocket._send_history


async def _serve_page(websocket: WebSocket):

    # Send settings
    await websocket._send_history(json.dumps({"type": "settings", "data": _page_settings()}))

    # Send registered instances (used for pills/mentions)
    agent_cfg = state.registry.get_agent_config() if state.registry else {}
    initial = {"type": "agents", "data": agent_cfg}
    client = getattr(websocket, "client", None)
    if client and client.host in ("127.0.0.1", "::1", "localhost"):
        from wingsdesk.desktop.agents import provider_settings
        initial["providers"] = await asyncio.to_thread(provider_settings, state.config)
    await websocket.send_text(json.dumps(initial))

    # Send base agent colors (used for message coloring, no pills)
    base_colors = {}
    for name, cfg in state.config.get("agents", {}).items():
        base_colors[name] = {"color": cfg.get("color", "#888"), "label": cfg.get("label", name)}
    await websocket.send_text(json.dumps({"type": "base_colors", "data": base_colors}))

    # Send todos {msg_id: status}
    await websocket.send_text(json.dumps({"type": "todos", "data": state.store.get_todos()}))

    # Send rules
    await websocket._send_history(json.dumps({"type": "rules", "data": state.rules.list_all()}))

    # Send hats
    await websocket.send_text(json.dumps({"type": "hats", "data": state.agent_hats}))

    # Send jobs
    check_tasks = getattr(state.expectations, "has_unreadable_tasks", None)
    task_warning = callable(check_tasks) and await asyncio.to_thread(check_tasks) is True
    await websocket._send_history(json.dumps({"type": "jobs", "data": state.jobs.list_all(),
        "task_warning": task_warning,
        "damaged": [name for name, store in (("jobs", state.jobs), ("rules", state.rules))
                    if getattr(store, "backup", None)], "set_aside": safe_db.damaged,
        "team_off": state.sharing is None and "team channels" in safe_db.damaged}))

    # Send schedules
    await websocket._send_history(json.dumps({"type": "schedules", "data": state.schedules.list_all()}))

    # Send pending instances (so late-connecting browsers still see the naming lightbox)
    if state.registry:
        for inst in state.registry.get_all().values():
            if inst.get("state") == "pending":
                await websocket.send_text(json.dumps({
                    "type": "pending_instance",
                    "name": inst["name"],
                    "base": inst.get("base", ""),
                    "label": inst.get("label", inst["name"]),
                    "color": inst.get("color", "#888"),
                }))

    # Send history (per channel based on history_limit)
    limit_val = state.room_settings.get("history_limit", "all")
    count = None if limit_val == "all" else int(limit_val)

    history, older = state.store.history_page(state.room_settings["channels"], count)

    # Sort history by timestamp to interleave messages from different channels correctly
    history.sort(key=lambda m: m.get("timestamp", 0))

    # Saved messages have their own boundary; presence updates can arrive at
    # any time and must never make old history look like new chat.
    for offset in range(0, len(history), 100):
        await websocket._send_history(json.dumps({
            "type": "history", "messages": history[offset:offset + 100],
        }))
        await asyncio.sleep(0)
    await websocket.send_text(json.dumps({"type": "history_complete", "older": older}))

    await websocket.send_text(_progress.snapshot())
    from wingsdesk.server.routes import workspace_use
    for event in workspace_use.waiting():
        await websocket.send_text(json.dumps(event))
    # Send status
    await broadcast_status()

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                event = loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            event = {k: v for k, v in event.items() if v is not None or k == "agents"}  # null is the same as missing
            if why := checked_input.wrong(event, event=True):
                await websocket.send_json({"type": "error", "text": f"That did not work: {why}", "unsent": event.get("uid")})
                continue
            try:
                await _on_event(websocket, event)
            except (WebSocketDisconnect, OSError):
                raise
            except Exception:  # one event that can't be done must not cost the page its connection, and what is being written
                if websocket not in state.ws_clients:
                    raise
                log.exception("Page event %.40r", event.get("type"))
                await websocket.send_json({"type": "error", "text": "That did not work. Try again.", "unsent": event.get("uid"),
                                           "channel": event.get("new_name") or event.get("name")})

    except WebSocketDisconnect:
        state.ws_clients.discard(websocket)
    except OSError as error:  # The page connects again and shows what is saved. It must not seem to have worked.
        state.ws_clients.discard(websocket)
        log.exception("Could not save")
        with contextlib.suppress(Exception):
            await websocket.send_json({"type": "error", "text": f"This could not be saved: {error.strerror or error}. Check free disk space, "
                                       "then try again."})
    except Exception:
        state.ws_clients.discard(websocket)
        log.exception("WebSocket error")
    finally:
        from wingsdesk.server.routes import shared
        if shared.live:
            shared.live.windows.pop(websocket, None)
            shared.live.typing.pop(websocket,None)


async def _tell(websocket, **event):
    """For the window that asked. It may be closed by now: what it asked for goes on."""
    with contextlib.suppress(Exception):
        await websocket.send_json(event)


_beside = set()  # what takes longer than its window should wait


async def _meanwhile(websocket, name, work):
    """Deleting a channel, and a name that waits for that, can take long when a database is busy. The other things this
    window asks for go on then. Usually it is done at once, and in the order asked."""
    task = asyncio.create_task(work)
    if (await asyncio.wait([task], timeout=.3))[0]:
        return task.result()

    async def rest():
        try:
            await task
        except Exception:
            log.exception("#%s", name)
            await _tell(websocket, type="error", channel=name, text="That did not work. Check the free disk space, then try again.")
    late = asyncio.create_task(rest())
    _beside.add(late)
    late.add_done_callback(_beside.discard)


async def _name_free(websocket, name, old=None):
    """Whether a new channel, or the channel `old`, can get this name. True holds until the caller awaits something.
    The page is told when it takes a moment, and why it can't be."""
    told = False
    refuse = lambda text: _tell(websocket, type="error", channel=name, text=text)  # noqa: E731
    while not channels.unfinished() and not channels.own(name) and not channels.ready(name, old):
        asking = asyncio.create_task(channels.free(name, old))
        if not (await asyncio.wait([asking], timeout=2))[0] and not told:
            told = True
            await _tell(websocket, type="channel_waits", channel=name, text=f"The old #{name} is still being cleared away. Its name is free after that.")
        if not await asking:
            await refuse(f"#{name} can’t be used yet. {await asyncio.to_thread(channels.why, name)}")
            return False
    if note := channels.unfinished():
        await refuse(f"#{name} can’t be used yet: the rename of #{note[0]} is not finished. Check the free disk space, then restart WingsDesk to finish it.")
        return False
    if channels.own(name):
        await refuse(f"There is already a channel called #{name}.")
        return False
    if old and not channels.own(old):
        await refuse(f"There is no channel called #{old} any more.")
        return False
    return True


async def _create_channel(websocket, event, name):
    if not await _name_free(websocket, name):
        return
    # Missing means ordinary private channel. An explicit [] excludes even future agents.
    before = state.room_settings.get(channel_agents.KEY)
    if "agents" in event:
        agents = event["agents"]
        if not isinstance(agents, list) or any(
            not isinstance(n, str) or not state.registry.is_registered(n) for n in agents
        ):
            return await _tell(websocket, type="error", channel=name, text="An agent you chose is not here any more. Choose again.")
        state.room_settings[channel_agents.KEY] = {**channel_agents.lists(), name: list(dict.fromkeys(agents))}
    state.room_settings["channels"].append(name)
    try:
        _save_settings()
    except OSError:
        if before is None:
            state.room_settings.pop(channel_agents.KEY, None)
        else:
            state.room_settings[channel_agents.KEY] = before
        state.room_settings["channels"].remove(name)  # or its messages would be out of sight after a restart
        raise
    await broadcast_settings()


async def _rename_channel(websocket, old_name, new_name):
    if not await _name_free(websocket, new_name, old_name):
        return
    try:
        channels.change_name(old_name, new_name)
    finally:
        if channels.own(new_name):  # also when it broke off after that: the channel has its new name, and the rest follows
            await _renamed(old_name, new_name)


async def _renamed(old_name, new_name):
    # Tell clients to migrate DOM elements, before the new list: a page that only sees the
    # old name gone takes the channel for deleted and leaves it.
    rename_event = json.dumps({
        "type": "channel_renamed",
        "old_name": old_name,
        "new_name": new_name,
    })
    for c in list(state.ws_clients):
        try:
            await c.send_text(rename_event)
        except Exception:
            pass
    await broadcast_settings()


async def _delete_channel(websocket, name):
    if name in channels.unfinished():
        return await _tell(websocket, type="error", text=f"#{name} can’t be deleted yet: its rename is not finished. Check the free disk space, then restart WingsDesk to finish it.")
    try:
        if not await channels.remove(name):
            await _tell(websocket, type="error", text=f"#{name} is deleted, but some of what it had could not be removed yet. WingsDesk tries again at its next start.")
    except OSError:
        log.exception("#%s was not deleted", name)
        return await _tell(websocket, type="error", text=f"#{name} could not be deleted. Check the free disk space, then try again.")
    try:
        from wingsdesk.server.session_setup import mark_deleted
        for card in mark_deleted() if state.session_store else []:
            await _broadcast(json.dumps({"type": "message_update", "message": card}))
        _save_settings()
    finally:
        await broadcast_settings()  # it is gone, whatever could not be saved of that


async def _on_event(websocket, event):
    """One thing the page asks for."""
    if event.get("type") == "member_presence":
        from wingsdesk.server.routes import shared
        if shared.live:
            shared.live.presence(websocket, event.get("status"))
        return
    if event.get("type")=="typing":
        from wingsdesk.server.routes import shared
        if shared.live:
            shared.live.type(websocket,event.get("channel"),event.get("active"))
        return
    if reserved_channel(event.get("channel")):
        await websocket.send_json({"type": "error", "text": "Use the team channel connection."})
        return

    if event.get("type") == "react":
        from wingsdesk.server import reactions
        who = state.room_settings.get("username", "user")
        if "job_id" in event:
            _, error = reactions.react_in_job(event.get("job_id"), event.get("id"), who, event.get("emoji"))
        else:
            _, error = reactions.react(event.get("id"), who, event.get("emoji"))
        if error:
            await websocket.send_json({"type": "error", "text": f"The reaction was not saved: {error}."})
        return

    if event.get("type") == "older_history":
        channel = event.get("channel")
        if not isinstance(channel, str) or channel not in state.room_settings["channels"]:
            return
        cursor = event.get("cursor")
        if not isinstance(cursor, list) or len(cursor) != 2:
            return
        before, remaining = cursor
        if type(before) is not int or (remaining is not None and (type(remaining) is not int or remaining < 1)):
            return
        rows, cursors = state.store.history_page([channel], remaining, before)
        await websocket._send_history(json.dumps(dict(type="older_history", channel=channel,
            before=before, messages=rows, cursor=cursors.get(channel))))
        return

    if event.get("type") == "message":
        text = event.get("text", "")
        attachments = event.get("attachments", [])
        sender = event.get("sender") or state.room_settings.get("username", "user")
        channel = event.get("channel", "general")
        # The page's own number for this message, so it knows which one arrived and which one didn't.
        uid = event.get("uid")
        if not isinstance(uid, str) or not UID.fullmatch(uid):
            uid = None
        if (not isinstance(text, str) or not isinstance(sender, str)
                or not isinstance(channel, str) or not isinstance(attachments, list)
                or not all(isinstance(item, dict) for item in attachments)):
            return
        channel = channels.current(channel)
        if not channels.own(channel):
            await websocket.send_json({"type": "error", "text": f"#{channel} was deleted. Your message was not sent.", "unsent": uid})
            return
        text = text.strip()
        host = state.sharing
        room = host.rooms.get(channel) if host else None
        if room and len(text) > MESSAGE_CHARS:  # it would look sent here, and every member's app would leave it out
            await websocket.send_json({"type": "error", "text": f"Not sent. {TOO_LONG}", "unsent": uid})
            return
        reply_to = event.get("reply_to")
        if reply_to is not None:
            if type(reply_to) not in (int, str):
                return
            try:
                reply_to = int(reply_to)
            except ValueError:
                return

        if not text and not attachments:
            return

        # Command handling
        if text.startswith("/"):
            cmd, _ = command(text)
            if cmd == "/clear":
                state.store.clear(channel=channel)
                await broadcast_clear(channel=channel)
                return
            if cmd == "/continue":
                state.router.continue_routing(channel)
                state.store.add("system", "The agents can answer each other again.", msg_type="system", channel=channel)
                await broadcast_status()
                return
            # Broadcast slash commands — expand without storing the raw command.
            # _handle_new_message will store the expanded version.
            if cmd:
                await _handle_new_message({"sender": sender, "text": text, "channel": channel})
                return

        # Store message — the on_message callback handles broadcast + triggers
        shared = dict(shared_channel_id=room, member_id="owner") if room else None
        if room and attachments:
            try:
                attachments = host.files.drafts(room, "owner", [a.get("file_id") for a in attachments], channel)
            except HTTPException:
                await websocket.send_json({"type": "error", "text": "Upload these files again in this channel.", "unsent": uid})
                return
        # Only the page's own tags: an agent's or guest's message never comes through here.
        tags = refs.check(event.get("refs"), text, channel, lambda: refs.workspaces(channel), refs.SHARED if room else refs.KINDS)
        if started := [int(t["id"]) for t in tags if t.get("start") and not room]:  # before the agents can read the job
            asked = ask._running(state.router.get_targets(sender, text, channel))
            for job_id in started if asked else []:
                state.jobs.ask(job_id, sorted(asked))
        try:
            msg = state.store.add(sender if not room else host.owner, text, attachments=attachments,
                                  reply_to=reply_to, channel=channel, sharing=shared, uid=uid,
                                  metadata={**(ask.mark(event, sender, text) or {}), **({"refs": tags} if tags else {})} or None)
        except OSError as error:
            log.exception("Could not save a message")
            await websocket.send_json({"type": "error", "text": "Your message was not sent, because it could not be saved: "
                                       f"{error.strerror or error}. Check free disk space, then send it again.", "unsent": uid})
            return
        if room:
            host.record(msg)

    elif event.get("type") == "delete":
        ids = event.get("ids", [])
        if ids:
            deleted = state.store.delete([int(i) for i in ids])
            state.expectations.deleted(deleted)
            if deleted:
                data = json.dumps({"type": "delete", "ids": deleted})
                dead = set()
                for client in list(state.ws_clients):
                    try:
                        await client.send_text(data)
                    except Exception:
                        dead.add(client)
                state.ws_clients.difference_update(dead)
        return

    elif event.get("type") == "todo_add":
        msg_id = event.get("id")
        if msg_id is not None:
            state.store.add_todo(int(msg_id))
            await broadcast_todo_update(int(msg_id), "todo")
        return

    elif event.get("type") == "todo_toggle":
        msg_id = event.get("id")
        if msg_id is not None:
            mid = int(msg_id)
            status = state.store.get_todo_status(mid)
            if status == "todo":
                state.store.complete_todo(mid)
                await broadcast_todo_update(mid, "done")
            elif status == "done":
                state.store.reopen_todo(mid)
                await broadcast_todo_update(mid, "todo")
        return

    elif event.get("type") == "todo_remove":
        msg_id = event.get("id")
        if msg_id is not None:
            state.store.remove_todo(int(msg_id))
            await broadcast_todo_update(int(msg_id), None)
        return

    elif event.get("type") in ("decision_propose", "rule_propose"):
        text = event.get("text") or event.get("decision", "")
        text = text.strip()
        author = event.get("author") or event.get("owner") or state.room_settings.get("username", "user")
        reason = event.get("reason", "")
        is_human = author.lower() == state.room_settings.get("username", "user").lower()
        if text:
            rule = state.rules.propose(text, author, reason)
            if rule:
                if is_human:
                    # Human-created rules go straight to draft, no card
                    state.rules.make_draft(rule["id"])
                else:
                    # Agent proposals get a card in the timeline
                    channel = event.get("channel", "general")
                    msg = state.store.add(
                        author, f"Rule proposal: {text}",
                        msg_type="rule_proposal",
                        channel=channel,
                        metadata={"rule_id": rule["id"], "text": text, "status": "pending"},
                    )
                    # store.add() fires _on_store_message → broadcast already.
                    # Do NOT call broadcast(msg) again here.
        return

    elif event.get("type") in ("decision_approve", "rule_activate"):
        rid = event.get("id")
        if rid is not None:
            if not state.rules.activate(int(rid)):
                await websocket.send_text(json.dumps({
                    "type": "rule_error", "error": "Rule no longer exists. Refresh the page.",
                }))
        return

    elif event.get("type") in ("decision_unapprove", "rule_deactivate"):
        rid = event.get("id")
        if rid is not None:
            state.rules.deactivate(int(rid))
        return

    elif event.get("type") == "rule_make_draft":
        rid = event.get("id")
        if rid is not None:
            state.rules.make_draft(int(rid))
        return

    elif event.get("type") in ("decision_edit", "rule_edit"):
        rid = event.get("id")
        if rid is not None:
            state.rules.edit(
                int(rid),
                text=event.get("text") or event.get("decision"),
                reason=event.get("reason"),
            )
        return

    elif event.get("type") in ("decision_delete", "rule_delete"):
        rid = event.get("id")
        if rid is not None:
            state.rules.delete(int(rid))
        return

    elif event.get("type") == "rule_remind":
        state.rules.set_remind()
        remind_data = json.dumps({"type": "rules_remind", "data": {}})
        for client in list(state.ws_clients):
            try:
                await client.send_text(remind_data)
            except Exception:
                pass
        return

    elif event.get("type") == "update_settings":
        new = event.get("data", {})
        if "title" in new and isinstance(new["title"], str):
            state.room_settings["title"] = new["title"].strip() or "WingsDesk"
        apply_room_subtitle(new)
        if "username" in new and isinstance(new["username"], str):
            username = new["username"].strip()
            agents = [n for i in (state.registry.get_all().values() if state.registry else ())
                      for n in (i.get("name"), i.get("label")) if n]
            # Every other setting sends the name along: only a new one has to follow the rule.
            wrong = "" if username in ("", state.room_settings.get("username")) else usernames.refused(username, agents)
            username = username or "user"
            if wrong:
                await websocket.send_json({"type": "error", "text": wrong})
            elif state.sharing and state.sharing.guest_name_taken(username):
                await websocket.send_json({"type": "error", "text": "A guest already uses that username."})
            else:
                state.room_settings["username"] = username
        if "font" in new and new["font"] in ("mono", "serif", "sans"):
            state.room_settings["font"] = new["font"]
        if "max_agent_hops" in new:
            try:
                hops = int(new["max_agent_hops"])
                hops = max(1, min(hops, 1000))
                state.room_settings["max_agent_hops"] = hops
                state.router.max_hops = hops
            except (ValueError, TypeError):
                pass
        if "contrast" in new and new["contrast"] in ("normal", "high"):
            state.room_settings["contrast"] = new["contrast"]
        if "rules_refresh_interval" in new:
            try:
                ri = int(new["rules_refresh_interval"])
                state.room_settings["rules_refresh_interval"] = max(0, min(ri, 100))
            except (ValueError, TypeError):
                pass
        if "history_limit" in new:
            val = str(new["history_limit"]).strip().lower()
            if val == "all":
                state.room_settings["history_limit"] = "all"
            else:
                try:
                    val_int = int(val)
                    state.room_settings["history_limit"] = max(1, val_int)
                except (ValueError, TypeError):
                    pass
        if "custom_roles" in new and isinstance(new["custom_roles"], list):
            state.room_settings["custom_roles"] = [
                str(r).strip()[:20] for r in new["custom_roles"]
                if isinstance(r, str) and r.strip()
            ][:20]
        _save_settings()
        await broadcast_settings()

    elif event.get("type") == "rename_agent":
        agent_name = (event.get("name") or "").strip()
        new_label = (event.get("label") or "").strip()
        if agent_name and new_label and state.registry:
            # Derive a sanitized sender ID from the label
            import re as _re
            new_id = _re.sub(r'[^a-z0-9-]', '', new_label.lower().replace(' ', '-')).strip('-')
            if not new_id:
                new_id = agent_name  # fallback: keep old name, just change label
            if state.sharing and (state.sharing.guest_name_taken(new_id) or
                                  state.sharing.guest_name_taken(new_label)):
                await websocket.send_json({"type": "error", "text": "A guest already uses that agent name."})
                return
            if new_id == agent_name:
                # Same ID — label-only change
                state.registry.set_label(agent_name, new_label)
            else:
                result = state.registry.rename(agent_name, new_id, new_label)
                if isinstance(result, str):
                    # Rename failed (collision etc.) — fall back to label-only
                    state.registry.set_label(agent_name, new_label)
                else:
                    # Migrate presence + cursors to new name
                    from wingsdesk.server import mcp_bridge
                    mcp_bridge.migrate_identity(agent_name, new_id)
                    # Update sender on all historical messages
                    state.store.rename_sender(agent_name, new_id)
                    # Notify clients so they can update sender in DOM
                    rename_event = json.dumps({
                        "type": "agent_renamed",
                        "old_name": agent_name,
                        "new_name": new_id,
                    })
                    await _broadcast(rename_event)
        return

    elif event.get("type") == "name_pending":
        # Human names a pending instance (from lightbox)
        agent_name = (event.get("name") or "").strip()
        new_label = (event.get("label") or "").strip()
        if agent_name and state.registry:
            if not new_label:
                # Accept default name
                state.registry.confirm_pending(agent_name)
            else:
                import re as _re
                new_id = _re.sub(r'[^a-z0-9-]', '', new_label.lower().replace(' ', '-')).strip('-')
                if not new_id:
                    new_id = agent_name
                if state.sharing and (state.sharing.guest_name_taken(new_id) or
                                      state.sharing.guest_name_taken(new_label)):
                    await websocket.send_json({"type": "error", "text": "A guest already uses that agent name."})
                    return
                if new_id == agent_name:
                    # Same ID — just update label and confirm
                    state.registry.set_label(agent_name, new_label)
                    state.registry.confirm_pending(agent_name)
                else:
                    result = state.registry.rename(agent_name, new_id, new_label)
                    if isinstance(result, str):
                        # Rename failed — just confirm with label
                        state.registry.set_label(agent_name, new_label)
                        state.registry.confirm_pending(agent_name)
                    else:
                        # Rename succeeded — confirm new name
                        state.registry.confirm_pending(new_id)
                        from wingsdesk.server import mcp_bridge
                        mcp_bridge.migrate_identity(agent_name, new_id)
                        # Update sender on all historical messages
                        state.store.rename_sender(agent_name, new_id)
                        rename_event = json.dumps({
                            "type": "agent_renamed",
                            "old_name": agent_name,
                            "new_name": new_id,
                        })
                        await _broadcast(rename_event)
        return

    elif event.get("type") == "channel_create":
        name = (event.get("name") or "").strip().lower()
        if not channel_name.valid(name):
            return await _tell(websocket, type="error", channel=event.get("name"), text="This name can’t be used for a channel. Choose another one.")
        await _meanwhile(websocket, name, _create_channel(websocket, event, name))

    elif event.get("type") == "channel_rename":
        old_name = (event.get("old_name") or "").strip().lower()
        new_name = (event.get("new_name") or "").strip().lower()
        if old_name in ("", "general") or not channel_name.valid(new_name) or new_name == old_name:
            return await _tell(websocket, type="error", channel=event.get("new_name"), text="This name can’t be used for the channel. Choose another one.")
        await _meanwhile(websocket, new_name, _rename_channel(websocket, old_name, new_name))

    elif event.get("type") == "channel_delete":
        name = (event.get("name") or "").strip().lower()
        if name == "general":
            return
        if name not in state.room_settings["channels"]:
            return
        await _meanwhile(websocket, name, _delete_channel(websocket, name))
