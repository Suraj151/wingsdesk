"""Requests of this computer's own person that reached an agent and wait for its answer, each in its own place.

An agent works in the place of its newest prompt (mcp_bridge._work_context). When the next prompt comes from another
channel before it has answered, it may still answer the earlier one where that was asked. Only numbers are kept here.
Whether one still counts is decided at every use (mcp_bridge._open_there): in the lists of pending tasks, in the
message itself and in who is in the channel. Without this record nothing may be answered outside the present place.
"""
import json
import logging
import os
import threading

KEEP = 32     # requests of one place
PLACES = 16   # places of one agent
log = logging.getLogger(__name__)


class OpenRequests:
    def __init__(self):
        self.path, self.lock = None, threading.RLock()
        self.rows = {}  # registration -> {(channel, job): {"room", "open": [numbers], "answered": [numbers]}}

    def load(self, path):
        with self.lock:
            self.path, self.rows = path, {}
            try:
                for identity, epoch, channel, job, room, waiting, answered in json.loads(path.read_text("utf-8")):
                    if not (isinstance(channel, str) and type(job) is int and isinstance(room, str)
                            and all(type(n) is int for n in waiting + answered)):
                        raise ValueError
                    self.rows.setdefault((identity, epoch), {})[channel, job] = dict(room=room, open=waiting, answered=answered)
            except FileNotFoundError:
                pass
            except Exception:
                log.warning("Unreadable %s. Agents answer only in the channel of their newest prompt.", path)
                self.rows = {}

    def _save(self):
        if self.path is None:
            return
        rows = [[*key, *place, r["room"], r["open"], r["answered"]] for key, places in self.rows.items() for place, r in places.items()]
        tmp = self.path.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(rows), "utf-8")
            os.replace(tmp, self.path)
        except OSError:
            log.warning("Open requests are not saved")
            try:  # an old list must not open again after a restart what is answered by now
                self.path.unlink(missing_ok=True)
            except OSError:
                pass

    def handed(self, key, channel, job, room, numbers):
        """This prompt names these requests. A channel made again under the same name begins anew."""
        with self.lock:
            places = self.rows.get(key, {})
            row = places.get((channel, job))
            if row and row["room"] != room:
                del places[channel, job]
                row = None
            fresh = sorted(set(numbers) - set(row["open"] + row["answered"] if row else ()))
            if not fresh:
                return
            row = places.pop((channel, job), None) or dict(room=room, open=[], answered=[])
            row["open"] = (row["open"] + fresh)[-KEEP:]
            places[channel, job] = row  # the newest place is the last one
            while len(places) > PLACES:
                del places[next(iter(places))]
            self.rows[key] = places
            while len(self.rows) > 256:
                del self.rows[next(iter(self.rows))]
            self._save()

    def answered(self, key, channel, job, number=None):
        """Without a number: a message in the place itself answers all that was asked there."""
        with self.lock:
            row = self.rows.get(key, {}).get((channel, job))
            done = [n for n in row["open"] if number is None or n == number] if row else []
            if done:
                row["open"] = [n for n in row["open"] if n not in done]
                row["answered"] = (row["answered"] + done)[-KEEP:]
                self._save()

    def place(self, key, channel, job):
        """-> (room, numbers not answered, numbers answered)"""
        with self.lock:
            row = self.rows.get(key, {}).get((channel, job))
            return (row["room"], list(row["open"]), list(row["answered"])) if row else ("", [], [])

    def places(self, key):
        with self.lock:
            return [place for place, row in self.rows.get(key, {}).items() if row["open"] or row["answered"]]

    def rename(self, old, new):
        with self.lock:
            for places in self.rows.values():
                for channel, job in [p for p in places if p[0] == old]:
                    places[new, job] = places.pop((channel, job))
            self._save()

    def drop(self, channel):
        with self.lock:
            for places in self.rows.values():
                for place in [p for p in places if p[0] == channel]:
                    del places[place]
            self._save()
