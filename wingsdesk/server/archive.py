"""Export/import archive for project history (chat, jobs, rules, summaries)."""

import contextlib
import hashlib
import io
import json
import math
import threading
import time
import uuid
import zipfile

from wingsdesk import channel_name
from wingsdesk.server.jobs import job_record
from wingsdesk.whole_text import loads

SCHEMA_VERSION = 1
MAX_IMPORT_SIZE = 50 * 1024 * 1024  # 50MB uncompressed

_import_lock = threading.Lock()


def _fingerprint(record: dict) -> str:
    """Deterministic fingerprint for legacy records without uid."""
    # Use fields that exist on the record type (messages vs jobs vs rules)
    parts = [str(part) for part in (
        record.get("sender", "") or record.get("created_by", ""),
        record.get("text", "") or record.get("title", ""),
        str(record.get("timestamp", "") or record.get("created_at", "")),
        record.get("channel", ""),
        record.get("body", ""),
    )]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def _ensure_uid(record: dict) -> str:
    """Return existing uid or generate a fingerprint-based one."""
    if record.get("uid"):
        return record["uid"]
    return "fp-" + _fingerprint(record)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def build_export(store, jobs_store, rules_store, summary_store,
                 app_version: str = "") -> bytes:
    """Build a zip archive from current stores. Returns zip bytes."""
    buf = io.BytesIO()

    # Collect data
    messages = store.get_recent(count=999_999_999)
    by_id = {m["id"]: m for m in messages}
    jobs_list = jobs_store.list_all() if jobs_store else []
    rules_list = rules_store.list_all() if rules_store else []
    summaries = summary_store.get_all() if summary_store else {}

    # Build messages JSONL
    messages_lines = []
    for msg in messages:
        exported = dict(msg)
        exported["uid"] = _ensure_uid(msg)
        # Convert reply_to int to reply_to_uid if possible
        if "reply_to" in exported:
            if replied := by_id.get(exported["reply_to"]):
                exported["reply_to_uid"] = _ensure_uid(replied)
        messages_lines.append(json.dumps(exported, ensure_ascii=False))

    # Build jobs
    exported_jobs = []
    for job in jobs_list:
        ej = dict(job)
        ej["uid"] = _ensure_uid(job)
        # Ensure job messages have uids
        exported_msgs = []
        for jm in ej.get("messages", []):
            ejm = dict(jm)
            ejm["uid"] = jm.get("uid") or "fp-" + hashlib.sha256(
                f"{jm.get('sender', '')}|{jm.get('text', '')}|{jm.get('timestamp', '')}".encode()
            ).hexdigest()[:16]
            exported_msgs.append(ejm)
        ej["messages"] = exported_msgs
        # Convert anchor_msg_id to anchor_message_uid
        anchor_id = ej.get("anchor_msg_id")
        if anchor_id in by_id:
            ej["anchor_message_uid"] = _ensure_uid(by_id[anchor_id])
        exported_jobs.append(ej)

    # Build rules
    exported_rules = []
    for rule in rules_list:
        er = dict(rule)
        er["uid"] = _ensure_uid(rule)
        exported_rules.append(er)

    # Build summaries
    exported_summaries = []
    for channel, summary in summaries.items():
        es = dict(summary)
        es["channel"] = channel
        es["uid"] = summary.get("uid", str(uuid.uuid4()))
        exported_summaries.append(es)

    # Build manifest
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "archive_id": str(uuid.uuid4()),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "product": "wingsdesk",
        "app_version": app_version,
        "counts": {
            "messages": len(messages_lines),
            "jobs": len(exported_jobs),
            "rules": len(exported_rules),
            "summaries": len(exported_summaries),
        },
        "attachments_included": False,
    }

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        zf.writestr("messages.jsonl", "\n".join(messages_lines) + "\n" if messages_lines else "")
        zf.writestr("jobs.json", json.dumps(exported_jobs, indent=2, ensure_ascii=False))
        zf.writestr("rules.json", json.dumps(exported_rules, indent=2, ensure_ascii=False))
        zf.writestr("summaries.json", json.dumps(exported_summaries, indent=2, ensure_ascii=False))

    return buf.getvalue()


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------

def import_archive(zip_bytes: bytes, store, jobs_store, rules_store,
                   summary_store, channel_list: list[str],
                   max_channels: int | None = None) -> dict:
    """Import a zip archive, merging into current stores.

    Returns a report dict with counts and warnings.
    """
    # Issue #5: import lock prevents concurrent imports
    if not _import_lock.acquire(blocking=False):
        return {"ok": False, "error": "import already running"}

    try:
        return _do_import(zip_bytes, store, jobs_store, rules_store,
                          summary_store, channel_list, max_channels)
    finally:
        _import_lock.release()


def _do_import(zip_bytes, store, jobs_store, rules_store,
               summary_store, channel_list, max_channels):
    warnings = []

    # Validate zip
    try:
        zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    except zipfile.BadZipFile:
        return {"ok": False, "error": "invalid zip archive"}

    # Check total uncompressed size
    total_size = sum(info.file_size for info in zf.infolist())
    if total_size > MAX_IMPORT_SIZE:
        return {"ok": False, "error": f"archive too large ({total_size // 1024 // 1024}MB, limit {MAX_IMPORT_SIZE // 1024 // 1024}MB)"}

    # Everything is read and checked before the first change: an archive can come from anywhere.
    try:
        found = {info.filename: zf.read(info) for info in zf.infolist() if info.filename in FILES}
    except Exception:  # damaged contents, a password, an unknown compression
        return {"ok": False, "error": "This archive is damaged. Export it again."}
    if "manifest.json" not in found:
        return {"ok": False, "error": "missing manifest.json"}
    try:
        manifest = loads(found["manifest.json"])
        version = manifest.get("schema_version", 0)
        if type(version) is not int:
            raise ValueError
    except (ValueError, AttributeError):
        return {"ok": False, "error": "corrupt manifest.json"}
    if version > SCHEMA_VERSION:
        return {"ok": False, "error": f"unsupported archive schema_version: {version}. Update wingsdesk to import this archive."}

    def rows(name):
        """The records of one file. One that is not a record is left out and counted."""
        if name not in found:
            return [], 0
        if name.endswith(".jsonl"):
            data = []
            for line in found[name].decode("utf-8", "replace").split("\n"):
                if line.strip():
                    try:
                        data.append(loads(line))
                    except ValueError:
                        data.append(None)
        else:
            try:
                data = loads(found[name])
                if not isinstance(data, list):
                    raise ValueError
            except ValueError:
                warnings.append(f"{name} was malformed; skipped")
                return [], 0
        good = [row for row in data if isinstance(row, dict)]
        return good, len(data) - len(good)

    messages, odd_messages = rows("messages.jsonl")
    archived_jobs, odd_jobs = rows("jobs.json")
    archived_rules, odd_rules = rows("rules.json")
    archived_summaries, odd_summaries = rows("summaries.json")

    report = {
        "ok": True,
        "mode": "merge",
        "archive": {"archive_id": manifest.get("archive_id", ""), "schema_version": version, "created_at": manifest.get("created_at", "")},
        "sections": {},
        "channels": {"created": [], "remapped": [], "skipped": []},
        "warnings": warnings,
    }

    def resolve_channel(ch):
        if ch is None or ch == "":
            return "general"
        if ch in channel_list:
            return ch
        # A channel of the archive that is not here yet is made, as many as there are (channels have no number limit).
        if channel_name.valid(ch):
            channel_list.append(ch)
            report["channels"]["created"].append(ch)
            return ch
        # Only a name that can't be a channel goes to general, and the report says so.
        if not any(r["from"] == ch for r in report["channels"]["remapped"]):
            report["channels"]["remapped"].append({"from": ch, "to": "general", "reason": "invalid"})
        return "general"

    # --- Rules and jobs first: cards and # tags in the messages lead to their numbers, which are new here ---
    def numbers_of(kept):
        return {_ensure_uid(r): r["id"] for r in kept}

    rule_report = {"created": 0, "duplicates": 0, "conflicts": 0, "skipped": odd_rules}
    rule_numbers = {}  # number in the archive -> number here
    if rules_store:
        here, new = numbers_of(rules_store.list_all()), {}
        for rule in archived_rules:
            uid = _uid(rule)
            if uid in here or uid in new:
                rule_report["duplicates"] += 1
                continue
            if not _text(rule.get("text")).strip():
                rule_report["skipped"] += 1
                continue
            status = rule.get("status")
            row = dict(uid=uid, text=_text(rule["text"]), author=_text(rule.get("author")) or "import", reason=_text(rule.get("reason")),
                       status=status if status in ("active", "draft", "archived") else "pending", created_at=_time(rule.get("created_at")) or time.time())
            if status == "archived":
                row["archived_at"] = _time(rule.get("archived_at")) or time.time()
            # Without a list a rule holds everywhere. One that had a list never becomes such a rule.
            places = rule.get("channels", [rule["channel"]] if rule.get("channel") else None)
            if places is not None:
                places = [c for c in places if c in channel_list or channel_name.valid(c)] if isinstance(places, list) else []
                row["channels"] = list(dict.fromkeys(resolve_channel(c) for c in places))
                if not places and row["status"] in ("active", "draft", "pending"):
                    row.update(status="archived", archived_at=time.time())  # it held only in team channels: kept to read
            new[uid] = row
        rules_store.bring_in(list(new.values()))
        rule_report["created"] = len(new)
        here = numbers_of(rules_store.list_all())
        rule_numbers = {r["id"]: here[_uid(r)] for r in archived_rules if type(r.get("id")) is int and _uid(r) in here}

    job_report = {"created": 0, "updated": 0, "messages_created": 0, "duplicates": 0, "conflicts": 0, "skipped": odd_jobs}
    job_numbers, new_jobs = {}, {}
    if jobs_store:
        here = numbers_of(jobs_store.list_all())
        for job in archived_jobs:
            uid = _uid(job)
            if uid in here or uid in new_jobs:
                job_report["duplicates"] += 1
                continue
            talk = [m for m in job["messages"] if isinstance(m, dict)] if isinstance(job.get("messages"), list) else []
            status, created = job.get("status"), _time(job.get("created_at")) or time.time()
            new_jobs[uid] = job_record(
                title=_text(job.get("title")).strip() or "Imported job", job_type=_text(job.get("type")) or "job",
                channel=resolve_channel(job.get("channel")), created_by=_text(job.get("created_by")) or "import", body=_text(job.get("body")),
                assignee=_text(job.get("assignee")), uid=uid, status=status if status in ("open", "done", "archived") else "done",
                created_at=created, updated_at=_time(job.get("updated_at")) or created)
            for n, m in enumerate(talk):
                new_jobs[uid]["messages"].append(_job_message(n, m, created))
        jobs_store.bring_in(list(new_jobs.values()))
        job_report["created"] = len(new_jobs)
        job_report["messages_created"] = sum(len(j["messages"]) for j in new_jobs.values())
        here = numbers_of(jobs_store.list_all())
        job_numbers = {j["id"]: here[_uid(j)] for j in archived_jobs if type(j.get("id")) is int and _uid(j) in here}

    # --- Messages (uid, timestamp, time and reply links stay) ---
    msg_report = {"created": 0, "duplicates": 0, "conflicts": 0, "skipped": odd_messages}
    here = numbers_of(store.get_recent(count=999_999_999))
    replies, added = [], []
    try:
        for msg in messages:
            uid = _uid(msg)
            if uid in here:
                msg_report["duplicates"] += 1
                continue
            if not _text(msg.get("text")).strip() and not _attachments(msg.get("attachments")):
                msg_report["skipped"] += 1  # nothing to show
                continue
            row = store.add(
                sender=_text(msg.get("sender")) or "unknown", text=_text(msg.get("text")), msg_type=_text(msg.get("type")) or "chat",
                attachments=_attachments(msg.get("attachments")), channel=resolve_channel(msg.get("channel")),
                metadata=_metadata(msg.get("metadata"), job_numbers, rule_numbers), uid=uid, timestamp=_time(msg.get("timestamp")),
                time_str=_text(msg.get("time")) or None, _bulk=True)
            here[uid] = row["id"]
            added.append(row)
            if isinstance(msg.get("reply_to_uid"), str):
                replies.append((row, msg["reply_to_uid"]))
        for row, uid in replies:
            if uid in here:
                row["reply_to"] = here[uid]
    finally:
        if added:
            store.flush_bulk()  # one save for all of them
    msg_report["created"] = len(added)
    anchors = {uid: here[job["anchor_message_uid"]] for job in archived_jobs
               if (uid := _uid(job)) in new_jobs and isinstance(job.get("anchor_message_uid"), str) and job["anchor_message_uid"] in here}
    if anchors:
        jobs_store.anchor(anchors)
    report["sections"].update(messages=msg_report, jobs=job_report, rules=rule_report)

    # --- Summaries: the newer one stays ---
    summary_report = {"created": 0, "updated": 0, "skipped": odd_summaries}
    for summary in archived_summaries if summary_store else ():
        raw_channel = summary.get("channel")
        text, updated = _text(summary.get("text")), _time(summary.get("updated_at")) or 0
        if not text.strip() or not isinstance(raw_channel, str) or not raw_channel:
            summary_report["skipped"] += 1
            continue
        channel = resolve_channel(raw_channel)
        if channel != raw_channel:  # never put the summary of another channel into #general
            summary_report["skipped"] += 1
            warnings.append(f"summary for '{raw_channel}' skipped (channel unavailable)")
            continue
        existing = summary_store.get(channel)
        if existing and updated <= existing.get("updated_at", 0):
            summary_report["skipped"] += 1
        elif summary_store.write(channel=channel, text=text, author=_text(summary.get("author")) or "import",
                                 uid=_text(summary.get("uid")) or None, updated_at=updated or None):
            summary_report["updated" if existing else "created"] += 1
        else:
            summary_report["skipped"] += 1  # too long
    report["sections"]["summaries"] = summary_report

    return report


FILES = {"manifest.json", "messages.jsonl", "jobs.json", "rules.json", "summaries.json"}


def _text(value):
    return value if isinstance(value, str) else ""


def _time(value):
    """Seconds, or None: a date in words, a wrong unit or a number out of range can't be shown."""
    return value if type(value) in (int, float) and math.isfinite(value) and 0 < value < 1e11 else None


def _uid(record):
    uid = record.get("uid")
    return uid if isinstance(uid, str) and 0 < len(uid) <= 200 else "fp-" + _fingerprint(record)


def _attachments(files):
    return [{k: v for k, v in f.items() if isinstance(v, (str, int, float))} for f in files
            if isinstance(f, dict) and isinstance(f.get("url"), str)] if isinstance(files, list) else []


def _job_message(number, m, created):
    row = {"id": number, "uid": _uid(m), "sender": _text(m.get("sender")) or "unknown", "text": _text(m.get("text")).strip(),
           "time": _text(m.get("time")) or "", "timestamp": _time(m.get("timestamp")) or created, "attachments": _attachments(m.get("attachments"))}
    if _text(m.get("type")) not in ("", "chat"):
        row["type"] = m["type"]
    if m.get("deleted") is True:
        row["deleted"] = True
    return row


def _metadata(meta, jobs, rules):
    """A number in the archive names something else here: it becomes the new one, or goes."""
    if not isinstance(meta, dict):
        return None
    meta = {k: v for k, v in meta.items() if k not in ("session_id", "output_message_id", "skill_id")}
    for key, numbers in (("job_id", jobs), ("rule_id", rules)):
        if key in meta:
            with contextlib.suppress(TypeError):
                if meta[key] in numbers:
                    meta[key] = numbers[meta[key]]
                    continue
            del meta[key]
    if "refs" in meta:
        kept = []
        for tag in meta["refs"] if isinstance(meta["refs"], list) else ():
            if not isinstance(tag, dict) or not isinstance(tag.get("type"), str):
                continue
            if tag["type"] in ("job", "rule"):
                numbers = {str(k): str(v) for k, v in (jobs if tag["type"] == "job" else rules).items()}
                if str(tag.get("id")) in numbers:
                    kept.append({**tag, "id": numbers[str(tag["id"])]})
            elif tag["type"] in ("channel", "skill"):  # these go by name and by a lasting ID
                kept.append(tag)
        meta["refs"] = kept
    return meta
