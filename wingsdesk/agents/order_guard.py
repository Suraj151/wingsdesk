"""Stops an agent's turn when the Full system access that it works under ends.

The wrapper hands an order over while the agent is idle, so the turn that follows is the order's own, and Escape in the
agent's own terminal stops that turn and nothing else. The agent, its session and its other work stay. Messages of other
people that joined the turn don't keep it: it stops, and they are handed over again. Only a request of the owner's own
does: then the owner decides on their card. What the owner types straight into the agent's terminal can't be seen here
(docs: Full system access)."""
import threading
import time

LOOK = 1           # seconds between two looks at the grant
GONE = 30          # seconds without an answer of the app until the grant counts as ended
IDLE = 2           # looks without work until the turn is over
LATE = 60          # seconds an agent may take to begin after the hand-over, also on a slow computer
WAIT = 600         # seconds an order waits for the agent to finish what it does
AGAIN = 5          # seconds until messages of others are queued once more, when that failed
JOB = 10 ** 9      # the number of an order in a job: the job's number times this, plus the message's own. A channel's own stay below


def words(number):
    """How a person and an agent call the message of an order."""
    return f"#{number}" if number < JOB else f"#{number % JOB} in job #{number // JOB}"


class OrderGuard:
    def __init__(self, terminal, holds, report, stop=None, again=lambda entries: None):
        """`terminal`: .working() and .interrupt() of the agent's own pane, where there is one. `holds(entry)`: True, False,
        or None without an answer. `report(entry, result)`: "stopped", "failed", "mixed" or "done", for the owner; after
        "mixed" it says whether the owner wants it stopped anyway. `again(entries)`: queues messages of others once
        more; -> those that could not be queued yet. `stop`: set when the wrapper ends; no look goes on after it."""
        self.working = getattr(terminal, "working", None)
        self.interrupt = getattr(terminal, "interrupt", None)
        self.holds, self.report, self.again = holds, report, again
        self.stop = stop or threading.Event()
        self.lock = threading.RLock()
        self.entries, self.worked = [], []  # the orders of the turn that runs; those of them that the agent was seen working on
        self.turn, self.given, self.unknown = [], 0, False  # everything else handed over in it, when, and work from nowhere
        self.looking = False
        self.lost = []  # what others wrote in a stopped turn, until it is queued again

    def wait_idle(self, entry, stopped=lambda: False):
        """Before an order is handed over. `stopped`: something else waits behind it, or the program ends. -> False: the agent
        is still busy, so this turn will not be the order's alone."""
        if not self.working:
            return False
        idle, end = 0, time.monotonic() + WAIT
        while idle < IDLE or self.turn:
            if stopped() or time.monotonic() > end or self.holds(entry) is False:
                return False
            idle = 0 if self.working() else idle + 1
            if idle >= IDLE and self.turn and self.stop.wait(LOOK / 4):  # handed over a moment ago: it can still begin
                return False
        return True

    def begin(self, entry, alone):
        """Right before the hand-over: an end from now on stops it."""
        with self.lock:
            if alone:  # the agent was idle: what it was seen working on is finished
                self.entries = [e for e in self.entries if not self._in(self.worked, e)]
                self.unknown = False
            elif not self.entries:
                self.unknown = not self.turn  # typed into the terminal, or from before this wrapper: it can be the owner's
            self.worked = [e for e in self.worked if self._here(e)]
            self.entries.append(entry)
        given = threading.Event()
        threading.Thread(target=self._watch, args=(entry, given), daemon=True, name="order-guard").start()
        return given  # set it when the hand-over is done

    def cancel(self, entry):
        """It was not handed over, or it is done."""
        with self.lock:
            self.entries = [e for e in self.entries if e is not entry]

    def other(self, entries):
        """Something else is handed over now. Waits while a stop is under way, so that it doesn't end this one."""
        with self.lock:
            self.turn += entries  # all of them, until the turn is over: a limit could be filled on purpose
            self.given = time.monotonic()
            if self.working and not self.looking:
                self.looking = True
                threading.Thread(target=self._until_done, daemon=True, name="order-guard").start()

    def _until_done(self):
        """Forgets them when their turn is over."""
        idle, worked, given = 0, False, 0
        while not self.stop.wait(LOOK):
            busy = self.working()
            with self.lock:
                if given != self.given:
                    idle, worked, given = 0, False, self.given
                idle, worked = (0, True) if busy else (idle + 1, worked)
                if not self.turn or idle >= IDLE and (worked or time.monotonic() - given > LATE):
                    self.turn, self.looking = [], False
                    return
        with self.lock:
            self.turn, self.looking = [], False

    @staticmethod
    def _in(entries, entry):
        return any(e is entry for e in entries)

    def _here(self, entry):
        return self._in(self.entries, entry)

    def _owners(self):
        return self.unknown or any(not e.get("others") for e in self.turn)

    def _watch(self, entry, given):
        answered, began, idle, worked = time.monotonic(), None, 0, False
        while self._here(entry):
            if self.stop.wait(LOOK):
                return self.cancel(entry)
            holds = self.holds(entry)
            now = time.monotonic()
            if holds:
                answered = now
            if holds is False or holds is None and now - answered > GONE:
                return self._end(entry, given, worked)
            if not self.working:  # no terminal to look at: such a turn counts for as long as an order may wait
                began = began or now
                if now - began > WAIT:
                    return self.cancel(entry)
            elif given.is_set():
                began = began or now
                if self.working():
                    if not worked:
                        with self.lock:
                            self.worked.append(entry)
                    idle, worked = 0, True
                else:
                    idle += 1
                if idle >= IDLE and (worked or now - began > LATE):
                    return self.cancel(entry)

    def _end(self, entry, given, worked):
        given.wait(60)  # a hand-over under way is finished first: Escape before it would stop nothing
        until = time.monotonic() + (2 * LOOK if worked else LATE)
        while True:
            with self.lock:  # nothing else is handed over while this one is stopped
                if not self._here(entry):
                    return
                late = time.monotonic() > until
                if not self.working or self.working():
                    if self.working and self._owners():
                        break
                    done = self._stop(entry)
                elif late:
                    self.cancel(entry)
                    done = [] if worked else [(entry, "failed")]  # done before the end, or nobody saw it begin: the owner has to look
                else:
                    done = None
            if done is not None:
                return self._tell(done)
            if self.stop.wait(LOOK):
                return self.cancel(entry)
        idle = 0
        while self._here(entry):  # the owner decides, for as long as it runs
            wanted = self.report(entry, "mixed")
            with self.lock:
                if not self._here(entry):
                    return
                idle = 0 if self.working() else idle + 1
                done = [(entry, "done")] if idle >= IDLE else self._stop(entry) if wanted and not idle else []
                if done:
                    self.cancel(entry)
            if done:
                return self._tell(done)
            if self.stop.wait(LOOK):
                return self.cancel(entry)

    def _stop(self, entry):
        """-> [(order, what became of it)]: all orders of this access in the turn. What others wrote is handed over again."""
        try:
            result = "stopped" if self.interrupt and self.interrupt() else "failed"
        except Exception:
            result = "failed"
        over = [e for e in self.entries if e["system_grant"] == entry["system_grant"]]
        rest = [e for e in self.entries if not self._in(over, e)]
        if result == "stopped":
            self.lost += rest + [e for e in self.turn if e.get("others")]
            self.entries, self.turn, self.unknown = [], [], False
        else:
            self.entries = rest
        return [(e, result) for e in over]

    def _tell(self, done):
        for entry, result in done:
            self.report(entry, result)
        with self.lock:
            lost, self.lost = self.lost, []
        while lost:
            try:
                lost = self.again(lost)
            except Exception as error:
                print(f"Messages of others could not be queued again yet: {type(error).__name__}", flush=True)
            if lost and self.stop.wait(AGAIN):
                return print(f"{len(lost)} messages of others were not queued again.", flush=True)
