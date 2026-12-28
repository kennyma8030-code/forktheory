"""One Ask request's working memory: the `ctx` every tool call receives.

A request lives for one POST and nothing in it outlives that: the client
resends the conversation each time. That keeps the server stateless between
requests, which matters with two uvicorn workers that never share memory.

The tool modules see only `sub`, `deadline` and `today`. Everything else here
is the loop's own bookkeeping: which ids the model was shown, which tools
turned out not to run, and which calls it stopped waiting for. No tool may
rely on it.

Several tool calls of one round run at once on the same session, so what
their threads and the loop's decide together is decided under a lock.
"""

import threading
import time
from dataclasses import dataclass, field
from datetime import date


@dataclass
class Session:
    sub: str
    # When the request began (time.monotonic()), so the trace can place each
    # tool call on the request's own clock.
    started: float = field(default_factory=time.monotonic)
    # The day the question is asked, against which "lately" is read.
    today: date = field(default_factory=date.today)
    # Every id a tool showed during this request. Only an id in here may be
    # cited: a comment id the model wrote from nowhere is not evidence.
    seen: set = field(default_factory=set)
    # The same ids in the order they were first shown, for an unfinished
    # answer that lists the places found (loop._partial).
    seen_order: list = field(default_factory=list)
    # Tools that said they cannot run here; not called again this request.
    disabled: set = field(default_factory=set)
    # Passing faults per tool this request (loop.TRANSIENT_LIMIT).
    transient: dict = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def call(self, deadline):
        """The ctx one tool call is given (Call)."""
        return Call(self, deadline)

    def note_transient(self, tool):
        """Count a passing fault of `tool` in this request; the count so far."""
        with self._lock:
            self.transient[tool] = self.transient.get(tool, 0) + 1
            return self.transient[tool]

    def abandon(self, call):
        """The loop has reported `call` as not finished in time.

        True when the call is still running, so the loop can count calls
        that hold a tool slot nobody is waiting for. begin, abandon and
        finish decide under one lock, so each running call is counted once
        and uncounted once, whichever order the threads arrive in."""
        with self._lock:
            call.abandoned = True
            return call.started and not call.finished

    def begin(self, call):
        """The call got its tool slot: True if it may run (it was not given
        up on while it waited)."""
        with self._lock:
            if call.abandoned:
                return False
            call.started = True
            return True

    def finish(self, call):
        """The call's thread is done: True if it had been abandoned while it
        ran (abandon returned True for it)."""
        with self._lock:
            call.finished = True
            return call.abandoned and call.started


class Call:
    """What one tool call sees as `ctx`: the request's city and day, and its
    own deadline.

    The flags are the loop's: whether the call is waiting for a tool slot,
    got one and began, finished, and whether it was given up on. Python
    cannot stop a call's thread, so one given up on runs to its end, and the
    flags are how its tool slot stays counted until then."""

    def __init__(self, session, deadline):
        self._session = session
        self.deadline = deadline
        self.waiting = False
        self.started = False
        self.finished = False
        self.abandoned = False

    @property
    def sub(self):
        return self._session.sub

    @property
    def today(self):
        return self._session.today
