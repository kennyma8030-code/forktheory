"""One Ask request's working memory: the `ctx` every tool call receives.

A request lives for one POST and nothing in it outlives that: the client
resends the conversation each time, so a set saved while answering one
question is gone by the next. That keeps the server stateless between
requests, which matters with two uvicorn workers that never share memory.

The tool modules see only the surface the shared contract names (`sub`,
`deadline`, `sets`, `save_set`, and a ResultSet's `name`, `columns`, `rows`,
`about`), plus `spend` and `spent`, through which a tool that pays for
something outside the database (search's embedding) reports it, and
`note_read`, through which a tool that reads sets without taking them by
name from `sets` (sql) says which it read, for the trace. `sets` is a
snapshot taken under the lock, since other calls of the round save sets
while a tool reads them. Everything else here is the loop's own bookkeeping
and no tool may rely on it.

Several tool calls of one round run at once on the same session, so naming
a set takes a lock: two searches saving together must not both become "s1".
"""

import re
import threading
import time
from dataclasses import dataclass, field

# The types a saved set's columns may have. They are what the sql tool can
# declare when it exposes a set as a relation, so anything else would only
# fail later, inside the model's query, with a less useful message.
ALLOWED_TYPES = frozenset({"text", "int4", "int8", "float8", "bool", "timestamptz", "text[]"})
MAX_ROWS = 5000
# Sets are held in memory for the request; this bounds a model that saves in
# a loop. Far above what a real question needs.
MAX_SETS = 40
# A column name becomes an SQL identifier in the sql tool, so it is held to
# the plain lower-case form that never needs quoting.
_COLUMN = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


@dataclass
class ResultSet:
    """Rows a tool kept for later calls to read or join.

    `truncated` and `total_rows` are extras: a set offered more than MAX_ROWS
    keeps the first MAX_ROWS, and the tool that saved it reports the cut
    (the contract asks it to)."""
    name: str
    columns: list
    rows: list
    about: str
    truncated: bool = False
    total_rows: int = 0


@dataclass
class Session:
    sub: str
    # When the current tool call should be back. The loop sets it before each
    # round; one round's calls share it because they run together.
    deadline: float = field(default_factory=lambda: time.monotonic() + 30.0)
    sets: dict = field(default_factory=dict)
    # When the request began (time.monotonic()), so the trace can place each
    # tool call on the request's own clock.
    started: float = field(default_factory=time.monotonic)
    # Every string a tool returned during this request. Only an id in here may
    # be cited: a comment id the model wrote from nowhere is not evidence.
    seen: set = field(default_factory=set)
    # The same ids in the order they were first shown, for an unfinished
    # answer that lists the places found (loop._partial).
    seen_order: list = field(default_factory=list)
    # Tools that said they cannot run here; not called again this request.
    disabled: set = field(default_factory=set)
    # Passing faults per tool this request (loop.TRANSIENT_LIMIT).
    transient: dict = field(default_factory=dict)
    # Dollars tools spent outside the model this request, in all and by kind.
    tool_usd: float = 0.0
    spent_by: dict = field(default_factory=dict)
    # The key the request's model calls are billed to, for a tool that asks
    # a model itself (scan). None in a session built without one (tests).
    model_key: str = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _n: int = 0

    def call(self, deadline):
        """The ctx one tool call is given (Call)."""
        return Call(self, deadline)

    def spend(self, usd, what):
        """Dollars a tool spent outside the model (search's embedding), for
        the loop to add to the request's cost and the daily total."""
        usd = max(0.0, float(usd))
        with self._lock:
            self.tool_usd += usd
            self.spent_by[what] = self.spent_by.get(what, 0.0) + usd

    def spent(self, what):
        with self._lock:
            return self.spent_by.get(what, 0.0)

    def note_transient(self, tool):
        """Count a passing fault of `tool` in this request; the count so far."""
        with self._lock:
            self.transient[tool] = self.transient.get(tool, 0) + 1
            return self.transient[tool]

    def snapshot(self):
        """The saved sets as they are now, in a dict of their own. Other
        calls of the same round save sets while a tool reads them; a copy
        taken under the naming lock is what lets a tool iterate safely."""
        with self._lock:
            return dict(self.sets)

    def abandon(self, call):
        """The loop has reported `call` as not finished in time. From now on
        its save_set is refused, under the same lock that hands out names, so
        a late save can neither take a name nor count toward MAX_SETS.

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

    def save_set(self, columns, rows, about, _call=None):
        """Keep `rows` under a new name ("s1", "s2", ...) and return the name.

        A ValueError is a mistake the caller can fix (the sql tool saves sets
        whose columns the model named), so it says what was wrong."""
        cols = _columns(columns)
        if not isinstance(about, str) or not about.strip():
            raise ValueError("a saved set needs a short sentence saying what it is")
        rows = list(rows)
        total = len(rows)
        kept = []
        for i, row in enumerate(rows[:MAX_ROWS]):
            row = tuple(row)
            if len(row) != len(cols):
                raise ValueError(f"row {i} has {len(row)} values but the set has {len(cols)} columns")
            kept.append(row)
        with self._lock:
            if _call is not None and _call.abandoned:
                raise Abandoned("this tool call was already reported as timed out")
            if len(self.sets) >= MAX_SETS:
                raise ValueError(f"this request already saved {MAX_SETS} sets, the most it may; "
                                 "reuse one of them")
            self._n += 1
            name = f"s{self._n}"
            self.sets[name] = ResultSet(name=name, columns=cols, rows=kept, about=" ".join(about.split())[:300],
                                        truncated=total > MAX_ROWS, total_rows=total)
            if _call is not None:
                _call.saved.append(name)
        return name


class Abandoned(Exception):
    """A call the loop already gave up on tried to save a set. Not a
    ValueError: nobody is waiting for this call's answer, and the model
    must not be told anything about it."""


class Call:
    """What one tool call sees as `ctx`: the request's city and sets, its own
    deadline, and a save_set that stops working once the loop has reported
    the call as timed out. Python cannot stop the call's thread, so this is
    what makes its late result harmless.

    The flags are the loop's: whether the call is waiting for a tool slot,
    got one and began, finished, and whether it was given up on."""

    def __init__(self, session, deadline):
        self._session = session
        self.deadline = deadline
        self.waiting = False
        self.started = False
        self.finished = False
        self.abandoned = False
        # Sets this call saved, so a call stopped after saving can say so.
        self.saved = []
        # Sets this call read, in the order it first read them: what the
        # trace shows as data flowing from the call that saved each.
        self.read = []
        # Dollars this call spent outside the database (search's embedding).
        self.usd = 0.0

    @property
    def sub(self):
        return self._session.sub

    @property
    def model_key(self):
        return self._session.model_key

    @property
    def sets(self):
        """A snapshot (Session.snapshot): `ctx.sets[name]`, `.get` and
        iteration all work, and a set saved meanwhile by another call of the
        round cannot change it under the tool. A set this call saves is in
        the next snapshot. Taking one by name (`[name]`, `.get`) counts as
        reading it (note_read); asking whether it is there does not."""
        return _Reading(self._session.snapshot(), self)

    def note_read(self, names):
        """Record that this call read the sets `names`. The sql tool, which
        copies the snapshot whole and binds only the sets its query names,
        says which it bound through this."""
        for n in names:
            n = str(n)
            if n not in self.read:
                self.read.append(n)

    def save_set(self, columns, rows, about):
        return self._session.save_set(columns, rows, about, _call=self)

    def spend(self, usd, what):
        """Report dollars this call spent outside the database (`what` names
        it, e.g. "embedding"). Counted even after the loop gave up on the
        call: the money was spent either way."""
        self.usd += max(0.0, float(usd))
        self._session.spend(usd, what)

    def spent(self, what):
        """What the whole request has spent on `what` so far."""
        return self._session.spent(what)


class _Reading(dict):
    """A snapshot of the sets that notes each set taken from it by name on
    the call that took it. A copy (dict(...)) is a plain dict and notes
    nothing; that is why the sql tool reports its own reads."""

    def __init__(self, sets, call):
        super().__init__(sets)
        self._call = call

    def __getitem__(self, name):
        rs = super().__getitem__(name)
        self._call.note_read([name])
        return rs

    def get(self, name, default=None):
        if name in self:
            return self[name]
        return default


def _columns(columns):
    try:
        cols = [(str(n), str(t).strip().lower()) for n, t in columns]
    except (TypeError, ValueError):
        raise ValueError("columns must be a list of (name, type) pairs") from None
    if not cols:
        raise ValueError("a saved set needs at least one column")
    names = set()
    for name, kind in cols:
        if not _COLUMN.match(name):
            raise ValueError(f"column name {name[:70]!r} must be lower-case letters, digits and "
                             "underscores, starting with a letter or underscore")
        if name in names:
            raise ValueError(f"column {name!r} appears twice")
        names.add(name)
        if kind not in ALLOWED_TYPES:
            raise ValueError(f"column {name!r} has type {kind[:40]!r}; a saved set allows only "
                             + ", ".join(sorted(ALLOWED_TYPES)))
    return cols
