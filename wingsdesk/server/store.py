"""JSONL message persistence for the chat room with observer callbacks."""

from bisect import bisect_left, bisect_right
from operator import itemgetter
import contextlib
import json
import logging
import os
import time
import uuid
from wingsdesk.server.work_store import Store, read_json, safe_db

# Agent disconnect lines are no longer written. The ones already in a saved
# log stay on disk but are left out of every read, so they neither clutter the
# page nor fill the last-N window an agent reads.
_HIDDEN_TYPES = frozenset({"leave"})
REACTABLE = frozenset({"chat", "decision"})  # people's and agents' messages; never system lines


from wingsdesk.reactions import reaction_emoji  # noqa: E402  one rule for the log, the host and the members


def member_agent(message):
    """Identify remote agents by membership, even when a local agent has the same name."""
    return message.get("owner_member_id") not in (None, "owner")


def reserved_channel(channel):
    """A remote membership key is never a destination for local history."""
    return isinstance(channel, str) and channel.strip().casefold().startswith("shared-")


class MessageStore(Store):
    def __init__(self, path: str):
        super().__init__(path)
        self._todos_path = self._path.parent / "todos.json"
        self._messages: list[dict] = []
        self.search_epoch = 0
        self._next_id: int = 0  # monotonically increasing, survives deletions
        self._todos: dict[int, str] = {}  # msg_id → "todo" | "done"
        self._delete_callbacks: list = []  # called on message deletion
        self.upload_dir = self._path.parent.parent / "uploads"  # Default fallback
        self._load()
        self._load_todos()

    def _load(self):
        self._ordered_ids = True
        if not self._path.exists():
            return
        max_id, unread = -1, []
        with open(self._path, "rb") as f:
            for i, line in enumerate(f):
                line = line.strip()
                if not line:
                    continue
                try:
                    # An unfinished letter at the end must not stop the server from starting.
                    msg = json.loads(line.decode("utf-8", "replace"))
                    # Preserve persisted ID; fall back to line number for legacy data
                    if type(msg.setdefault("id", i)) is not int:
                        raise ValueError("Invalid message number")
                    if not isinstance(msg.get("sender"), str) or not isinstance(msg.get("text"), str):
                        raise ValueError("Not a message")
                except (ValueError, AttributeError, RecursionError):
                    unread.append(line)
                    continue
                if msg["id"] <= max_id:
                    self._ordered_ids = False
                max_id = max(max_id, msg["id"])
                self._messages.append(msg)
        self._next_id = max_id + 1
        if unread:
            self._keep_lines(unread)
        self._end_last_line()

    def _keep_lines(self, lines):
        """The chat is written anew when a message is changed or deleted. Lines that can't be read are kept beside it."""
        kept = self._path.with_name(self._path.name + ".damaged-lines")
        have = set(kept.read_bytes().split(b"\n")) if kept.exists() else set()
        lines = [line for line in dict.fromkeys(lines) if line not in have]
        if lines:
            with open(kept, "ab") as f:
                f.write(b"\n".join(lines) + b"\n")
                f.flush()
                os.fsync(f.fileno())
            logging.getLogger(__name__).warning("%d lines of %s can't be read. Kept in %s", len(lines), self._path.name, kept)
            safe_db.tell("part of the chat")

    def _end_last_line(self):
        """After a stop in the middle of adding, the next message must not join the unfinished line."""
        with open(self._path, "rb") as f:
            whole = not f.seek(0, os.SEEK_END) or (f.seek(-1, os.SEEK_END), f.read(1))[1] == b"\n"
        if not whole:
            with open(self._path, "ab") as f:
                f.write(b"\n")

    def _append(self, msg):
        """Add the line and have it on the disk. On a full disk no half line stays behind: the next one would join it."""
        line = memoryview((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        with open(self._path, "ab", buffering=0) as f:
            start = f.seek(0, os.SEEK_END)
            try:
                while line:
                    line = line[f.write(line):]
                os.fsync(f.fileno())
            except OSError:
                with contextlib.suppress(OSError):
                    f.truncate(start)
                raise

    def next_id(self):
        with self._lock:
            return self._next_id

    def on_message(self, callback):
        """Register a callback(msg) called whenever a message is added."""
        self._callbacks.append(callback)

    def add(self, sender: str, text: str, msg_type: str = "chat",
            attachments: list | None = None, reply_to: int | None = None,
            channel: str = "general",
            metadata: dict | None = None,
            uid: str | None = None,
            timestamp: float | None = None,
            time_str: str | None = None,
            _bulk: bool = False, sharing: dict | None = None) -> dict:
        if reserved_channel(channel):
            raise ValueError("Team channel messages must go through the guest connection")
        with self._lock:
            ts = timestamp if timestamp is not None else time.time()
            msg = {
                "id": self._next_id,
                "uid": uid or str(uuid.uuid4()),
                "sender": sender,
                "text": text,
                "type": msg_type,
                "timestamp": ts,
                "time": time_str or time.strftime("%H:%M:%S"),
                "attachments": attachments or [],
                "channel": channel,
            }
            if sharing:
                msg.update(sharing)
            if reply_to is not None:
                msg["reply_to"] = reply_to
            if metadata:
                msg["metadata"] = metadata
            if not _bulk:
                self._append(msg)
            self._next_id += 1
            self._messages.append(msg)

        # Fire callbacks outside the lock (skip during bulk import)
        if not _bulk:
            for cb in self._callbacks:
                try:
                    cb(msg)
                except Exception:
                    pass

        return msg

    def resolve_decision(self, msg_id, username, chosen, *, custom=False):
        """Persist an answer and its linked chat reply together before notifying observers."""
        with self._lock:
            msg = next((m for m in self._messages if m["id"] == msg_id), None)
            if not msg:
                return None, "message not found"
            if msg.get("type") != "decision":
                return None, "not a decision message"
            meta = msg.get("metadata") or {}
            if meta.get("resolved"):
                return msg, "already resolved"
            if not custom and chosen not in meta.get("choices", []):
                return None, "invalid choice"
            sender = msg.get("sender")
            reply = {
                "id": self._next_id, "uid": str(uuid.uuid4()), "sender": username,
                "text": f"@{sender} {chosen}" if sender else chosen,
                "type": "chat", "timestamp": time.time(), "time": time.strftime("%H:%M:%S"),
                "attachments": [], "channel": msg.get("channel", "general"), "reply_to": msg_id,
            }
            if msg.get("shared_channel_id"):  # the members read the question, so they read the answer too
                reply.update(shared_channel_id=msg["shared_channel_id"], member_id="owner")
            updated = dict(msg, metadata=dict(meta, resolved=True, chosen=chosen, custom=custom))
            # A partial write must leave both the original log and in-memory card intact.
            idx = self._messages.index(msg)
            with self._snapshot() as tmp:
                for row in self._messages:
                    tmp.write(json.dumps(updated if row is msg else row, ensure_ascii=False) + "\n")
                tmp.write(json.dumps(reply, ensure_ascii=False) + "\n")
            self._messages[idx] = updated
            self.search_epoch += 1
            self._messages.append(reply)
            self._next_id += 1
        for cb in self._callbacks:
            try:
                cb(reply)
            except Exception:
                pass
        return updated, None

    def flush_bulk(self):
        """Write all in-memory messages to disk. Call after bulk add operations."""
        with self._lock:
            self._rewrite_jsonl()

    def react(self, msg_id: int, who: str, emoji: str):
        """WhatsApp rule: one reaction per person; the same again takes it back, another one replaces it.
        Returns (the message's reactions, None) or (None, why not)."""
        emoji = reaction_emoji(emoji)
        if emoji is None or not who:
            return None, "not an emoji"
        with self._lock:
            msg = next((m for m in self._messages if m["id"] == msg_id), None)
            if msg is None or msg.get("type") not in REACTABLE:
                return None, "message not found"
            reactions = dict(msg.get("reactions") or {})
            if not emoji or reactions.get(who) == emoji:
                if who not in reactions:
                    return reactions, None
                reactions.pop(who)
            else:
                reactions.pop(who, None)  # a new choice goes to the end, as WhatsApp lists the latest last
                reactions[who] = emoji
            before = msg.get("reactions")
            if reactions:
                msg["reactions"] = reactions
            else:
                msg.pop("reactions", None)
            try:
                self._rewrite_jsonl()
            except Exception:
                if before is None:
                    msg.pop("reactions", None)
                else:
                    msg["reactions"] = before
                raise
            return reactions, None

    def get_by_id(self, msg_id: int) -> dict | None:
        with self._lock:
            for m in self._messages:
                if m["id"] == msg_id:
                    return m
            return None

    def get_recent(self, count: int = 50, channel: str | None = None) -> list[dict]:
        with self._lock:
            recent = []
            for msg in reversed(self._messages):
                if msg.get("type") in _HIDDEN_TYPES or (channel and msg.get("channel", "general") != channel):
                    continue
                recent.append(msg)
                if len(recent) == count:
                    break
            recent.reverse()
            return recent[-count:] if count < 0 else recent

    def get_recent_of(self, channels, count: int | None) -> list[dict]:
        """get_recent for many channels at once, one channel after the other. The whole log is read once and not once for
        each channel: with 300 channels that held up every other request."""
        found = {channel: [] for channel in channels}
        with self._lock:
            for msg in reversed(self._messages):
                channel = msg.get("channel", "general")
                rows = found.get(channel) if isinstance(channel, str) else None
                if rows is not None and (count is None or len(rows) < count) and msg.get("type") not in _HIDDEN_TYPES:
                    rows.append(msg)
        return [msg for rows in found.values() for msg in reversed(rows)]

    def history_page(self, channels, limit, before=None):
        """Keep the newest rows per channel and return cursors for older rows."""
        batch = max(1, min(1000, 5000 // max(1, len(channels))))
        if limit is not None:
            batch = min(batch, limit)
        found = {ch: [] for ch in channels}
        more = {}
        pending = set(found)
        if not pending or batch <= 0:
            return [], {}
        with self._lock:
            end = len(self._messages)
            if before is not None and self._ordered_ids:
                end = bisect_left(self._messages, before, key=itemgetter("id"))
            for index in range(end - 1, -1, -1):
                msg = self._messages[index]
                ch = msg.get("channel", "general")
                if not isinstance(ch, str) or ch not in pending:
                    continue
                if msg.get("type") in _HIDDEN_TYPES or (before is not None and msg["id"] >= before):
                    continue
                rows = found[ch]
                if len(rows) >= batch:
                    if limit is None or limit > batch:
                        more[ch] = [rows[-1]["id"], None if limit is None else limit - batch]
                    pending.remove(ch)
                else:
                    rows.append(msg)
                    if len(rows) == limit:
                        pending.remove(ch)
                if not pending:
                    break
        return [m for rows in found.values() for m in reversed(rows)], more

    def get_since(self, since_id: int = 0, channel: str | None = None) -> list[dict]:
        with self._lock:
            start = (bisect_right(self._messages, since_id, key=itemgetter("id"))
                     if self._ordered_ids else 0)
            return [m for i in range(start, len(self._messages))
                    if (m := self._messages[i])["id"] > since_id
                    and m.get("type") not in _HIDDEN_TYPES
                    and (not channel or m.get("channel", "general") == channel)]

    def delete(self, msg_ids: list[int]) -> list[int]:
        """Delete messages by ID. Returns list of IDs actually deleted."""
        deleted = []
        deleted_attachments = []
        with self._lock:
            for mid in msg_ids:
                for i, m in enumerate(self._messages):
                    if m["id"] == mid:
                        # Collect attachment files for cleanup
                        for att in m.get("attachments", []):
                            url = att.get("url", "")
                            if url.startswith("/uploads/"):
                                deleted_attachments.append(url.split("/")[-1])
                        # Remove any associated todo
                        if mid in self._todos:
                            del self._todos[mid]
                        self._messages.pop(i)
                        deleted.append(mid)
                        break
            if deleted:
                self._rewrite_jsonl()
                self._save_todos()

        # Clean up uploaded images outside the lock
        for filename in deleted_attachments:
            filepath = self.upload_dir / filename
            if filepath.exists():
                try:
                    filepath.unlink()
                except Exception:
                    pass

        # Fire callbacks
        for cb in self._delete_callbacks:
            try:
                cb(deleted)
            except Exception:
                pass

        return deleted

    def on_delete(self, callback):
        """Register a callback(ids) called when messages are deleted."""
        self._delete_callbacks.append(callback)

    def update_message(self, msg_id: int, updates: dict) -> dict | None:
        """Update fields on a message in-place. Returns the updated message or None."""
        with self._lock:
            for m in self._messages:
                if m["id"] == msg_id:
                    if "id" in updates:
                        self._ordered_ids = False
                    m.update(updates)
                    self._rewrite_jsonl()
                    return dict(m)
            return None

    def update_metadata(self, changes: dict) -> list[dict]:
        """{message ID: its new metadata}. The log is written once, however many they are."""
        with self._lock:
            found = [m for m in self._messages if m["id"] in changes]
            for m in found:
                m["metadata"] = changes[m["id"]]
            if found:
                self._rewrite_jsonl()
            return [dict(m) for m in found]

    def _rewrite_jsonl(self):
        self.search_epoch += 1
        try:
            with self._snapshot() as stream:
                for row in self._messages:
                    stream.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            # Mutators already changed memory. Recover the last published log.
            next_id = self._next_id
            self._messages = []
            self._load()
            self._next_id = max(next_id, self._next_id)
            self._todos = {}
            self._load_todos()
            raise

    def clear(self, channel: str | None = None):
        """Wipe messages and rewrite the log file.
        If channel is given, only clear messages in that channel."""
        with self._lock:
            if channel:
                removed_ids = {m["id"] for m in self._messages if m.get("channel", "general") == channel}
                self._messages = [m for m in self._messages if m.get("channel", "general") != channel]
                self._rewrite_jsonl()
                # Clean up todos for cleared messages
                for tid in list(self._todos.keys()):
                    if tid in removed_ids:
                        del self._todos[tid]
                if removed_ids:
                    self._save_todos()
            else:
                removed_ids = {m["id"] for m in self._messages}
                self._messages.clear()
                self._rewrite_jsonl()
                self._todos.clear()
                self._save_todos()

        for callback in self._delete_callbacks:
            callback(list(removed_ids))

    def rename_channel(self, old_name: str, new_name: str):
        """Migrate all messages from old_name to new_name."""
        with self._lock:
            modified = False
            for m in self._messages:
                if m.get("channel") == old_name:
                    m["channel"] = new_name
                    if m.get("shared_channel_id"):
                        for file in m.get("attachments", []):
                            if file.get("file_id"):
                                file["url"] = f"/api/sharing/{new_name}/files/{file['file_id']}"
                    modified = True
            if modified:
                self._rewrite_jsonl()

    def rename_sender(self, old_name: str, new_name: str) -> int:
        """Rename sender on all messages from old_name to new_name. Returns count updated."""
        with self._lock:
            count = 0
            for m in self._messages:
                if m.get("sender") == old_name and m.get("origin") != "guest" and not member_agent(m):
                    m["sender"] = new_name
                    count += 1
            if count:
                self._rewrite_jsonl()
        return count

    def delete_channel(self, name: str):
        """Remove all messages belonging to a deleted channel."""
        with self._lock:
            original_len = len(self._messages)
            # Collect IDs of messages being removed so we can clean up their todos
            removed_ids = {m["id"] for m in self._messages if m.get("channel") == name}
            self._messages = [m for m in self._messages if m.get("channel") != name]
            if len(self._messages) != original_len:
                self._rewrite_jsonl()
                # Clean up todos that referenced deleted messages
                for tid in list(self._todos.keys()):
                    if tid in removed_ids:
                        del self._todos[tid]
                self._save_todos()

    # --- Todos ---

    def _load_todos(self):
        # Migrate old pins.json (list of ints) → todos.json (dict of id→status)
        old_pins = self._todos_path.parent / "pins.json"
        if old_pins.exists() and not self._todos_path.exists():
            try:
                ids = json.loads(old_pins.read_text("utf-8"))
                if isinstance(ids, list):
                    self._todos = {int(i): "todo" for i in ids}
                    self._save_todos()
                    old_pins.unlink()
            except Exception:
                pass

        raw = read_json(self._todos_path, "to-do marks", lambda marks: isinstance(marks, dict) and all(k.isdecimal() for k in marks))
        if raw is not None:
            self._todos = {int(k): v for k, v in raw.items()}

    def _save_todos(self):
        with self._snapshot(self._todos_path) as stream:
            json.dump(self._todos, stream, indent=2)

    def add_todo(self, msg_id: int) -> bool:
        with self._lock:
            if not any(m["id"] == msg_id for m in self._messages):
                return False
            self._todos[msg_id] = "todo"
            self._save_todos()
        return True

    def complete_todo(self, msg_id: int) -> bool:
        with self._lock:
            if msg_id not in self._todos:
                return False
            self._todos[msg_id] = "done"
            self._save_todos()
        return True

    def reopen_todo(self, msg_id: int) -> bool:
        with self._lock:
            if msg_id not in self._todos:
                return False
            self._todos[msg_id] = "todo"
            self._save_todos()
        return True

    def remove_todo(self, msg_id: int) -> bool:
        with self._lock:
            if msg_id not in self._todos:
                return False
            del self._todos[msg_id]
            self._save_todos()
        return True

    def get_todo_status(self, msg_id: int) -> str | None:
        return self._todos.get(msg_id)

    def get_todos(self) -> dict[int, str]:
        """Returns {msg_id: status} for all todos."""
        return dict(self._todos)

    @property
    def last_id(self) -> int:
        with self._lock:
            return self._messages[-1]["id"] if self._messages else -1
